# API 安全审计报告：身份认证、权限校验与数据归属

- 审计日期：2026-12-16
- **修复状态（2026-12-16）**：H-1~H-3、M-1~M-10、L-1~L-4 已全部修复；新增越权回归测试 `test_e2e_authz_regression.py`（147 项断言，已接入 CI）。另修复回归测试暴露的两个既有缺陷：非管理员访问 `/api/counterparties` 的 SQL 别名错误、审批转交后 `transferred` 节点阻塞流程完成。运维侧仍需手动清理历史 `server.log` 中已泄露的 `token=` 行，并让相关旧令牌自然过期或轮换。
- 审计范围：`app/api/*.py` 全部已注册 JSON API（`/api/*`）、`app/__init__.py` 静态资源与 SPA 路由、文件存储/读取辅助模块（`app/files.py`、`app/templates.py`、`app/company.py`、`app/permissions.py`、`app/api/_helpers.py`）。
- 说明：系统为单租户部署（数据库无 tenant_id 字段），隔离边界是「部门 / 负责人 / 授权管理人 / 审批人」；下文“跨用户/跨范围”均指突破该边界。旧版 Jinja Blueprint（`app/contracts.py` 等）已不再注册，仅 `save_contract_file`、`current_user`、`can_view_contract` 等函数被 API 复用，不在 HTTP 暴露面内。
- 方法：逐接口核对路由装饰器 → 鉴权实现 → 资源归属查询 → 文件读取/写入路径 → 前端调用方式；并对 `?token=` 是否进入访问日志做了实测验证。本次仅审计，未修改任何业务代码。

## 风险汇总

| 级别 | 数量 | 编号 |
| --- | --- | --- |
| 高危 | 3 | H-1、H-2、H-3 |
| 中危 | 10 | M-1 ~ M-10 |
| 低危 | 4 | L-1 ~ L-4 |

---

## 高危问题

### H-1 模板渲染接口可被任意登录用户生成带公司电子章的 PDF
- **接口**：`POST /api/templates/<id>/render/pdf`（`app/api/templates.py:408`）、`POST /api/templates/<id>/print/html`（`:446`，`kind=filled`）
- **风险等级**：高
- **触发条件**：任意有效登录令牌（包括只读 `viewer`、审批人 `approver`，无需任何合同/模板权限），传入任意模板 ID、任意 `values`/`contract.title`，`seal` 默认 `true`（`:429`、`:491`）。
- **影响范围**：服务端会调用 `generate_body_pdf(..., seal=True)` 加盖公司电子章并返回 PDF / 内嵌图片 HTML；可被用于批量生成带真实电子章的虚假合同、冒用公司名义对外出具文件；同时可被用于消耗 WPS/LibreOffice 转换资源（无速率限制）。
- **修复建议**：
  1. 为渲染接口加合同侧权限：至少要求 `contract_create` / `contract_edit` / `contract_external` / `contract_signed_entry` 之一，拒绝纯只读与审批角色；
  2. 电子章不应由通用模板渲染接口按请求参数决定：拆分为“不带章的预览渲染”和“仅由合同正文生成流程内部调用”的盖章路径，或要求携带当前用户可管理的 `contract_id` 且与模板匹配；
  3. 校验模板 `is_active=1` 且合同类型匹配；对转换接口做用户级速率限制；
  4. 对每次盖章渲染写审计日志（操作者、模板、标题、是否盖章）。
- **验证要点**：
  - 用 `viewer` / `approver` 令牌调用 `render/pdf` → 应为 403；
  - 合法业务用户填写 `seal:false` 与不带 `contract_id` 的请求 → 不应返回带章 PDF；
  - 对真实合同编辑器预览路径回归：仅授权用户、仅其可编辑合同时可生成带章预览；
  - 连续高频调用触发 429；审计日志有对应记录。

### H-2 用户/岗位/部门管理权限可自提权并接管管理员账号
- **接口**：
  - `POST /api/admin/users`（`app/api/admin.py:180`）
  - `PUT /api/admin/users/<id>`（`:208`）
  - `POST /api/admin/users/<id>/reset-password`（`:269`）
  - `POST /api/admin/users/<id>/toggle`（`:250`）
  - `PUT /api/positions/<id>`（`app/api/positions.py`）、`PUT /api/departments/<id>`（`app/api/departments.py`）
