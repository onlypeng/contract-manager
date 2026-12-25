# 轻量合同管理系统（Contract Hub）

一套面向中小团队的合同全生命周期管理系统：从模板制作、合同起草、审批、盖章件归档，到台账查询、收付款计划、补充协议、提醒与审计，全部在一个 Vue 单页应用中完成。后端使用 Flask + SQLite，不依赖外部数据库；Word → PDF 优先交给本机 WPS / LibreOffice，保证预览、打印、归档三者版式一致。

---

## 1. 快速开始

### 1.1 本地开发

```bash
# 后端依赖
python -m pip install -r requirements.txt

# 前端依赖与构建
cd web
npm install
npm run build
cd ..

# 启动服务（默认 http://localhost:8000）
python wsgi.py
```

开发前端时可另开终端执行 `npm run dev`，通过 Vite 代理访问后端；生产/本地一键运行请直接读取 `web/dist`。

首次启动会在空库中**只创建 admin 账号**：

- 用户名：`admin`
- 默认密码：`Admin@123`
- 可用环境变量 `ADMIN_PASSWORD` 覆盖默认密码
- 如需法务/业务/财务/观察员演示账号，可在容器内执行 `python seed.py`

> 登录后请立即在「修改密码」中更换默认密码。

### 1.2 Docker Compose

```bash
# 本地构建
docker compose up -d --build

# 生产：拉取 GHCR 镜像（先 cp .env.example .env 并填写 SECRET_KEY）
docker compose -f docker-compose.prod.yml pull
docker compose -f docker-compose.prod.yml up -d
```

`docker-compose.gotenberg.yml` 提供独立转换服务的示例；设置 `GOTENBERG_URL` 后，Word → PDF 会优先交给 Gotenberg（要求 8.32.0 以上）。

**后台在线升级（无需重建镜像 / 不重复下载依赖）**

镜像只承载运行环境（Python 依赖、字体、LibreOffice），应用代码存放在数据卷的版本目录中：

- 生产编排 `docker-compose.prod.yml` 已启用 `APP_UPGRADE_ENABLED=1`，入口脚本首次启动会把镜像内基线代码释放到 `data/releases/`，并由内置 supervisor 通过 `/app/current` 软链接启动 gunicorn。
- 发版时在开发机构建前端后执行 `python scripts/build_release.py`，生成 `dist/contract-manager-release-<版本>.zip`（仅含 `app/`、`web/dist/`、`wsgi.py`、`config.py` 等程序文件，约 5MB）。
- 管理员在「系统设置 → 系统升级」上传该 zip：服务端会校验包结构/路径/语法，先备份 SQLite 数据库到 `data/upgrade/backups/`，把新版本解压到 `data/releases/`，原子切换 `current` 链接并写入重启请求；supervisor 随即平滑重启 gunicorn 加载新代码。镜像、LibreOffice、字体与 Python 依赖都无需重新下载或重建。
- 升级历史记录在 `data/upgrade/history.json`；页面「升级历史」每行提供还原按钮，也可手工将 `data/releases/.current` 改回旧版本目录后重启容器并用备份数据库恢复。
- **数据库同步迁移与变更记录**：升级时先对数据库副本用新版本代码做迁移预检；通过后备份数据库、在切换版本时对正式库执行新版本的 `init_db` 迁移（表结构、字典/标签数据迁移等全部幂等执行）；若正式迁移失败会回滚软链接并恢复数据库备份。升级前后对数据库做逻辑指纹比对（表结构哈希 + 数据哈希 + `user_version`，兼容 WAL 模式），历史记录标注数据库「已变更 / 无变更」及结构变更、数据变更明细；旧记录兼容显示为「已迁移」。
- **升级进度与强制刷新**：上传升级包与自动下载升级均改为后台异步任务，升级页显示实时进度对话框（百分比进度条、当前阶段、目标版本、错误明细），阶段包括上传（浏览器端 XHR 进度）/ 检查更新 / 下载升级包 / 校验 SHA-256 / 解压代码校验 / 备份数据库 / 预检迁移 / 切换版本 / 执行迁移 / 重启服务 / 完成；进度写入 `data/upgrade/progress.json`，服务重启后新进程可继续回报结果；失败会显示后端错误明细与「手动刷新页面」；成功后前端自动强制刷新（带 `_upgrade` 时间戳参数绕过缓存，加载完成后清理地址栏参数）。意外刷新页面时会自动恢复正在进行的进度对话框。
- **在线升级网络设置**：升级页可设置「网络代理（HTTP/HTTPS）」与「GitHub 代理（下载加速前缀，如 `https://ghproxy.net/`）」，保存于 `data/upgrade/settings.json` 并即时生效；网络代理用于访问更新源（GitHub API）与下载升级包（`urllib` ProxyHandler），GitHub 代理仅对 `github.com` 等 GitHub 下载地址在原地址前拼接前缀；也可用环境变量 `UPDATE_PROXY` / `UPDATE_GITHUB_PROXY` 作为默认值，页面保存后以页面设置为准（清空保存即禁用）。
- **历史版本还原与数据丢失判断**：升级历史每条记录提供「还原到 <版本>」按钮（当前记录会还原到升级前版本）。还原任务为异步后台任务并显示还原进度（校验目标版本 → 备份当前数据库 → 恢复该版本对应的数据库备份 → 切换版本 → 重启服务），完成后强制刷新。系统按「离开目标版本时的升级前备份」定位与目标版本兼容的数据库备份，并与当前数据库指纹比对：如备份后新增/修改了业务数据，确认弹窗会以红色标题提示「还原将丢失数据」并说明将恢复备份、丢失变更；若仅发生升级迁移且无后续业务数据改动则提示不会丢失业务数据；还原前始终先备份当前数据库（`pre-restore-*.db`）以便手工找回，还原动作同样写入操作日志与历史记录（方式=还原）。
- **计价方式扩展为六种 + 合同管理人部门/细粒度授权 + 台账多选批量操作（v2.27.0）**：计价方式在原付款类三种之外新增收款类三种，统一命名为「付款 / 付款按量 / 付款+付款按量 / 收款 / 收款按量 / 收款+收款按量」；合同管理人既可授权给具体用户，也可授权给整个部门（该部门全体成员生效），并按「查看 / 修改 / 管理文件 / 删除」分别控制权限，修改权限后可随时调整或移除；合同台账支持行多选，选中后出现批量操作栏（批量归档、批量设置分组、批量添加/移除标签、导出所选、批量删除），逐份按单条权限校验并汇总成功/失败明细。
- **统一授权架构：用户 / 部门 / 职位三类授权对象，职位三种归属，固定金额可为 0（v2.28.0）**：新增 `app/authz.py` 作为「授权对象 + 职位归属 + 合同授权匹配」的唯一事实源——合同管理人授权对象支持**具体用户 / 整个部门（含下级部门）/ 职位（全体任职者）**，均按「查看 / 修改 / 管理文件 / 删除」粒度控制；职位归属分为**部门通用**（所有部门可担任）、**部门独有**（所属部门及下级部门可担任）、**独立于部门**（不归属部门体系，任意部门可担任，如系统管理员），用户选岗、职位管理与后端校验统一按归属类型判断；固定金额模式（付款 / 收款）及混合模式的金额允许填写 0（空值仍必填），处理费明细与统计口径不变。
- **前端权限消费统一为权限键（v2.31.0）**：新增 `web/src/permissions.js` 提供 `usePermissions()`（`can(key)` / `canAny(...)` / `canAll(...)`、`dataScope`、`dataScopeLabel`）、`hasPermission(key)` 与全局 `v-perm` 指令（支持 `v-perm="'key'"` 与 `v-perm:all="['k1','k2']"`，隐藏而非移除并随权限刷新响应）；布局、工作台、合同台账/详情入口、模板、相对方、分组/标签视图、审批、用户/部门/职位/流程/字典/邮件/升级等全部页面改为直接使用后端权限键判断按钮与菜单（按钮可见键 = 后端校验键）；前端页面不再读取 `meta.permissions` 的 `menus.*` / `can_*` 旧别名（后端仍按目录生成兼容别名供外部调用）；合同详情内的合同级能力标志（`permissions.can_edit` 等）仍保留，用于描述单份合同上的可操作性。
- **权限系统架构重构（v2.30.0）**：权限系统整理为“单一事实源 + 统一决策 + 声明式鉴权”——`permission_catalog.py` 新增 `Perm` 权限常量、meta/bootstrap 权限载荷全部由目录自动生成（保留旧 `menus.*`/`can_*` 别名并新增 `data_scope` / `data_scope_label`）；部门/岗位/用户规则写入遇到未知权限键返回 422 不再静默丢弃；所有 `/api` 路由必须显式声明 `@api_permission_required`、`@allow_ticket`、`@public` 或登录白名单；`permissions.py` 统一 `contract_capabilities`（详情与接口共用能力矩阵）与 `can_grant_managers`（仅发起人/特权角色 + `contract_grant`，**禁止管理人转授权**）；去除 `legal` 可见性硬编码，全量可见由 `data_scope_all` 键表达，个人规则 `!data_scope_all` 可真正收回；数据范围匹配改为 `department_id` 优先、部门名称仅作旧数据回退，SQL 与单对象判断共用同一份范围解析；删除全部未注册的旧版 Jinja 蓝图路由死代码。
- **功能权限与数据范围分离（v2.29.0）**：权限目录新增「数据范围」组（`data_scope_all` 查看全部部门合同 / `data_scope_department_tree` 查看本部门及下级部门合同 / `data_scope_department` 查看本部门合同），与菜单、按钮等功能权限分离；默认角色基线为 admin/legal → 全部部门、business/viewer → 本部门、approver → 仅审批与本人/被授权合同。**部门通用 / 部门独有职位受所在部门数据范围掣肘**：其规则不能突破「角色 + 部门层」确定的数据范围上限（例如各部门「部长」职位授予 `data_scope_all` 仍只能看到本部门合同，权限预览会标记 `position_restricted`）；跨部门查看需将 `data_scope_all` 授予对应部门（如**法律部/法务部**的部门规则，部门成员及其部长即可查看全部部门合同）、授予**独立于部门**的职位（如集团法务总监），或作为个人特例授予；部门规则还可授予本部门及下级部门范围或禁止默认部门范围（降为仅本人/被授权合同）。