- **风险等级**：高
- **触发条件**：任何被授予 `user_manage` 的非管理员（可通过部门/岗位规则授予，如「系统管理员」岗位或自定义「用户管理员」岗位），可：
  1. 修改**自己的** `role` 为 `admin`、给自己写入任意个人权限 `permissions`；
  2. 重置 `admin` 或其他管理员密码、停用/降级管理员账号；
  3. 持有 `position_manage` 或 `department_manage` 的用户可编辑自己所属岗位/部门的权限规则，为自己授予全部权限，再结合上述步骤完成提权。
- **影响范围**：完全绕过角色/权限分级，普通管理岗可升级为超级管理员并持续控制全部合同、文件、用户与系统设置。
- **修复建议**：
  1. 仅 `role=admin` 可设置 `role=admin`；非 admin 不得分配超出自身有效权限集合的权限键；
  2. 禁止通过 `PUT /api/admin/users/<id>` 修改自己的角色与权限（或要求二次确认 + 仅 admin）；
  3. 非 admin 不得修改、停用、重置比自己权限更高的账号（尤其 admin）；`reset-password` 对 admin 账号仅 admin 可调用；
  4. 岗位/部门规则编辑增加“不可授予自身未拥有的权限”约束，或限制编辑本人所属岗位/部门；
  5. 所有提权类操作记录审计日志。
- **验证要点**：
  - 拥有 `user_manage` 的非 admin 用户 PUT 自己 `role=admin` → 403/422；
  - 同样用户重置 admin 密码 / 停用 admin → 403；
  - 持有 `position_manage` 的业务用户编辑自己岗位加入 `user_manage` 或 `contract_archive` → 被拒绝；
  - 真正的 admin 仍可正常完成上述操作，且日志可追溯。

### H-3 公司电子印章图片可被任意登录用户下载
- **接口**：`GET /api/settings/company/seal`（`app/api/admin.py:442`）
- **风险等级**：高（资产敏感度高）
- **触发条件**：任意有效登录令牌（含 `viewer`）；接口仅标注 `@api_login_required`，未校验 `company_manage` 或特权角色。
- **影响范围**：任何登录账号可直接拿到透明底公司电子章原图，用于在其他文档上伪造盖章；与 H-1 组合可完全脱离系统生成盖章文件。
- **修复建议**：
  1. 改为 `@api_permission_required("company_manage")`（并只在前端公司信息管理页使用）；
  2. 若合同相关页面需要展示印章效果，改为由后端渲染到 PDF 内返回，不下发透明 PNG/JPG 原件；
  3. 记录下载/预览审计日志。
- **验证要点**：
  - `viewer`、普通 `business` 账号请求 → 403；
  - `admin`/具备 `company_manage` 岗位 → 200 且正常显示；
  - 审计日志中有印章访问记录。

---

## 中危问题

### M-1 文件设置当前版本 / 删除缺少合同可见性与归属复核
- **接口**：`POST /api/contracts/<cid>/files/<fid>/set-current`（`app/api/files.py:92`）、`DELETE /api/contracts/<cid>/files/<fid>`（`:129`）
- **风险等级**：中
- **触发条件**：用户曾上传过该合同文件（`uploaded_by` 匹配），之后因被取消合同管理人、调整部门等原因失去该合同访问权，但持有 `contract_manage_files` 权限，仍可直接调用接口修改/删除文件；两类接口均未调用 `can_view_contract` / `can_manage_contract`。此外 `set-current` 允许 `admin/legal` 操作任意文件，而 `delete` 只允许 `admin` 越过 uploader，语义不一致。
- **影响范围**：已撤销合同权限的前成员可继续篡改当前盖章件或删除他人合同的文件；跨用户越权写操作。
- **修复建议**：两个接口统一先加载合同并校验 `can_view_contract(user, contract)` 且满足 `admin/legal 或 can_manage_contract(user, contract)`；再叠加 `contract_manage_files` 权限；统一特权规则；补写审计日志（已有，但建议包含操作人原始请求字段）。
- **验证要点**：
  - 取消某用户管理人身份 / 将其调离部门后，用旧账号调用 `set-current` 与 `delete` → 403（当前会通过）；
  - 合同 owner、指定管理人、admin 按权限正常 200；
  - 已归档/终止合同 → 409；
  - 跨合同替换 file_id（用其他合同的文件 ID）→ 404/403（`_load` 已校验 contract_id 归属，属现有正确控制）。

### M-2 合同管理人增删忽略细粒度权限与可编辑性校验
- **接口**：`POST /api/contracts/<cid>/managers`（`app/api/contracts.py:1122`）、`DELETE /api/contracts/<cid>/managers/<uid>`（`:1159`）
- **风险等级**：中
- **触发条件**：后端只判断 `role in (admin, legal)` 或 `contract["owner_id"] == user["id"]`，未校验 `contract_grant` 权限键、`contract_edit` 权限及 `can_edit_contract`。当管理员通过权限规则收回了某业务员的 `contract_grant` 或 `contract_edit` 后，其仍可绕过前端隐藏按钮直接调用接口添加/移除管理人。
- **影响范围**：细粒度权限策略被绕过；owner 可将任意活跃用户（无需该用户同意）绑定为管理人，从而把合同及全部附件暴露给该用户。
- **修复建议**：在接口中校验 `has_permission(db, user, "contract_grant")` 且 `can_edit_contract(user, contract)`（或明确仅 owner 且保留权限键）；同时记录授权对象与操作者；建议限制只能授权给同部门/同角色范围用户或至少二次确认。
- **验证要点**：
  - 通过岗位/部门规则禁止 `contract_grant` 后，owner 调用新增管理人 → 403；
  - 未授予 `contract_grant` 的 owner（历史账号）同样 403；
  - 有权限 owner/admin/legal 正常 200；归档/终止合同 → 409。

### M-3 归档 / 终止合同缺少管理权校验
- **接口**：`POST /api/contracts/<cid>/archive`（`app/api/contracts.py:1077`）、`POST /api/contracts/<cid>/terminate`（`:1096`）
- **风险等级**：中
- **触发条件**：仅检查 `@api_permission_required("contract_archive" / "contract_terminate")`，内部调用 `load_contract(cid)` 默认 `action="view"`，因此只要有该权限键且**能看到**合同即可归档/终止，未要求是负责人、管理人、admin 或 legal。若管理员把该权限键授予某业务岗位（或岗位规则误配），该岗位用户即可归档/终止同部门他人合同或自己仅作为审批人可见的合同。
- **影响范围**：越权改变合同生命周期状态（归档后全站只读、终止后流程中止），造成业务数据不可逆变更。
- **修复建议**：与 `sign_contract`/`submit_contract` 一致：`can_manage_contract(user, contract) or user["role"] in ("admin","legal")` 再叠加权限键；并检查 `contract_archive`/`terminate` 只保留给特权角色或明确业务范围。
- **验证要点**：
  - 仅被授予 `contract_archive` 的普通同部门用户对非本人合同操作 → 403；
  - owner/管理人/legal/admin + 权限键 → 200；
  - 归档后再次终止 → 409；日志记录操作者。

### M-4 审批转交可向任意活跃用户转移，目标立即获得合同与文件可见性
- **接口**：`POST /api/approvals/<node_id>/transfer`（`app/api/approvals.py:334`）
- **风险等级**：中
- **触发条件**：当前节点审批人（具备 `contract_approve`）可在 `to_username` 中填任意活跃用户名；后端仅查用户是否存在，不校验目标是否具备 `contract_approve`、是否属于可审批范围、是否同部门。转交插入一条新的 `approval_node(approver_id=target, result='pending')`；而 `can_view_contract`（`app/permissions.py:75`）对“存在任一审批节点记录的用户”即授予合同查看权——因此目标用户立刻可查看合同详情并下载该合同全部附件（即使其无力审批，流程还会被卡住）。
- **影响范围**：审批人可将含敏感附件/条款的合同“分享”给任意内部账号（含只读账号）；误填用户名会把合同内容暴露给无关员工并造成流程停滞；`list_approvals` 还向所有审批人返回全员用户名/邮箱，便于枚举目标。
- **修复建议**：
  1. 转交目标必须拥有 `contract_approve` 权限，且建议校验与合同部门/角色匹配；界面只列可转交对象；
  2. `can_view_contract` 的“审批节点”条件限制为有效/当前审批关系（或明确保留历史审批人可读，但至少排除 transferred 节点/无权限用户）；
  3. 转交应记录原因并可选需要目标确认；对 approval 相关用户目录做字段最小化。
- **验证要点**：
  - 向 `viewer` 或已停用/无 `contract_approve` 用户转交 → 422；
  - 合法转交后原节点 `transferred`、新审批人可见且可继续审批或转交；
  - 被转交但尚未审批的用户访问合同文件是否符合预期边界（如不允许应在 `can_view_contract` 中区分），需要产品确认并单测固化。