**数据字典 · 系统配置**

数据字典新增内置类型「系统配置」（`system_config`），用于维护单项值参数，编辑选项的「配置值」保存后即时生效：

| 配置项 | 键 | 默认 | 说明 |
| --- | --- | --- | --- |
| 附件数量上限（个/合同） | `attachment_max_count` | 20 | 单个合同普通附件总数上限 |
| 附件大小上限（MB/个） | `attachment_max_size_mb` | 20 | 单个普通附件大小上限 |
| 合同大小上限（MB/合同） | `contract_max_size_mb` | 500 | 单份合同全部文件合计大小上限，0 为不限 |
| 合同数量上限（份） | `contract_max_count` | 0 | 系统内合同总数上限，0 为不限 |

旧的「附件数量上限」「附件大小上限」字典类型会自动合并进「系统配置」；「附件允许类型」仍单独维护扩展名白名单。数据字典的「合同类型」默认增加「服务合同」「危废处置合同」等选项，可自行增删。

另外新增字典类型「合同文件上传类型」（`sealed_scan_ext`），用于维护上传盖章合同扫描件或照片时允许的文件格式扩展名：默认 PDF 文档（`pdf`）、JPG 图片（`jpg`）、JPEG 图片（`jpeg`）、PNG 图片（`png`），可自行增删、启停、调整显示名称；各上传盖章合同页面的上传控件 `accept`、格式提示、上传接口的扩展名与文件头（魔数）校验均读取该字典，已被盖章合同文件使用的格式只能停用不能删除。

**版本号、GitHub Releases 与镜像命名**

- 程序版本号定义在根目录 `VERSION`（当前 `2.36.0`），并出现在登录页、侧栏页脚（`轻量合同管理系统 v2.36.0`）、「系统升级」页面及 `/api/meta/version` 接口。
- `.github/workflows/release.yml` 自动发布程序升级包：推送到 `main`/`master`、推送 `v*` 标签或手动触发时，自动构建前端并执行 `python scripts/build_release.py`，把 `dist/contract-manager-release-<版本>.zip` 与 `.sha256` 上传到 GitHub Releases（标签/发布名取 `v<VERSION>`；同版本重复推送会覆盖更新该 Release 的包文件）。普通程序升级只需提升 `VERSION` 并推送到 `main`，无需重建 Docker 镜像，即可在「系统设置 → 系统升级」一键检测更新并自动升级，或直接下载 zip 手动上传。
- Docker 镜像同样带版本：GHCR 会额外推送 `ghcr.io/onlypeng/contract-manager:<版本>`（如 `:2.36.0`）标签，镜像内写入 `org.opencontainers.image.version` 标签；生产可在 `.env` 中设置 `IMAGE_TAG=2.36.0` 固定版本。
- 本地构建镜像可执行 `python scripts/build_image.py`，生成的镜像名为 `contract-manager_<版本>`（同时打上 `contract-manager:<版本>` 别名）；加 `--save` 会同时导出 `dist/contract-manager_<版本>.tar`。
- `.github/workflows/docker.yml` 仅在**环境/打包相关文件变更**时构建并推送镜像（`Dockerfile`、`.dockerignore`、`requirements.txt`、`web/package.json`、`web/package-lock.json`、`deploy/**`），修改工作流或普通业务代码不会触发镜像重编译；普通程序变更只走 `release.yml` 的 Releases 升级包。需要强制重建镜像时可在 Actions 页面手动触发 `workflow_dispatch`（`force=true` 为默认值）。

镜像采用多阶段构建：前端在 `node:20-slim` 中打包后只复制 `web/dist`；运行层基于 `python:3.12-slim-bookworm`，使用无界面版 LibreOffice（`libreoffice-writer-nogui`）、精简中文字体（文泉驿正黑）并清理 apt/文档缓存，避免把完整桌面套件和 Noto CJK 全字库打进镜像。如部署环境已配置 Gotenberg、不需要镜像内置 LibreOffice，可构建更小的 lite 版：

```bash
docker build --build-arg INSTALL_LIBREOFFICE=0 -t contract-manager:lite .
```

### 1.3 关键环境变量

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `SECRET_KEY` | 开发用随机串 | 生产环境必须替换为强随机字符串；`PRODUCTION=1` 时仍为占位值会拒绝启动 |
| `PRODUCTION` | `0` | 设为 `1` 启用生产防呆（拒绝默认/占位 SECRET_KEY）；`docker-compose.prod.yml` 已默认设置 |
| `LOG_FORMAT` | `text` | 设为 `json` 输出结构化 JSON 日志（便于采集） |
| `LOG_LEVEL` | `INFO` | 根日志级别 |
| `DATABASE_PATH` | `data/app.db` | SQLite 数据库路径 |
| `UPLOAD_FOLDER` | `uploads/` | 模板、正文、附件、印章存储目录 |
| `CONTRACT_ARCHIVE_LOCATION` | `合同档案（纸质原件）` | 全公司统一的合同纸质原件存放位置（不按用户/部门区分），修改后启动时自动同步到全部合同记录 |
| `ADMIN_PASSWORD` | 空（使用 `Admin@123`） | 首次启动时 admin 密码 |
| `SEED_AUTO` | `1` | 设为 `0` 则完全禁用首次建号 |
| `PDF_CONVERTER` | `auto` | `auto` / `wps` / `libreoffice` / `word` / `gotenberg` / `builtin` |
| `GOTENBERG_URL` | 空 | 外部转换服务地址 |
| `SCHEDULER_ENABLED` | `1` | 多 worker 时只在一个实例开启定时扫描 |
| `DAILY_SCAN_HOUR` / `DAILY_SCAN_MINUTE` | `9` / `0` | 每日到期提醒扫描时间 |

合同纸质原件的「存放位置」全公司统一（`CONTRACT_ARCHIVE_LOCATION`，默认「合同档案（纸质原件）」），由后端自动记录；合同编辑器与详情页已不再展示该项（如不需要纸质归档可忽略），历史与新建合同记录仍按该目录写入，用户管理中无个人默认位置设置。

邮件/SMTP 与本公司信息均从后台页面写入数据库，不依赖环境变量；`.env.example` 中的 SMTP 变量仅作为从未保存过设置时的兜底默认值。启用邮件提醒：在「系统设置 → 邮件设置」勾选启用、填好 SMTP 主机/端口/账号与收件人并保存；每日扫描（默认 9:00，服务启动时也会扫一次）会把当天新生成的到期/待盖章提醒汇总成一封邮件发出，发送成功后提醒标记为已发送，不会重复投递。465 端口走隐式 SSL，其他端口可按需开启 STARTTLS。可用 `python tests/e2e/test_email_reminder.py` 做端到端自测（内置本地 SMTP 捕获服务，无需外部邮箱）。

---

## 2. 功能模块