### M-5 JWT 可通过 URL 查询参数传递，并已实测写入访问日志
- **接口**：全局鉴权 `_request_token`（`app/api/_helpers.py:141-145`：`Authorization` 缺失时回退 `?token=`）；前端 `withToken()` 用于 `/api/contracts/<cid>/body-versions/<fid>/view` 新窗口预览、各类下载链接与印章图片预览。
- **风险等级**：中（高敏凭据泄露）
- **触发条件**：任何通过 URL 携带 token 的访问（下载、预览、新窗口打开）；日志实测出现 `GET /api/meta/bootstrap?token=eyJ...` 完整 JWT 记录在 `server.log`。
- **影响范围**：访问日志/日志采集系统、浏览器历史、Referer、代理与截图工具均可获取完整 Bearer 令牌；令牌 12 小时有效且可重放（`?token=` 对任何接口有效，不限于文件接口），拿到日志即可接管账号。
- **修复建议**：
  1. 禁止通用接口通过 `?token=` 鉴权：文件预览/下载改为前端 `fetch` 带 `Authorization` 获取 Blob（已有 `fetchBlob` 可复用）或后端签发一次性/短时效（如 60s）下载票据；
  2. 若必须保留查询参数，仅限专用下载路由并校验票据作用域（用户+文件+过期+一次性），使用后失效；
  3. 在日志中间件/WSGI 层对 `token` 参数脱敏；响应加 `Referrer-Policy: no-referrer`；建议缩短 token TTL 并使用 HttpOnly/Secure Cookie（如需）或至少内存存储。
- **验证要点**：
  - 任意 URL 带 `?token=<任意有效 token>` 调用 `/api/meta/bootstrap` → 401；
  - 下载/预览仍可用且 `server.log` 中无 token 字样；
  - 票据超时、重复使用、换文件/换用户使用均被拒绝。

### M-6 模板字段 / 渲染 / 源文件预览接口仅需登录，绕过模板权限且可被滥用
- **接口**：
  - `GET /api/templates/<id>/fields`（`app/api/templates.py:273`）
  - `POST /api/templates/<id>/render`（`:360`）
  - `POST /api/templates/<id>/render/docx`（`:374`）
  - `POST /api/templates/<id>/preview-source/pdf`（`:572`）
  - 以及 H-1 的 `render/pdf`、`print/html`
- **风险等级**：中
- **触发条件**：均为 `@api_login_required`，未校验 `menu_templates/template_manage/menu_template_guide`（列表/下载接口有校验），且不检查 `is_active`。只读用户或审批人可按自增 ID 枚举模板、读取字段结构与原始版式 PDF；任意登录用户可触发 DOCX→PDF（WPS/LibreOffice）转换，无速率限制。
- **影响范围**：内部合同模板内容与字段结构泄露给无模板权限账号；停用模板仍可被读取/渲染；高并发调用可耗尽 CPU/内存（拒绝服务）。
- **修复建议**：
  - 按用途拆分权限：模板管理类接口要求 `template_manage | menu_templates | menu_template_guide`；合同编辑场景的预览接口至少要求任一合同创建/编辑权限，并校验模板 `is_active=1` 与合同类型匹配；
  - 对渲染/预览接口加滑动窗口限流与转换并发上限；记录审计日志（使用者、模板、结果）。
- **验证要点**：
  - `viewer`/`approver` 访问 `fields`、`preview-source/pdf`、`render/docx` → 403；
  - 业务用户对已停用模板渲染 → 404/403；
  - 持续请求触发 429；正常合同编辑预览不受影响。

### M-7 相对方与 meta 数据向所有登录用户过度暴露
- **接口**：
  - `GET /api/meta/bootstrap`（`app/api/meta.py:101-130`）
  - `GET /api/counterparties`（`app/api/counterparties.py:44`）
  - `GET /api/counterparties/<id>`（`:76`）
- **风险等级**：中
- **触发条件**：仅需登录（含 `viewer`）。上述接口返回全部相对方的 `tax_no`、`bank_name`、`bank_account`、联系人/电话/邮箱，以及全部活跃用户列表（用户名、姓名、角色、部门、邮箱）、公司主体信息、部门/岗位权限规则。
- **影响范围**：客户/供应商财务信息与员工目录可被任何低权限账号批量导出，易被用于钓鱼或商业信息泄露；权限规则暴露也为提权试探提供情报。
- **修复建议**：
  - 列表/详情接口按权限分级：无 `counterparty_manage` 且仅用于下拉选择时只返回 `id/name/category`（`/options` 已如此），敏感字段仅对管理岗或业务需要者返回并对银行账号脱敏；
  - `bootstrap` 中 `counterparties` 仅保留选择所需字段（当前已含银行账号/税号，建议移除）；`users` 仅保留姓名/ID，邮箱按需；移除不必要的权限规则全量返回。
- **验证要点**：
  - `viewer` 调用 `/api/meta/bootstrap` 与 `/api/counterparties` 响应不含 bank_account/tax_no/contact_phone/email；
  - `counterparty_manage` 用户可见完整字段；
  - 前端下拉与合同表单功能仍正常。

### M-8 合同详情返回越界关联信息与内部文件元数据
- **接口**：`GET /api/contracts/<id>`（`app/api/contracts.py:301-334`）
- **风险等级**：中（低-中）
- **触发条件**：用户能查看合同 B，但 B 的 `renewed_from_id` 指向其无权查看的合同 A，接口仍返回 A 的编号/标题/状态/日期；`renewals` 查询未追加 `visible_contract_where`，会返回该合同所有续签记录的编号/标题/状态/日期。同时 `files` 使用 `SELECT f.*` 返回 `stored_path`（服务器相对路径）、`file_hash`、上传人等信息；`users` 返回全体活跃用户列表。
- **影响范围**：跨数据范围合同元数据泄露（标题、编号、状态、金额节奏）；服务器存储路径/哈希暴露，为后续攻击提供结构信息。
- **修复建议**：
  - `renewed_from` 与 `renewals` 逐个套用 `can_view_contract` 过滤后再返回；
  - 响应 DTO 白名单字段，剔除 `stored_path`、`file_hash` 等内部字段（下载仍按 file id）；
  - `users` 列表最小化（仅 id/display_name，必要时才返回 department）。
- **验证要点**：
  - 构造 A（他部门）→B（本人部门）的续签链，查看 B 详情不含 A 信息；
  - `renewals` 只包含当前用户可见合同；
  - 详情 JSON 中不存在 `stored_path`/`file_hash` 字段。

### M-9 文件上传接口允许客户端写入 `draft` 正文草稿，可在审批时被定版
- **接口**：`POST /api/contracts/<cid>/files`（`app/api/files.py:28`）
- **风险等级**：中
- **触发条件**：具备 `contract_manage_files` 且为合同管理人/owner 的用户，上传时传 `file_category=draft` 可写入 `file_category='draft', file_type='main'` 的 PDF；`freeze_contract_body` 在审批完成时会把当前 draft 标记为定版正文，存在用任意 PDF 替换合同正文的风险（绕开模板渲染链路），且会生成版本号/哈希混淆审计。
- **影响范围**：已审批/已签署合同的“定版正文”可被人工注入的非模板文件替换；电子存档完整性受破坏。
- **修复建议**：上传接口仅允许 `attachment` 与 `sealed_scan` 两类；`draft` 仅由服务端 `archive_contract_body` 生成。若需上传线下正文修订，应引入独立类别并标记来源，不与定版正文共用 `draft/main`。同时 `file_type` 对 `sealed_scan` 做白名单（main / page\d+）。
- **验证要点**：
  - 通过上传接口提交 `file_category=draft` → 422；
  - 模板生成/编辑仍正常创建 draft；
  - 审批通过后定版正文与模板值一致，审计日志显示正文来源。

### M-10 合同 `department` 字段服务端未校验（可伪造部门字符串）
- **接口**：`POST /api/contracts`、`PUT /api/contracts/<id>`、`POST /api/contracts/external`、`POST /api/contracts/signed`（`app/api/contracts.py:145-179`；`department` 直接进入 `contract.department`）
- **风险等级**：中（偏数据完整性/横向暴露）
- **触发条件**：`_validate` 未校验 `department` 是否存在于启用部门、是否与操作者部门/权限匹配，`_department_id` 查不到时仅写入自由文本；直接调用接口即可把合同 `department` 设为任意字符串（例如其他部门名称）。由于 `can_view_contract` / `visible_contract_where` 对 `business/viewer` 使用 `contract["department"] == user["department"]` 文本比较，可把合同“投放”进其他部门台账、或伪造部门归属误导统计与权限管理。
- **影响范围**：跨部门数据可见范围被操纵、台账与报表污染；也为后续社工提供伪造归属。
- **修复建议**：服务端校验 `department` 必须为启用部门且（非管理员）必须等于操作者所属部门（上级部门除外）；同时保存并统一使用 `department_id` 做可见性判断，避免文本字段长期漂移；修改部门时仅允许管理员/合同管理人按规则调整。
- **验证要点**：
  - 业务员创建合同时传他部门名称 → 422；
  - 传不存在部门名称 → 422；
  - 正常本部门/空值回填 → 200；可见范围只对本部门生效。

---

## 低危问题