| 模块 | 入口 | 能力 |
| --- | --- | --- |
| 工作台 | `/` | 顶部快捷入口（合同台账 / 分组视图 / 标签视图 / 外部登记 / 录入已签 / 新建合同，按权限显示）；KPI 概览（合同总数、付款金额合计、收款金额合计、按量计费合同与处理费项数、需关注续签标签）；合同状态卡片与状态分布、计价方式分布（六模式：付款 / 付款按量 / 付款+付款按量 / 收款 / 收款按量 / 收款+收款按量）、近 12 月新增金额、合同到期分布、相对方金额 TOP6、处理费项目汇总、分组分布；未来 30 天到期、待办审批、待上传盖章件、收付款概览、标签续签提醒（与标签视图同一续签状态口径）、最近更新合同；**卡片点击携带查询条件跳转**：合同台账（状态卡片/状态分布→`status`，KPI 付款金额合计→`pricing_type=fixed_total,unit_price,mixed`，收款金额合计→`pricing_type=receivable_fixed,receivable_unit,receivable_mixed`，按量计费合同→`pricing_type=unit_price,mixed,receivable_unit,receivable_mixed`，计价方式分布→`pricing_type`，到期分布→`expiry`（overdue / within30 / 31_90 / 90plus），相对方 TOP6→`counterparty`，处理费项目→`fee_item` + `fee_unit`，未来 30 天到期「查看全部」→`expiry=within30`，标签续签提醒行→`tag`）；**标签视图**（KPI「需关注续签标签」→`renewal=expired,expiring`；标签续签提醒「标签视图」→`renewal=expired,expiring,pending`）；**分组视图**（分组分布各行→`keyword=分组名`，「分组视图」按钮→分组视图）；任意数据变更后自动刷新 |
| 合同台账 | `/contracts` | 统一台账（按「来源」区分系统内创建 / 外部登记 / 已签录入）：多条件筛选（来源/状态/关键词；高级筛选：分组 / 合同类型 / **计价方式（多选，字典六模式「付款 / 付款按量 / 付款+付款按量 / 收款 / 收款按量 / 收款+收款按量」任意组合）** / 到期范围 / 合同分组 / 合同标签 / 结束日期区间 / 排序；URL 支持 `pricing_type` 多值（逗号分隔或重复参数，旧组合值 `payment`/`variable` 仍兼容）、`expiry`、`fee_item`/`fee_unit`、`counterparty`、`tag` 等，筛选条件与 URL 双向同步，页签被缓存时从工作台携带新条件跳转也会立即应用并刷新）、全文检索（含正文/备注，FTS5 trigram + LIKE 回退）、排序、Excel 导出、批量导入（.xlsx/.csv，逐行校验）、状态流转、非本人合同授权管理；**行多选与批量操作**：勾选后可批量归档、批量设置分组、批量添加/移除标签、导出所选（`/api/contracts/export?ids=…`）、批量删除（需管理员或无权限受限的删除授权），逐份按单条权限校验并弹出成功/失败明细；来源=已签录入时显示已签概览统计，已签合同行可直接编辑/归档 |
| 已签合同录入 | `/signed-contracts/new`、`/contracts?source=signed` | 双方已签字盖章合同的补录：多页扫描件上传（必填）、直接进入「已签署」（免审批）；已签合同深度并入合同台账，靠「来源=已签录入」筛选区分（原 `/signed-contracts` 自动跳转 `/contracts?source=signed`）；与「外部登记」区分（后者仅对方盖章，需我方审批） |
| 新建/编辑合同 | `/contracts/new`、`/contracts/:id/edit` | 基本信息、模板填写、正文预览/打印/下载、电子章、归档信息；移动端动态表格以卡片式逐行编辑 |
| 合同续期 | `/contracts/:id/renew` | 复用原合同信息与模板值自动预填新周期，全部可手动覆盖；保存后走完整审批流程，记录续签来源与续签记录 |
| 外部合同登记 | `/contracts/external/new` | 对方盖章合同拍照/扫描上传（必填，可多页 PDF/图片），强制签订日期与到期日期；登记后可保存草稿或直接提交「外部合同审批」流程 |
| 我的待办 | `/approvals` | 审批通过/驳回/转交，勾选多条批量通过，待办红点与未读提醒 |
| 通知中心 | `/notifications` | 审批完成通知、待办提醒、已读状态 |
| 分组管理 | `/groups`、`/groups/summary` | 合同分组主数据：列表展示合同数 / 标签数，编辑弹窗展示引用信息（引用该分组的合同清单与标签清单，`GET /api/groups/:id` 返回 `linked`/`linked_tags`/`contract_samples`/`tag_samples`）；**修改分组名称时自动同步更新引用项**，同时更新所有引用该分组的合同（`contract.group_name`）与标签（`contract_tag_master.group_name`），接口返回 `renamed`/`synced`/`synced_tags` 并在提示中告知同步的合同与标签数量；删除分组时可选择迁移目标，合同与标签一并迁移（选择未分组时标签分组清空）；分组汇总（分组视图）入口在工作台「分组视图」按钮与分组维护页「分组汇总」按钮（受 `menu_group_summary` 权限控制），不占侧栏菜单；分组视图支持条件查询（关键词搜索分组名称/说明、状态启用/停用、合同情况有合同/暂无合同、重置）与条数统计，筛选条件与 URL 双向同步（`keyword`/`status`/`has_contracts`），从工作台或标签视图跳转可携带条件；页面顶部提供「工作台」「标签视图」互相跳转按钮（标签视图带入当前关键词条件）及刷新 |
| 标签视图 | `/tags/summary` | 按合同标签汇总可见合同：每个标签展示续签状态、合同总数 / 进行中 / 30 天内到期 / 外部合同 / 金额合计，另含「未打标签」行；**续签提醒开关**：标签主数据新增 `renewal_enabled`（默认开启），用于区分长期/年度合同与单次/一次性合同（如单次设备维修、单次技术支持）；关闭后标签视图显示「无需续签」、不计入需续签标签统计，工作台「标签续签提醒」也会忽略该标签；可在「标签维护」编辑弹窗设置，或由具备标签管理权限的用户在标签视图行尾「关闭提醒/开启提醒」快速切换（`POST /api/tags/:id/renewal`）；**续签状态**按标签下最近到期的未终止、未归档合同自动判断（与「进行中」「30 天内到期」统计口径一致；`30 天内到期` 只统计未过期合同，已过期合同计入「需续签标签」而非该卡片）（`已到期需续签` / `即将到期` / `有效` / `已续签` / `已换公司签订` / `续签办理中` / `无需续签`），显示到期提示、最新合同编号与相对方；过期或 30 天内到期且具备续签权限时可点「续签」直达续期页；顶部展示启用标签数、合同总数、30 天内到期、需续签标签数、金额合计（均为去重口径）；点击行跳转合同台账并按该标签筛选（未打标签按 `tag=__none__` 筛选）；入口在工作台「标签视图」按钮，不占侧栏菜单；支持条件查询（关键词搜索标签/说明/分组/最新合同、分组筛选、**续签状态多选**、重置）与条数统计，筛选条件与 URL 双向同步（`keyword`/`group`/`renewal`，其中 `renewal` 为逗号分隔多值并兼容 `attention`=已到期+即将到期），从工作台携带条件跳转（如 KPI「需关注续签标签」→`renewal=expired,expiring`）会立即生效；页面顶部提供「工作台」「分组视图」互相跳转按钮（分组视图带入当前选中的分组关键词）及刷新 |
| 相对方管理 | `/counterparties` | 客商档案、税号、开户行、联系人，自动回填模板变量；可归属「分组维护」中的分组并关联多个标签，列表支持按分组/标签筛选；分组与标签改名/删除时自动同步引用 |
| 模板管理 | `/templates` | 上传/替换/停用 DOCX、DOC、PDF 模板，识别字段与必填项；支持在线预览原始模板（排版引擎转 PDF，无 WPS/LibreOffice 时用内置渲染兜底），可新窗口打开或下载预览 PDF；可归属分组并关联标签，列表按分组/标签筛选，分组与标签改名/删除自动同步引用 |
| 模板制作说明 | `/templates/guide` | 占位符规范、动态表格、PDF 表单域、固定变量、常见问题；入口为模板管理页「模板制作说明」按钮（受 `menu_template_guide` 权限控制），不占侧栏菜单 |
| 组织管理 | `/admin/users`、`/admin/departments`、`/admin/positions` | 用户与角色、部门管理、岗位管理（组织与权限配置） |
| 审批流程 | `/admin/flows` | 可视化审批流程设计、节点规则与启停 |
| 公司信息 | `/admin/company` | 本公司主体资料与电子章（供模板固定变量使用） |
| 系统设置 | `/admin/*` | 数据字典、邮件设置、操作日志 |

合同详情内还包含收付款计划、补充协议、正文版本历史（独立「正文版本」页签，可查看/下载每个草稿，审批通过的版本标记为「已定版」）、附件与盖章件管理。

「分组与标签」中，合同与标签共用同一份分组——即「分组维护」里的分组，分组只在分组维护中创建。标签的分组只能从中选择，不支持手动输入。**系统不内置任何标签**：新安装时标签列表为空，全部标签由用户在「标签管理」中自行创建并归类（可带分组或保持未分组）。合同编辑/外部登记/已签录入中选择分组后，合同标签只显示该分组的标签与未分组通用标签，切换分组会自动移除不属于新分组的已选标签。

**分组 / 标签引用同步**：「分组维护」编辑分组时弹窗展示该分组的引用信息（合同清单、标签清单及数量），修改分组名称后自动同步更新所有引用合同与标签的分组字段，并在返回提示与通知中给出同步数量；「标签管理」编辑标签时弹窗展示引用该标签的合同清单与数量，改名需勾选同步后一并更新所有合同上的标签引用，返回提示同样给出同步合同数量。删除分组时合同与标签一并迁移/清空，避免遗留失效引用。