### L-1 文件读取路径拼接缺少 `realpath` 越界断言（纵深防御）
- **接口**：所有 `send_file` / `os.path.join(UPLOAD_FOLDER, stored_path)` 位置：`files.py:75/176`、`templates.py:744`、`admin.py:445`（印章）、`contract_detail` 文件列表。
- **风险等级**：低（当前不可直接利用）
- **触发条件**：所有 `stored_path` 均由服务端生成 UUID 路径，用户请求参数无法直接控制路径，因此目前没有路径遍历入口；但若未来出现 SQL 注入、历史脏数据或管理导入，`../` 可读到 `UPLOAD_FOLDER` 之外的任意文件。
- **影响范围**：潜在任意文件读取。
- **修复建议**：封装 `safe_upload_path(relative)`：`os.path.realpath` 后断言 `commonpath([UPLOAD_FOLDER, target]) == UPLOAD_FOLDER` 且拒绝绝对路径/`..`；所有下载、预览、删除统一走该封装。
- **验证要点**：将数据库某条 `stored_path` 改为 `../config.py` 后请求下载应返回 404/403 而非文件内容；正常文件不受影响。

### L-2 缺少通用安全响应头与内联内容约束
- **接口**：全局响应（SPA 与文件/预览响应）。
- **风险等级**：低
- **触发条件**：未设置 `X-Content-Type-Options: nosniff`、`Content-Security-Policy`、`Referrer-Policy`、`X-Frame-Options/frame-ancestors`（HSTS 依赖 HTTPS 部署）。
- **影响范围**：降低 XSS/嗅探/点击劫持/令牌 Referer 泄露的纵深防御缺位；内联 PDF 若浏览器解析异常可能触发 sniffing。
- **修复建议**：通过 `after_request` 统一加安全头；文件下载响应强制 `nosniff`；SPA 设置合理 CSP（注意 Element Plus 内联样式）；HSTS 在反代/HTTPS 层开启。
- **验证要点**：检查 `/`、`/api/*`、文件下载响应头包含上述字段；前端功能在 CSP 下正常。

### L-3 文件访问审计覆盖不完整
- **接口**：`GET /api/contracts/<id>/body-versions/<fid>/view`、`POST /api/templates/<id>/preview-source/pdf`、`GET /api/settings/company/seal`、下载相关 GET。
- **风险等级**：低
- **触发条件**：`view_body_version`、`preview_template_source_pdf`、`download_company_seal` 未调用 `log_action`；`download_file` 有日志但 `log_action` 依赖请求上下文取 IP，测试之外的生产代理场景需确认 `X-Forwarded-For` 处理。
- **影响范围**：敏感文件/印章被查看无法追溯。
- **修复建议**：为所有文件预览/下载/印章读取补写统一审计日志（操作者、合同、文件 ID、动作、来源 IP），并配置日志脱敏。
- **验证要点**：触发上述接口后 `operation_log` 新增记录；日志含操作人 ID 与对象 ID，不含令牌/路径敏感值。

### L-4 权限查询接口暴露他人权限明细给中低级管理岗
- **接口**：`GET /api/admin/users/<id>/permissions`、`POST /api/admin/permissions/preview`（`app/api/admin.py` 依赖 `menu_users | user_manage | position_manage | department_manage`）
- **风险等级**：低
- **触发条件**：具备 `position_manage` 或 `department_manage` 的非管理员可查询任意用户（含 admin、其他岗位用户）的有效权限与来源，以及任意角色/部门/岗位组合的权限预演。
- **影响范围**：权限模型与人员权限配置被探测，为提权与钓鱼提供情报。
- **修复建议**：将查询他人有效权限限制为 `user_manage` 或 admin；`position_manage`/`department_manage` 仅允许查看与自身管理范围相关用户/规则。
- **验证要点**：仅有 `position_manage` 的用户查询 admin 的 `/permissions` → 403；`user_manage`/admin 正常 200。

---

## 已确认防护正确的控制（回归基线）