**在线查看上传文件**：合同详情「文件」页签中，图片（PNG/JPG/GIF/WebP/BMP）默认在**弹窗**内查看；PDF / TXT / CSV 以及 DOCX / XLSX / PPTX（由服务端转换为经过转义的安全 HTML 预览页：DOCX 段落与表格、XLSX 工作表单元格、PPTX 每页文字）在**新标签页**单独打开；旧版 Office 与压缩包等格式会提示下载后查看。补充协议的盖章件同样支持在线查看与下载，查看动作记入操作日志。

查看/下载一律使用**真实 http(s) URL**，不再使用 `blob:` 协议：前端先凭登录态调用 `POST /api/auth/preview-ticket {res}` 签发一枚**短时效（10 分钟）、绑定单一资源、绑定 token_version 的预览票据**，把它作为 `?ticket=` 拼到内联接口 URL 上供 `<img src>` / 新标签页 / 下载链接使用。长期登录 token 永不进入 URL（不经 access log、历史记录与 Referer 泄露）；票据 scope 固定为 `preview`，仅在白名单预览/下载路由被接受，跨资源或登出后立即失效。内联接口仍兼容 Authorization header 直连。公司电子印章也走票据化 URL 显示。

**文件上传进度条**：所有 multipart 上传（合同附件/盖章件、外部登记、已签录入扫描件、正文版本、模板上传/替换、公司电子印章、批量导入）统一改走 XHR 上传并显示实时百分比进度条（fetch 无法观测上传进度）；升级包上传沿用既有的 XHR 进度对话框。

**计价方式（六模式：付款 / 付款按量 / 付款+付款按量 / 收款 / 收款按量 / 收款+收款按量）**：合同新增「计价方式」字段，来自数据字典 `pricing_type`（默认「付款」，可在字典中增删/启停/改默认）。付款与收款两类各含相同的三种计费形态：**固定金额**（付款 / 收款）——金额即签约应付/应收金额，必填且可为 0，计入台账合计、看板统计、审批阈值与合同正文 `{{合同金额大写}}`；**按量**（付款按量 / 收款按量）——金额留空、不进任何统计，改为登记一条或多条「处理费用明细」（每项 = 处理项目 + **计价依据** + 计价单位/说明；计价依据来自字典 `fee_pricing_basis`：默认「固定单价」需填写非负单价如污泥 800 元/吨、废渣 500 元/吨，允许 0；「交易时市场行情价」不填固定单价，可填写行情参考说明如「按交易当日市场行情价」，实际按交易时市场价结算，该类单价不参与看板价格区间统计），处理项目只从合同已勾选的标签中选择（标签随分组裁剪，故同时受分组与标签限制；需先在表单上方勾选合同标签，下拉才显示对应项目；旧合同已引用的项目会保留以免编辑时丢值；不再支持手工输入），实际消费金额（单价 × 实际量）不统计；**混合**（付款+付款按量 / 收款+收款按量）——金额与处理费明细均必填，金额计入统计、明细仅作商务条款。统计口径始终只有「金额」一项，处理费单价永不进入合计/看板/审批/大写；工作台按计价分布分别统计付款类与收款类金额。处理费明细存于 `contract_fee_item` 子表，贯穿新建/编辑/外部登记/已签录入，并在合同详情展示、Excel 导出为「处理费用明细」列（市场行情价项显示为「项目 市场行情价（说明）/单位」）；合同正文用表格变量 `{{表格:处理费用}}` + `{{列:项目}}`/`{{列:计价方式}}`/`{{列:单价}}`/`{{列:单位}}`/`{{列:说明}}` 渲染明细（市场行情价项的单价列渲染为「市场行情价」），系统变量 `{{计价方式}}` 渲染为字典标签，`{{合同金额大写}}` 仍基于金额字段换算（旧的 `{{单价}}`/`{{单价大写}}`/`{{计价单位}}` 标量变量已移除）。

### 2.1 角色、部门、岗位与精细权限

角色分为 `admin`（超级管理员，通配全部功能权限与数据范围）、`system_admin`（系统维护角色包）、`legal`、`business`、`approver`、`viewer`，支持自定义角色。权限判定集中在 `app/permissions.py`、`app/permission_catalog.py`、`app/data_scope.py` 与 `app/visibility.py`：功能权限仅来自角色包并集，数据范围仅来自数据范围策略，合同内能力来自合同 ACL；部门/职位/个人不再承载功能权限规则或禁止项。

- **合同归属与授权范围统一**：合同归属部门与管理人员合并为同一「归属与授权范围」模型——`contract_manager` 按 `subject_type`（部门 / 职位 / 人员）保存原子授权条目，每条独立携带查看 / 修改 / 管理文件 / 删除权限位；创建、外部登记、已签录入与合同详情编辑均使用 **部门 → 职位 → 人员 三级授权树**，三级均支持多选，每个勾选对象可单独设置权限，同一用户命中多条时权限取并集（无权限位条目拒绝）；无部门归属的通用/独立职位按全部在职任职者匹配，未分配部门人员仅按人员条目匹配，包含可见按授权锚点部门或匹配成员当前部门动态计算，且**包含关系只扩展查看，不扩展修改/文件/删除**
- 授权候选与校验按操作者可授权域过滤：`data_scope_all` 可选全部部门/人员（含无部门对象），`department_tree` 仅本部门及下级，`department` 仅本部门，`scope=self` 仅本人；可授予限位受操作者 `contract_edit / contract_manage_files / contract_delete` 权限键上限约束；非管理员/跨经办人管理人不能转授权；权限位仍受 `contract_grant` 约束。合同详情提供「编辑授权范围」弹窗与 `PUT /api/contracts/<id>/access-scopes` 全量同步接口，旧 `managers` 载荷及单条管理接口保持兼容
- **权限体系 v2：角色功能权限 + 数据范围策略 + 合同 ACL（v2.34.0 / v2.35.0 完成旧兼容层清理）**：权限模型重构为三层判定——**角色**只承载功能权限（统一 `resource:action` 目录，如 `contract:read`、`contract:update`、`user:manage`，多角色并集、仅正向授权、写/管理自动推导读权限，仅内置 `admin` 为通配超级管理员兜底）；**数据范围**独立为 `data_scope_policy` 表，按部门 / 职位 / 用户三类主体绑定 `self / department / department_tree / all`，命中多条取最高（部门策略沿组织树向成员生效），角色不再携带数据范围；**合同级 ACL** 仍是 `contract_manager`（用户/部门/职位 + 查看/修改/管理文件/删除），对单个合同显式授权具有权威性，负责人拥有合同内全部四项本地能力，其余操作要求角色权限且合同在组织数据范围内。取消职位功能权限、部门规则、个人规则及 `!key` 禁止项：职位只保留组织归属与数据范围；部门只保留组织树与数据范围；用户只分配角色、数据范围例外和合同 ACL。**v2.35.0**：后端路由、前端 `can()` 与 bootstrap 全部使用新键，删除旧键别名解析与 `menus.*`/`can_*` 兼容载荷；旧权限键、个人规则、部门/职位权限字段写入均返回 422；启动迁移（`app/permission_migration.py` 内置独立旧键映射）仍会把历史角色键、旧 `data_scope_*`、历史部门/职位/个人正向权限与旧 `SYS_ADMIN` 职位用户一次性转换到新模型。新增 `GET/PUT /api/admin/scope-policies`、职位/部门/用户接口 `data_scope` 字段，职位/部门/用户页面仅配置数据范围，角色页使用新目录（仅正向授权选择器）。**v2.36.0**：统一合同本地能力上限（负责人/管理员可授予四项合同内能力；`contract:manage_all` 跨经办人管理者可管理合同，但删除仍由 `contract:delete` 控制）；数据范围策略接口新增越权校验（非管理员不能设置超出自身范围或管理范围外的部门/用户/共享职位策略；新建/编辑用户时校验其继承到的部门/职位数据范围不得超过操作者）；用户列表展示生效数据范围与来源，用户页新增「数据范围策略」管理入口，部门/职位页按操作者自身范围禁用更高数据范围选项；权限选择器改为复选网格，自动锁定写/管理权限蕴含的读权限、禁用超出自身权限的权限项。
- **组织与岗位层级**：部门是树形结构（上级/下级部门）；职位有三种归属（`position.scope`）：**部门通用**（所有部门可担任）、**部门独有**（绑定所属部门，适用于该部门及其全部下级部门）、**独立于部门**（不归属部门体系，任意部门用户可担任，如系统管理员）；用户选岗时仅显示「本部门 / 上级部门独有职位 + 部门通用职位 + 独立于部门职位」，切换部门自动清空不兼容岗位，后端保存时按归属类型校验；修改部门独有职位的所属部门时若名下用户不在新部门子树内会被阻止（422）；部门列表按树序返回并带 `depth` 供前端缩进展示；删除部门时其部门独有职位随迁移目标调整（保留部门独有），无迁移目标时转为部门通用并清理该部门的合同授权；部门负责人审批节点在本部门无负责人时**沿部门树向上查找**最近的有效负责人，找不到时才回退任意负责人/管理员
- **权限链路（v2 简化模型）**：功能权限 = 用户所有启用角色包并集（`role_permission` 表，正向授权，`resource:action` 键；仅 `admin` 代码兜底全量）；数据范围 = `data_scope_policy` 按部门/职位/用户绑定 `self / department / department_tree / all`，取最高，默认 `self`；合同内能力 = 负责人隐式全量 / `contract_manager` 显式 ACL（权威）/ 否则角色功能键且合同位于组织数据范围内。`!key` 禁止项与个人规则已取消，旧数据在启动迁移时转为普通角色包与用户数据范围策略。`contract:manage_all` 的删除能力由 `contract:delete` 角色键或该合同的显式删除 ACL 决定；可授予的合同内能力上限（`actor_flag_ceiling`）直接派生自本人对该合同的实际本地能力（`contract_manager_flags`），包含显式 ACL 例外与组织数据范围，不再另按角色键独立计算。
- **数据范围（独立策略，不再作为权限键）**：`self`（仅本人经办/审批/被授权合同，默认）< `department`（本部门合同）< `department_tree`（本部门及下级部门合同）< `all`（全部部门合同）。部门策略沿组织树对成员生效（成员位于该部门或其下级部门）；职位策略对任职者生效；用户策略是用户级例外；命中多条取最高。管理员可在职位/部门/用户编辑弹窗或 `PUT /api/admin/scope-policies` 配置。
- **岗位管理（组织管理 → 岗位管理）**：可新增岗位（名称、编码、**归属类型（部门通用 / 部门独有 / 独立于部门）**、所属部门（部门独有时必填）、**数据范围**、说明、排序、状态），支持按归属类型/部门筛选；职位不再配置功能权限；删除被用户引用的岗位会被阻止，删除职位时同步清理其合同授权与数据范围策略
- **系统管理职能由角色承载**：预置内置角色 `system_admin`（用户、角色、部门、职位、流程、字典、公司、邮件、日志与系统升级等功能权限）；内置「**系统管理员**」职位（code `SYS_ADMIN`）仅保留独立于部门的组织属性，不再携带功能权限；`admin` 角色继续作为超级管理员兜底；顶部账号下拉显示当前岗位名称
- **精细权限目录**（4 组 46 项 `resource:action`）：合同与审批（20）、基础数据与工作台（16）、组织与权限（11）、系统维护（1）；旧 `menu_*` / `contract_*` / `*_manage` 等 55 个键保留为兼容别名，不再出现在角色编辑目录中
- **菜单权限驱动入口（侧栏保持精简）**：侧栏只保留主导航（工作台 / 合同台账 / 待办审批 / 分组与标签 → 分组维护、标签管理 / 相对方管理 / 模板管理 / 组织管理 / 审批流程 / 公司信息 / 系统设置 → 数据字典、系统升级、邮件设置、操作日志）；已签合同（深度并入合同台账，来源筛选「已签录入」）、通知中心（顶栏铃铛）、分组汇总（工作台与分组维护页按钮）、模板制作说明（模板管理页按钮）不再单独占侧栏菜单。4 项菜单权限仍控制各自入口：`menu_signed_contracts` 控制台账来源「已签录入」选项，`menu_notifications` 控制顶栏通知铃铛，`menu_group_summary` 控制工作台「分组视图」与分组维护页「分组汇总」按钮，`menu_template_guide` 控制模板管理页「模板制作说明」按钮
- **合同录入前置筛选**：新建 / 外部登记 / 续期 / 已签录入页面把「分组与标签」放在最上方，模板与相对方下拉即时按分组和标签收窄（未分组记录视为通用项仍可选，可切换「仅看本分组」并一键清除筛选；当前已选值始终保留，避免编辑旧合同时丢失关联）；相对方与模板同样在各自管理页维护分组与标签，并随分组/标签改名、删除自动同步引用；「用此模板新建合同」会带入模板的分组与标签
- **权限透明化**：用户列表「权限」可查看最终功能权限（角色并集 + 新键）、数据范围与数据范围来源（策略/角色旧配置/默认），以及是否管理员；接口 `GET /api/admin/users/<id>/permissions` 与 `POST /api/admin/permissions/preview`（支持 `roles`、`department_id`、`position_id`、`data_scope`）
- **前后端一致**：`/api/meta/bootstrap` 返回 `permissions.menus` 与 `permissions.can_*` 权限位驱动侧边菜单、页面按钮显隐；后端接口通过 `api_permission_required(...)` 做同样的权限校验，隐藏按钮的同时接口不可绕过
- 角色管理页使用新的 `resource:action` 权限选择器（`PermissionPicker.vue`，仅正向授权）；职位/部门/用户编辑页改为数据范围选择，不再配置功能权限规则
- 所有关键操作写入 `operation_log`
- **删除合同**（`admin` 且需 `contract_delete` 权限，或被授予「删除」权限的合同管理人）：合同详情「更多操作 → 删除合同」或台账勾选后「批量删除」，填写删除原因后软删除；合同从台账、看板与统计中隐藏（文件与操作日志保留），待办通知自动清理，删除动作含原因写入操作日志；删除后合同号可重新使用
- **输入特征校验**：`app/validators.py` 的 `FIELD_RULES` 与 `web/src/validators.js` 的 `FIELD_RULES` 是同一套字段→规则映射（唯一事实源，两侧镜像），覆盖联系电话（手机/座机）、电子邮箱与邮箱列表、统一社会信用代码（18 位）、银行账号、金额（严格十进制、最多两位小数、合同金额非负 / 收付款金额必须大于 0 / 补充协议金额变动可负）、日期（真实日历日期）、编码、用户名、密码、SMTP 主机与端口、代理 URL、排序号、以及标题/名称/备注等文本长度上限；**全部带输入的表单与弹窗**（合同/外部登记/已签录入/续期、合同详情的收付款·补充协议·签署·终止·删除·管理人·上传、相对方、公司信息、邮件设置、用户/部门/职位/分组/标签、数据字典、流程设计与流程列表、模板、系统升级设置、审批与外部通知邮箱、修改密码、台账筛选与批量导入）提交前统一调用 `firstFieldError`，后端所有对应写入口统一调用 `validate_fields` 或严格 `parse_amount`，错误文案一致且去重；名称长度按场景通过 `limits` 覆盖（分组/标签/部门/职位 50，相对方 100，合同标题 200）；空值视为未填写，不参与格式校验；跨字段逻辑（日期先后、日期区间、金额范围、变更后到期日不早于生效日）前后端同步校验
- **表格异步操作**：所有列表页（合同台账、相对方、标签、分组、分组汇总、部门、职位、字典、用户、模板、流程、日志、审批、通知及合同详情内的文件/收付款/补充协议/管理人表格）统一接入 `web/src/asyncTable.js`：行操作（编辑/启停/删除/归档等）使用按钮级 loading 并防止重复点击，成功后立即本地更新该行、再在后台静默刷新列表与统计（不再整页遮罩）；筛选、搜索、翻页采用请求序号丢弃过期响应，关键词输入带防抖；各列表统一提供「刷新」按钮（静默刷新，不遮挡表格）；**增删改自动刷新**：`web/src/dataChange.js` 维护全局数据变更版本号，任意写接口（POST/PUT/DELETE）成功后由 `api.js` 自动通知，所有使用 `useTableLoader` 的列表页立即静默刷新（同一轮多次通知合并为一次请求），被页签 KeepAlive 缓存且当前未激活的页面会先标记待刷新，切回该页签时自动重新加载；工作台、合同详情、系统升级等非列表加载器页面通过 `useDataRefresh` 同样在数据变更后自动重载，跨页面新增/修改/删除后无需手动点击刷新
- **统一表格组件 DataTable**（`web/src/components/DataTable.vue`）：所有列表页改用统一表格组件——高度默认自动占满屏幕剩余空间（随窗口/筛选栏布局变化实时重算，表头固定、表体滚动），表头与单元格内容统一居中；表格底部内置分页栏，提供总条数、每页条数切换（10/20/50/100 条）、页码与页码输入跳转；列表页默认本地分页，合同台账与日志接入服务端分页（`/api/contracts`、`/api/admin/logs` 支持 `page_size` 参数并返回 `page_size`/`total_pages`）；详情页、弹窗与说明页的嵌入表格关闭自动高度与分页，仅统一居中
- **数据字典与分页条数配置**：数据字典页的「字典类型」侧栏高度默认占满屏幕剩余高度，与右侧选项明细面板在宽屏并列时严格等高（两侧卡片共用同一计算高度，右侧表格弹性填满面板剩余空间），类型超出时内部显示纵向滚动条（窄屏上下堆叠时自动回退为受限高度）；「表格每页条数」为独立内置字典类型（`table_page_size`，与性别/币种同级，不占用「系统配置」）：启用选项即每页条数可选项（默认 10 / 20 / 50 / 100 条/页），设为默认的选项作为默认每页条数（默认 20 条/页）；后端经 `/api/meta/bootstrap` 的 `table_paging` 下发，在数据字典保存/启停/删除后即时生效；非数字或超出 1–200 的选项会被忽略，缺少有效默认项时回退最小选项，全部无效时回退内置默认值