- **认证**：除 `/api/auth/login` 外所有 API 均要求 Bearer 令牌；`resolve_user` 校验 `exp`、`sub`、`token_version` 与 `is_active`；登出/改密/重置密码/停用均递增 `token_version` 使旧令牌失效；JWT 采用固定 HS256 验签（不信任头部 alg）。
- **文件下载与正文预览**：`GET /api/contracts/<cid>/files/<fid>`、`GET /api/contracts/<cid>/body-versions`、`GET .../body-versions/<fid>/view` 均加载合同并校验 `can_view_contract`，再通过 `id + contract_id` 双重条件绑定文件，修改 URL 中任一 ID 都会被 404/403 拦截（已通过代码走查确认，建议补 IDOR 自动化用例固化）。
- **上传校验**：合同文件/盖章件仅允许 PDF/JPG/JPEG/PNG 并校验魔数；单请求上限 20MB；服务端 UUID 重命名，原始文件名不参与磁盘路径；模板仅允许 PDF/DOC/DOCX 并校验魔数，存储于 `templates/<uuid>.ext`；印章图片校验 PNG/JPG 魔数与像素有效性（≤2MB）。
- **合同子资源**：收付款（`/payments*`）、补充协议（`/supplements*`、附件上传）均通过 `load_contract` 或“按子记录查合同”校验合同状态与 `can_manage_payments` / `can_manage_supplements`；跨合同篡改 payment_id/supplement_id 会被范围与归属校验拦截。
- **通知**：全部按 `user_id = 当前用户` 过滤；单条已读校验 `notification.user_id == current`。
- **列表/汇总/导出/看板**：`/contracts`、`/contracts/export`、`/contracts/group-summary`、`/contracts/signed/summary`、`/dashboard`、`/dashboard/stats` 均拼接 `visible_contract_where` 数据范围；审批待办仅查本人节点。
- **相对方/分组/字典/部门/岗位/流程的写操作**：均要求对应 `*_manage` 权限键；`logs_view` 鉴权正确；`email_manage` 返回设置时清空 SMTP 密码（`smtp_password` 不回传）。
- **静态资源**：`send_from_directory` 防目录穿越；`/assets` 为公开构建产物；上传目录无静态映射，仅经鉴权接口访问。

## 建议修复顺序

1. 立刻：H-1（模板渲染盖章）、H-3（印章下载）、M-5（URL token 日志泄露，且需轮换已写入 `server.log` 的令牌/清理历史日志）。
2. 本轮：H-2（管理权限自提权）、M-1、M-2、M-3、M-4。
3. 随后：M-6、M-7、M-8、M-9、M-10 与低危项；并把上述验证要点转为自动化 E2E（越权 403/404 断言）。

---

## 修复记录

| 编号 | 修复要点 | 验证 |
| --- | --- | --- |
| H-1 | 模板渲染需合同编辑/模板管理权限；模板停用校验；电子章改为显式 `seal` 且必须绑定可编辑、模板匹配、已启用印章的 `contract_id`，无合同上下文一律不盖章；渲染限流 + 审计 | `test_e2e_authz_regression.py` [H-1 / M-6] |
| H-2 | 仅 admin 可设置 admin 角色；非 admin 只能分配自身已有权限且不能操作权限更高的账号；禁止修改自己的角色/权限；岗位/部门规则禁止授予自身未持有权限，禁止编辑本人岗位/所在部门规则及启停、上级调整 | [H-2] |
| H-3 | 印章原图下载改为 `company_manage` 权限并写审计日志；前端仅管理员拉取 Blob 预览 | [H-3] |
| M-1 | `set-current` / `delete` 统一加载合同并校验 `can_view_contract` +（admin/legal 或负责人/管理人）+ `contract_manage_files`；归档/终止返回 409；路径使用安全解析 | [M-1] |
| M-2 | 管理人增删校验 `contract_grant` 权限键及管理关系 | [M-2] |
| M-3 | 归档/终止追加负责人/管理人/管理员或法务校验 | [M-3] |
| M-4 | 转交目标必须启用且具备 `contract_approve`；审批关系可见性排除 `transferred` 节点；转交候选人仅返回具备审批权的最小字段 | [M-4] |
| M-5 | 移除 `?token=` 鉴权；前端下载/预览改为带 Authorization 的 fetch + Blob URL；日志过滤器对 `token=` 脱敏 | [M-5] |
| M-6 | fields/render/docx/pdf/print/preview-source/system-vars 统一权限校验与停用模板校验；渲染接口限流和审计 | [H-1 / M-6] |
| M-7 | bootstrap 与相对方接口按权限最小化：低权限账号仅返回名称/分类，隐藏银行、税号、联系人、全量用户目录及公司银行信息；岗位/部门规则仅对管理菜单返回 | [M-7] |
| M-8 | 合同详情对 `renewed_from`/`renewals` 逐条做可见性过滤；文件/正文版本响应剔除 `stored_path`、`file_hash` | [M-8] |
| M-9 | 上传接口仅允许 `attachment` / `sealed_scan`，拒绝客户端 `draft`；`file_type` 白名单 `main|pageN` | [M-9] |
| M-10 | 合同部门必须为启用部门，非管理员只能选择本人部门；创建、编辑、外部登记、已签录入统一校验 | [M-10] |
| L-1 | 新增 `safe_upload_path()`（realpath + commonpath 断言），所有文件读取/删除/模板/印章路径统一走安全解析 | [L-1] |
| L-2 | 全局响应头：`X-Content-Type-Options: nosniff`、`Referrer-Policy: no-referrer`、`X-Frame-Options`、CSP | [M-5] |
| L-3 | 正文版本预览、模板源预览、印章查看、模板渲染/打印/导出均补写审计日志 | [L-3] |
| L-4 | 用户权限明细与权限预演接口收紧为 `user_manage` | [L-3 / L-4] |