前端菜单根据 `/api/meta/bootstrap` 返回的 `permissions.menus` 动态显示。

---

## 3. 技术架构

```text
浏览器 (Vue 3 + Vite + Element Plus)
        │  JSON API / Bearer Token
        ▼
Flask app (app/create_app)
        ├── app/api/*           REST 接口（统一 ok/fail 响应）
        ├── app/db.py           SQLite 连接、幂等迁移、字典与初始账号
        ├── app/template_fields.py  占位符解析、字段发现、DOCX 填充
        ├── app/table_fields.py     DOCX 动态表格行展开
        ├── app/docx_blocks.py      DOCX 段落/表格块解析（保真回退路径）
        ├── app/docx_to_pdf.py      WPS / LibreOffice / Gotenberg / Word 转换链
        ├── app/contract_body.py    正文 PDF 生成、归档、审批定版
        ├── app/search.py           合同全文检索（FTS5 trigram 索引 + 同步触发器）
        ├── app/flow_rules.py       审批流会签/或签与条件节点求值
        ├── app/permission_catalog.py 菜单/按钮权限目录与角色-部门树-岗位-个人权限解析
        ├── app/authz.py            统一授权架构：授权对象（用户/部门/职位）、职位归属类型与合同授权匹配
        ├── app/org_hierarchy.py    部门树遍历、上级继承、岗位适用子树与负责人向上查找
        ├── app/logging_config.py   文本 / JSON 结构化日志配置
        ├── app/seal.py             本公司电子章定位与盖章
        └── app/reminders.py       到期/待盖章扫描与邮件提醒
```

- **前端**：Vue 3 `<script setup>`、vue-router、Element Plus；主题变量集中在 `web/src/styles.css`；顶部多开页签导航以 RuoYi-Vue3 的 `TagsView` 为蓝本重构（`web/src/store/tagsView.js` 状态仓库 + `web/src/layout/components/TagsView/` 页签栏与 `ScrollPane` 滚动面板 + `web/src/layout/AppMain.vue` 页面渲染层，首页固定，按导航页开签并为子页面保留所属主页面状态；页签仅保存在内存中，刷新网页或退出登录会清空全部页签与页面缓存）。
- **后端**：Flask Blueprint + JWT；无 ORM，直接使用 `sqlite3`，WAL 模式。
- **鉴权吊销**：JWT 携带 `ver`，与 `user.token_version` 比对；退出登录、修改/重置密码、禁用或编辑用户时递增版本，旧令牌立即失效。
- **文档引擎**：DOCX 原样替换 + 真实排版引擎转 PDF；内置 PDF 渲染器作为无 WPS/LibreOffice 时的保底。
- **缓存/会话**：无 Redis；登录态由 JWT 保存在前端，未读数前端轮询 `/api/notifications/unread-count`。

### 3.1 目录说明

```text
app/                 后端业务代码
app/api/             REST Blueprint，按业务域拆分
app/*.py             业务函数层（被 API 复用，含旧模块名但均为现行依赖）
web/src/             前端源码：views 页面、layout 布局、api 封装、主题样式
web/dist/            构建产物，Flask 直接托管
data/                SQLite 数据库（持久化卷）
uploads/             模板、正文 PDF、附件、电子章（持久化卷）
tests/               pytest 单元测试（纯函数：工具、检索、流程规则、模板变量、配置安全）
tests/e2e/           独立端到端测试与演练脚本（隔离临时库，不触碰 data/app.db）
tests/e2e/test_e2e_*.py  端到端测试（冒烟/审批/安全/流程规则/批量操作/外部/已签/续期/标签等）
tests/e2e/test_e2e_authz_regression.py  越权回归测试（覆盖 API_SECURITY_AUDIT.md 全部 H/M/L 项）
tests/e2e/test_e2e_prelaunch_fixes.py   上线前全检修复回归（组转交/职责分离/公司信息最小化/CSP 等）
tests/e2e/test_email_reminder.py / tests/e2e/test_backup_restore.py   邮件与备份恢复演练
backup.sh / restore.sh   在线备份与校验恢复脚本
```

---

## 4. 核心操作逻辑

### 4.1 合同生命周期

```text
草稿 draft ──提交──▶ 审批中 approving ──全部通过──▶ 已通过 approved
   │                      │                         │
   │                      └──驳回──▶ 草稿            ├──上传盖章件──▶ 已签署 signed
   └──直接登记（外部合同）                           ├──归档──▶ 已归档 archived
                                                    └──终止──▶ 已终止 terminated
```

- 提交审批时按合同类型解析 `approval_flow`，逐节点创建 `approval_node`
- **外部合同审批**：对方盖章的合同经拍照/扫描上传登记（`source='external'`，盖章件必填且支持多页：主合同 + `page2…` 续页）；登记状态为草稿，提交后匹配 `approval_flow.source='external'` 的专属流程（默认为「业务部门复核 → 法务审核 → 管理员终审」，可在「审批流程」中编辑/停用）。审批通过后直接变为「已签署」（保留登记时的签订日期与签署人）；驳回回到草稿，可修改信息/补传扫描件后重新提交。停用外部流程时回退到对应合同类型 / default 流程
- **已签订合同录入**：双方已签字盖章完成的合同（纸质或系统外签署）深度并入合同台账，靠「**来源 = 已签录入**」筛选区分（`/contracts?source=signed`，原 `/signed-contracts` 自动跳转；`source='signed'`）：录入时强制上传已签署扫描件/照片（多页同样存为 `main`/`pageN`），填写签订日期与到期日期后**直接保存为「已签署」**、不创建审批实例；登记人及管理/法务可继续编辑基本信息（含签署人）、补传文件、归档或终止，台账行内直接提供编辑/归档操作，筛选已签来源时显示已签概览统计。台账「来源」筛选新增「已签录入」，导出列同步标识
- **合同续期**：状态为已通过 / 已签署 / 已归档的合同可在详情页点击「续期」进入 `/contracts/:id/renew`。续期页顶部可选择三种录入方式：**基于原合同新建**（标准审批）、**外部合同登记**（上传对方盖章件走外部审批）、**已签合同录入**（上传双方签署件直接归档）；三者都自动复用原合同的标题（加「（续签）」后缀）、类型、相对方、金额、币种、部门、分组、备注、模板及模板已填值，并按原期限推算新周期（新开始日期 = 原到期日次日，到期日保持原合同时长，签订日期默认当天），全部可手动覆盖。三种方式都**支持上传盖章新合同扫描件/照片**，并各自走对应流程；保存后均记录 `renewed_from_id` 形成续期链，原合同与续期合同详情互相展示「续签来源 / 续签记录」，台账标题旁标记「续签」，续期合同可再次续期
- 节点支持会签/或签（`sign_mode`: `single` / `or` / `and`）与条件门（按金额、类型等字段比较决定是否启用该节点）；或签任一人通过即流转，会签需全部通过
- 待办页可勾选多条「批量通过」；即使流程中有多条待办，每条独立校验，已流转的会自动跳过
- 审批通过后调用 `freeze_contract_body()`，把当前正文 PDF 标记为定版；之后重新生成会产生新版本
- 审批完成可选择站内通知接收人及外部邮箱，通知写入 `notification`，待办提醒按节点去重
- 合同台账「批量导入」支持 .xlsx / .csv，或粘贴带表头的 CSV；逐行独立校验，失败行带原因返回且不影响其他行；提供导入模板下载

### 4.2 模板填写与正文生成

1. 上传模板 → `parse_document()` 抽取段落 → `extract_fields_from_paragraphs()` 发现 `{{字段}}`
2. PDF 额外读取 AcroForm 表单域；DOCX 额外读取 `{{表格:...}}` 标记行
3. `/templates/:id/fields` 统一返回字段清单，前端生成输入框、下拉框、日期框或表格编辑器
4. 创建合同时，用户值与固定变量（本公司/相对方/合同信息）在后端合并；**用户显式输入优先，包括空值**
5. `render_filled_docx()` 在 DOCX XML 中替换占位符并展开表格行 → `convert_docx()` 调 WPS/LibreOffice 生成 PDF
6. 预览、打印、下载 PDF、归档正文全部复用 `generate_body_pdf()` 这一条路径

### 4.3 预览与打印

前端只保留两个统一方法：

- `previewDocument(kind)`：`kind=source` 预览原始模板（占位符保留）；`kind=filled` 预览填写后的合同正文
- `printDocument(kind)`：后端把对应 PDF 逐页栅格化为 150 DPI PNG，嵌入带 `@page A4` 的 HTML，页面加载后自动唤起打印

这样避免浏览器内置 PDF viewer 跨窗口 `window.print()` 打错页面的问题；打印内容与 WPS 打开样式一致。

### 4.4 数据模型概览

主要表：

- 主数据：`user`、`department`、`contract_group`、`counterparty`、`dict_type`、`dict_entry`
- 模板：`contract_template`（含 `required_fields`）
- 合同：`contract`（含 `template_values`、`seal_enabled`、`source`、`group_name`）、`contract_file`、`contract_manager`
- 扩展：`contract_payment`、`contract_supplement`
- 审批：`approval_flow`、`approval_flow_node`、`approval_instance`、`approval_node`
- 通知与提醒：`notification`、`reminder`
- 系统：`app_settings`、`operation_log`、`contract_sequence`

所有迁移在 `app/db.py::init_db()` 中幂等执行；老库的自由文本部门/分组/相对方会自动导入主数据表。

---

## 5. 模板制作规范

### 5.1 普通占位符

在 Word/WPS 中用双大括号标记需要填写的位置：

```text
合同编号：{{合同编号}}
乙方：{{相对方名称}}
服务内容：{{服务内容}}
```

- 同一字段出现多次只需填一次
- 字段名不要包含大括号；建议中文、简洁、见名知意
- 字段名含「日期/时间」→日期选择器；含「金额/数量/天数」→数字框；含「内容/说明/条款」→多行文本
- 固定变量由系统自动填充：`本公司名称`、`相对方名称`、`合同编号`、`合同金额`、`合同金额大写`、`签订日期` 等 27 个，完整清单见「模板制作说明」页面；其中 `合同金额大写` 根据填写的合同金额自动换算为中文大写金额（如 1234.56 → 壹仟贰佰叁拾肆元伍角陆分），无需手工填写，前端实时预览与后端保存/渲染共用同一套换算规则；旧模板中的 `金额大写` 在上传 DOCX 时自动改写为 `合同金额大写`
- 自动填充值可手动覆盖，覆盖后不再随档案自动更新，点「还原」恢复

### 5.2 动态表格（DOCX）

服务清单、付款计划等需要按实际情况增减行的表格，使用**标记行**：

1. 在 Word 表格中做好表头和一行示例数据行
2. 在重复行任意单元格写入 `{{表格:表格名}}`，例如 `{{表格:服务明细}}`
3. 该行每个单元格写入 `{{列:列名}}`，例如 `{{列:服务内容}}`、`{{列:数量}}`
4. 也可省略「列:」直接写 `{{服务内容}}`，但不能与固定变量同名
5. 上传模板后，「模板管理 → 字段」会显示「动态表格」及其列；创建合同时出现可增删行的表格编辑器

示例：

| 服务内容 | 数量 | 单价 |
| --- | --- | --- |
| `{{列:服务内容}}{{表格:服务明细}}` | `{{列:数量}}` | `{{列:单价}}` |

渲染时标记行会被数据行替换，列宽、边框、字体、对齐方式全部保留；标记本身不会出现在最终合同中。

> 动态表格目前仅 DOCX 模板支持。DOC / PDF 模板中的静态表格仍会原样保留，但不能自动增删行。系统下载的 DOCX 示例模板已包含一张「服务明细」动态表格。

### 5.3 PDF 表单域

文字版 PDF 可用 Acrobat / LibreOffice Draw 添加文本框、下拉框；字段名会成为模板字段，下拉选项自动读取。签名字段不识别。填写值显示在打印预览与下载 DOCX 末尾的「表单填写内容」区，不写回原 PDF，避免中文字体乱码。

### 5.4 格式与保真

- **DOCX**：推荐格式。替换在原始 XML 上完成，字体、颜色、列宽、图片、页眉页脚、表格均保留；WPS 可用时由 WPS 转 PDF
- **DOC**：Word 97-2003，解析文本后重建 DOCX；复杂版式会丢失
- **PDF**：必须为文字版；扫描件无文字层，无法识别
- 上传时会校验文件头与扩展名一致，单文件上限 20 MB

---

## 6. 界面主题

主题在 `web/src/styles.css` 中统一定义，Element Plus 变量由同一组色板覆盖：

| 变量 | 色值 | 用途 |
| --- | --- | --- |
| `--app-primary` | `#4f46e5` | 主按钮、激活菜单、强调色 |
| `--app-primary-dark` | `#3730a3` | 悬浮/按下态 |
| `--app-primary-soft` | `#eef2ff` | 浅底、代码块、激活背景 |
| `--app-bg` | `#f4f6fb` | 页面背景 |
| `--app-surface` | `#ffffff` | 卡片、表格、面板 |
| `--app-ink` | `#162033` | 主文字 |
| `--app-ink-soft` | `#475569` | 次级文字 |
| `--app-muted` | `#8492a8` | 提示文字 |
| `--app-line` | `#e5eaf2` | 边框 |
| `--app-warn-bg/line/ink` | `#fff8ec` / `#ffe4b8` / `#92610a` | 提示框统一配色 |

字体栈：`Inter, -apple-system, BlinkMacSystemFont, Segoe UI, PingFang SC, Microsoft YaHei, sans-serif`。卡片圆角 16px，控件圆角 10px，带轻阴影。页面标题统一为「页面名 · 轻量合同管理系统」，侧边栏品牌为「合同管理 / CONTRACT HUB」。

**命名与布局规范**

- 菜单名与页面标题保持一致，统一为简洁名词（工作台 / 合同台账 / 待办审批 / 通知中心 / 分组管理 / 相对方管理 / 模板管理 / 组织管理 / 审批流程 / 公司信息 / 系统设置），动作页使用「动词+对象」（新建内部合同、新建外部合同、录入已签合同、批量导入、批量导出、编辑合同、流程设计）；合同台账功能按钮顺序固定为「新建内部合同 → 新建外部合同 → 录入已签合同 → 批量导入 → 批量导出」。组织与流程配置（用户、部门、岗位）归入「组织管理」，审批流程与公司信息为一级入口；「系统设置」只保留数据字典、邮件设置、操作日志；已签合同深度合并进合同台账，不再单独占菜单或分页签，统一以「来源」字段（系统内创建 / 外部登记 / 已签录入）区分并在筛选栏直接可选。
- 侧边导航折叠按钮位于侧栏右边缘（小圆形箭头）：收起为图标栏、再次点击展开，展开态点击同一按钮即可收起（含移动端覆盖层）；导航过窄时可滚动。
- 所有列表/表单页统一使用 `.page-heading`（左侧 `page-title` + `page-subtitle`，右侧 `page-actions`）；副标题统一为「功能定位 · 操作提示」的句式。合同详情页使用 `.detail-hero` 作为详情头，保持同一视觉体系。
- 按钮文案统一：列表主操作为「新建 XX / 录入 XX / 上传模板」；合同台账为「新建内部合同 / 新建外部合同 / 录入已签合同 / 批量导入 / 批量导出」；筛选区重置为「重置」；表单底部为「保存草稿 / 保存并提交审批 / 保存修改 / 保存并查看」；弹窗确认动作为「确认 XX」（确认上传、确认保存、确认删除、确认终止等），弹窗内常规表单提交为「保存」。合同台账高级筛选中「合同分组」位于「合同标签」之前（原「标签分组」更名）。

**多开页签导航**

- 位置：固定吸附在顶部栏（`.app-header`）正下方，独立一行，横向滚动，移动端自适应。
- 行为：只有侧边导航中的页面会打开页签；合同详情/编辑、流程设计、模板说明等子页面映射回所属导航页签，不单独占签。点击切换、点 × 关闭；仅通过右键菜单执行刷新 / 关闭当前 / 关闭左侧 / 关闭右侧 / 关闭其他 / 关闭全部（页签行右侧不再有三点下拉菜单）；工作台为固定页签不可关闭。页签仅保存在内存中，不做跨刷新持久化：刷新网页或退出登录都会清空所有页签与页面缓存（退出登录时同时移除遗留的本地页签存储），刷新后仅保留固定的工作台页签并重新打开当前地址对应的页签；点击退出登录或登录失效自动退出均会清空页签缓存。
- 页签导航以 RuoYi-Vue3 的 `TagsView` 为蓝本：`web/src/store/tagsView.js` 维护 `visitedViews`（已打开页签）与 `cachedViews`（KeepAlive 缓存名），提供 `addView` / `delView` / `delLeftViews` / `delRightViews` / `delOthersViews` / `delAllViews` / `refreshView` 等动作；页签标题固定为导航菜单名称（如「合同台账」「分组维护」），不随详情/编辑等内部页面内容改名；`web/src/layout/components/TagsView/index.vue` 负责页签栏渲染、路由同步与右键菜单（刷新 / 关闭当前 / 关闭左侧 / 关闭右侧 / 关闭其他 / 关闭全部，支持 Esc 与中键关闭；菜单通过 `Teleport` 挂载到 `body`，按鼠标视口坐标定位并自动限制在视口内），`ScrollPane.vue` 用 `el-scrollbar` 实现横向滚动：鼠标滚轮横向滚动页签、切换/新增页签时自动把当前页签滚入视野；`web/src/layout/AppMain.vue` 负责页面渲染；`pageCache.js` 按路由记录解析并缓存懒加载页面组件（兼容刷新/直达子页面时所属主层页面尚未被导航加载的情况，避免把未解析的 import Promise 当成组件渲染出 `[object Promise]`），并按 RouterView 规则透传路由 props（如外部合同登记的 `external: true`）。
- 页面分层：路由用 `meta.layer`（`main` / `sub`）和 `meta.owner` 显式声明层级，`AppMain.vue` 为主页面与子页面分别渲染独立层并各自保活。右键「刷新」只重建当前层：在子页面刷新仅重新加载子页面，所属主页面的筛选条件、滚动位置与局部状态保持不变；刷新非当前页签也只重建该页签当前显示的页面，不会整页跳转或重载应用。
- 页签状态保持：切换页签时各主页面的组件实例保持存活（`AppMain.vue` 以 `cachedViews` 作为 `<keep-alive :include>`，每个页签层的缓存名由页签上下文实例 id、页面路径与刷新版本号组成，并通过 `web/src/layout/pageCache.js` 的命名壳组件让 KeepAlive 按缓存名精确保留 / 裁剪实例；页签关闭或刷新时对应缓存名移出 `cachedViews` 即被自动回收），返回同一页签后筛选条件、搜索关键词、分页页码/每页条数、页内选择与滚动位置均保持不变；查询参数变化不会重建页面组件。子页面（如合同详情 / 编辑、流程设计、模板说明）同样按「页签上下文 + 子页面路径 + 子页面版本」独立缓存：在合同详情中切换到其他页签再点回「合同台账」页签，会恢复到之前查看的合同详情及其内部标签/滚动位置；点击当前已激活页签则回到该页签主页面（列表筛选等状态仍保留）；相邻子页面跳转（详情 → 编辑 → 详情）或从主页面再次进入会创建全新实例避免陈旧数据。关闭页签会清理并丢弃该页签缓存，重新打开时为全新初始状态；页签右键「刷新」会通过版本号强制重建该页签当前显示的页面。