### 兼容性与部署提示
1. 业务用户创建合同时的 `department` 必须是其本人部门（管理员/法务不受限），否则返回 422。
2. 电子章预览仅对「编辑已有合同」且合同启用印章时生效；新建合同保存前预览为不带章版本。
3. 前端已无 `?token=` 下载链接；旧客户端如仍依赖 URL 令牌会收到 401，需改用 Authorization 请求头。

---

## 上线前全检修复记录（2026-12-16）

由软件工坊全检（代码审查 + 安全审计 + QA）发现并修复，回归见 `test_e2e_prelaunch_fixes.py`（24 项全过）。

| 编号 | 问题 | 修复 |
| --- | --- | --- |
| F-1 | or/and 组审批节点转交后丢失 `sign_mode/group_id`，导致或签组无法结算、合同卡在审批中 | `app/api/approvals.py` 与 `app/approvals.py` 的 transfer 插入新节点时继承原节点的 `sign_mode/group_id`；补组转交 E2E |
| F-2 | 前端上传弹窗仍提供后端已拒绝的 `draft` 分类与 `annex/supplement` 盖章子类型 | `ContractDetail.vue` 移除 `draft`，盖章子类型改为 `main/page2..5`，后端白名单不变 |
| F-3 | 401 → `logout()` → `/auth/logout` 携带失效令牌再次 401 的递归请求风暴；`fetchBlob` 无 401 处理 | `api.js` 先清本地会话、用原生 fetch 吊销令牌、加重入保护；`request()`/`fetchBlob` 统一走 `handleUnauthorized` |
| F-4a | `/api/settings/company` 向任意登录用户返回公司银行账号/信用代码 | 按 `company_manage`/合同编辑权限裁剪，低权限仅返回 `company_name` |
| F-4b | 持 `department_manage` 的用户可将自己设为部门负责人，配合 department_manager 节点自审批 | 部门创建/编辑禁止非 admin 自任命负责人；自部门链禁止改 `manager_id` |
| F-4c | 无职责分离校验，合同发起人可审批自己的合同 | `_perform_approve` 拦截 approver==owner（非 admin）；admin 覆写写 `self_approve_override` 审计日志 |
| F-5 | 登录失败锁定仅按 username，可被恶意锁死 admin | 锁定键改为 (username, IP)；限制被追踪键上限防止内存无界增长 |
| F-6 | CSP 的 `script-src` 含 `unsafe-inline` | 全局收紧为 `script-src 'self'`；打印页内联脚本改用一次性 nonce 放行并设置独立 CSP |
| F-7 | `contract_body.py` 两处仍裸 `os.path.join(UPLOAD_FOLDER, stored_path)` | 统一改用 `safe_upload_path()` |
| F-8 | `create_token` 默认 `token_version=0` 易签出立即失效令牌 | 去掉默认值，强制调用方显式传版本 |
| F-9 | 生产 compose 允许空 `ADMIN_PASSWORD`（默认 Admin@123） | `docker-compose.prod.yml` 改为 `${ADMIN_PASSWORD:?...}` 强制必填；`.env.example` 同步 |
| F-10 | 限流阈值未纳入配置模板 | `config.py` 增加 `TEMPLATE_RENDER_RATE_LIMIT/WINDOW`，`.env.example` 补说明 |

### 部署验收（已在本机修复后实例验证）
- `GET /` 返回完整安全头，CSP 为 `script-src 'self'`（无 unsafe-inline）。
- `GET /api/meta/bootstrap?token=<任意值>` 返回 401（URL 令牌不再鉴权）。
- 管理员登录 200；全量 18 个 E2E（664 断言）+ pytest 28 项 + 前端构建全绿。
- CI `.github/workflows/tests.yml` 已纳入 `test_e2e_prelaunch_fixes.py`。