新增页面或组件时请复用上述变量，避免写死主题色；只有语义色（成功绿、危险红、警告橙）可按 Element Plus 语义使用。

---

## 7. API 约定

- 基址 `/api`，认证头 `Authorization: Bearer <token>`
- 成功响应：`{ "data": ..., "message": "..." }`；失败：`{ "error": "...", "errors": [...] }`
- 接口按域划分：`auth`、`meta`、`dashboard`、`contracts`、`approvals`、`notifications`、`groups`、`counterparties`、`templates`、`files`、`payments`、`supplements`、`admin/*`
- 批量与扩展接口：`POST /api/contracts/batch-import`（xlsx/csv/粘贴 CSV）、`GET /api/contracts/import-template`、`POST /api/contracts/bulk`（台账多选批量操作：`archive` / `delete` / `set_group` / `add_tags` / `remove_tags`，逐份校验并返回成功/失败明细）、`GET /api/contracts/export?ids=…`（按勾选 id 导出所选）、`POST /api/approvals/batch-approve`、`POST /api/auth/logout`（吊销当前令牌）、`POST /api/contracts/signed`（已签合同录入，multipart）、`GET /api/contracts/signed/summary`（已签合同概览统计）、`GET /api/contracts/tag-summary`（标签视图汇总：按标签分组统计 + 续签状态（最近到期的未终止合同判定 `renewal_status`/`renewal_label`/`renewal_hint`、最新合同字段与 `renewal_*_count` 统计）+ 「未打标签」行 + 去重 `totals`；合同台账支持 `tag=__none__` 筛选未打标签合同）
- 权限与岗位接口：`GET/POST /api/positions`、`PUT/DELETE /api/positions/<id>`、`POST /api/positions/<id>/toggle`；岗位支持 `scope`（`shared` 部门通用 / `department` 部门独有（需 `department_id`，适用于该部门及其下级部门）/ `independent` 独立于部门）及 `permissions` 规则；初始化自动创建 `SYS_ADMIN`「系统管理员」独立职位并绑定未设岗位的 admin 账号；合同授权接口 `POST /api/contracts/<id>/managers` 支持 `username` / `department_id`（覆盖该部门及下级部门）/ `position_id`（覆盖全体任职者）与 `permissions`（`view`/`edit`/`files`/`delete`），`PUT/DELETE /api/contracts/<id>/managers/<row_id>` 可调整或移除授权；部门的 `permissions` 字段随 `POST/PUT /api/departments` 保存，部门规则沿部门树自上而下继承（`GET /api/departments` 按树序返回并带 `depth`）；`POST /api/admin/users` 按职位归属类型校验是否适用于所选部门；用户的 `position_id` 与个人规则 `permissions` 随 `POST/PUT /api/admin/users` 保存；`GET /api/admin/users/<id>/permissions` 返回最终权限、逐项来源与 `department_path`；`POST /api/admin/permissions/preview` 可对假设的角色/部门（含继承链）/岗位/规则进行权限预演；`GET /api/meta/bootstrap` 返回 `permission_catalog`、`user.position_name` 与按角色/部门树/岗位/个人计算后的 `permissions`；审批节点的 `department_manager` 解析沿部门树向上查找最近的有效负责人；`GET /api/settings/company` 的 `can_manage` 由 `company_manage` 权限键决定
- `GET /api/meta/bootstrap` 一次性返回当前用户、权限、字典、部门、分组、相对方、模板、公司信息，减少首屏请求
- `GET /api/templates/pdf-engine` 可查看当前转换引擎、平台与中文字体检测结果

完整路由可用以下命令提取：

```bash
grep -R "@api_bp\." app/api/*.py
```

---

## 8. 测试与运维

```bash
# 全流程冒烟（隔离临时库，不碰 data/app.db）
python tests/e2e/test_e2e_smoke.py

# 审批链路 / 安全令牌 / 审批流规则 / 批量操作 / 外部合同审批 / 已签合同录入 / 合同续期 / 精细权限
python tests/e2e/test_e2e_approval.py
python tests/e2e/test_e2e_security.py
python tests/e2e/test_e2e_flow_rules.py
python tests/e2e/test_e2e_batch.py
python tests/e2e/test_e2e_external.py
python tests/e2e/test_e2e_signed.py
python tests/e2e/test_e2e_renewal.py
python tests/e2e/test_e2e_permissions.py
python tests/e2e/test_e2e_permission_org.py
python tests/e2e/test_e2e_system_position.py
python tests/e2e/test_e2e_org_hierarchy.py
python tests/e2e/test_e2e_template_preview.py
python tests/e2e/test_e2e_archive_location.py
python tests/e2e/test_e2e_tags.py
python tests/e2e/test_e2e_tag_renewal.py
python tests/e2e/test_e2e_input_validation.py
python tests/e2e/test_validator_parity.py

# 安全越权回归 / 上线前全检修复回归
python tests/e2e/test_e2e_authz_regression.py
python tests/e2e/test_e2e_prelaunch_fixes.py

# 邮件提醒与备份恢复演练
python tests/e2e/test_email_reminder.py
python tests/e2e/test_backup_restore.py

# 单元测试（pytest，含覆盖率）
python -m pytest tests/ -q --cov=app --cov-report=term

# 前端构建
cd web && npm run build
```

当前基线：21 个可运行端到端套件共 **714 项**检查全绿，前后端校验规则一致性 **17 组**样例一致，pytest 单元测试 **57 项**通过（`test_e2e_approval.py` / `test_e2e_smoke.py` 需要 `pypdf`，缺该依赖的本地环境会停在 PDF 文本抽取步骤）。
`.github/workflows/tests.yml` 在 push / PR 时自动运行单元测试、全部 E2E 套件与前端构建。

备份与恢复：

```bash
./backup.sh                    # 默认打包 data/ 与 uploads/
./restore.sh backups/contract_20261215_020000.tar.gz   # 恢复到当前目录
```

`restore.sh` 在覆盖前会先校验 SQLite 完整性，并默认拒绝覆盖已有数据库（需 `FORCE=1`），
覆盖时会自动把旧库留为 `data/app.pre-restore.db`。如需一并恢复附件，加 `RESTORE_UPLOADS=1`；
恢复到异地目录用 `TARGET_DIR=/path/to/cm`。上线前请执行一次
`python tests/e2e/test_backup_restore.py` 演练，确认备份可回滚。

排查建议：

- 预览与 WPS 不一致：检查 `/api/templates/pdf-engine` 是否真正启用了 WPS/LibreOffice，Linux 容器需安装 `fonts-noto-cjk`
- 打印空白或打错页面：确认使用页面内「打印合同」按钮，而不是浏览器 PDF viewer 自带的打印
- 模板字段识别不到：确认占位符未被 Word 拆成多个 run；PDF 是否为文字版；DOCX 表格标记是否完整
- 动态表格没展开：确认模板为 DOCX，且表格名与创建合同时填写的表格字段一致
- 自动填充值不能改：刷新前端构建产物，确认使用包含 `autoOverrides` 修复的版本

---

## 9. 文档与注解约定

- 模块级 docstring 说明「为什么存在」和「边界」；复杂函数注释记录非显然的约束（例如 Vue 响应式陷阱、WPS 误判、PDF 字体子集）
- API 路由函数注释说明数据来源与副作用；新增接口必须同步补一段端到端校验
- 用户可见文案统一在 Vue 页面内维护；后端错误消息使用中文，不直接暴露异常堆栈
- 功能变更时同步更新本 README 与「模板制作说明」页面，保证文档与代码一致
