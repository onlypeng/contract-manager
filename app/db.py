"""SQLite connection management and schema initialization.

The application uses the stdlib sqlite3 driver directly (no ORM). WAL mode is
enabled once at initialization so a single gunicorn worker can serve reads
while a write transaction is in progress.
"""
import json
import os
import sqlite3
from datetime import datetime
from flask import current_app, g

SCHEMA = """
-- 用户
CREATE TABLE IF NOT EXISTS user (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  username TEXT NOT NULL UNIQUE,
  password_hash TEXT NOT NULL,
  display_name TEXT NOT NULL,
  role TEXT NOT NULL,                -- primary role code (legacy single-role field)
  roles TEXT NOT NULL DEFAULT '[]',  -- all role codes (JSON array, multi-role)
  department TEXT,                   -- legacy free text, kept for compatibility
  department_id INTEGER,             -- FK to department.id (logical, no constraint)
  position_id INTEGER,               -- FK to position.id (岗位, optional)
  permissions TEXT NOT NULL DEFAULT '[]',  -- 个人权限特例（最高优先级）
  gender TEXT,                       -- code from dict_entry (category 'gender')
  original_location TEXT,            -- default paper-original storage location
  email TEXT,                        -- contact address for approval notifications
  is_active INTEGER NOT NULL DEFAULT 1,
  token_version INTEGER NOT NULL DEFAULT 0,  -- bumped to revoke outstanding tokens
  created_at TEXT NOT NULL
);

-- 角色权限包（数据驱动；用户可挂多个角色，正向授权并集；仅 admin 代码兜底全量）
CREATE TABLE IF NOT EXISTS role_permission (
  role TEXT PRIMARY KEY,                       -- 角色标识（小写字母/数字/下划线）
  name TEXT NOT NULL DEFAULT '',               -- 角色名称（界面显示）
  description TEXT,                            -- 用途说明
  permissions TEXT NOT NULL DEFAULT '[]',      -- 角色权限包（仅正向 key，JSON 数组）
  is_builtin INTEGER NOT NULL DEFAULT 0,       -- 内置角色不可删除、不可改标识
  is_active INTEGER NOT NULL DEFAULT 1,        -- 停用后该角色包不再生效
  sort_order INTEGER NOT NULL DEFAULT 0,
  created_at TEXT,
  updated_at TEXT
);

-- 部门主数据（支持上级部门与部门负责人）
CREATE TABLE IF NOT EXISTS department (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL UNIQUE,
  code TEXT UNIQUE,
  parent_id INTEGER,
  manager_id INTEGER,
  description TEXT,
  permissions TEXT NOT NULL DEFAULT '[]',  -- 部门级权限规则（JSON：允许 key / 禁止 !key）
  is_active INTEGER NOT NULL DEFAULT 1,
  sort_order INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_department_parent ON department(parent_id);

-- 岗位/职位主数据（菜单与按钮权限可按岗位授予或禁止）
CREATE TABLE IF NOT EXISTS position (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL UNIQUE,
  code TEXT UNIQUE,
  department_id INTEGER,             -- 部门独有职位所属部门；部门通用/独立职位为空
  scope TEXT NOT NULL DEFAULT 'shared',  -- shared 部门通用 / department 部门独有 / independent 独立于部门
  description TEXT,
  permissions TEXT NOT NULL DEFAULT '[]',  -- 岗位级权限规则（JSON：允许 key / 禁止 !key）
  is_active INTEGER NOT NULL DEFAULT 1,
  sort_order INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

-- 合同模板
CREATE TABLE IF NOT EXISTS contract_template (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  contract_type TEXT NOT NULL,
  stored_path TEXT NOT NULL,
  original_name TEXT NOT NULL,
  is_active INTEGER NOT NULL DEFAULT 1,
  required_fields TEXT,                      -- JSON array of mandatory field names
  group_name TEXT,                           -- 分组（来自 contract_group.name）
  created_by INTEGER,
  created_at TEXT NOT NULL
);

-- 合同分组主数据（合同通过 group_name 文本关联，兼容历史数据）
CREATE TABLE IF NOT EXISTS contract_group (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL UNIQUE,
  description TEXT,
  is_active INTEGER NOT NULL DEFAULT 1,
  sort_order INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

-- 相对方（客商）主数据（合同通过 counterparty 文本关联，兼容历史数据）
CREATE TABLE IF NOT EXISTS counterparty (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL UNIQUE,
  category TEXT,                     -- 客户 / 供应商 / 合作方 等（字典或自由文本）
  contact_person TEXT,
  contact_phone TEXT,
  email TEXT,
  address TEXT,
  tax_no TEXT,                       -- 统一社会信用代码 / 税号
  bank_name TEXT,                    -- 开户行
  bank_account TEXT,
  group_name TEXT,                   -- 分组（来自 contract_group.name）
  remark TEXT,
  is_active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_counterparty_name ON counterparty(name);

-- 相对方资质附件（营业执照、资质证书等；original_name 可改名，物理文件不变）
CREATE TABLE IF NOT EXISTS counterparty_file (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  counterparty_id INTEGER NOT NULL,
  original_name TEXT NOT NULL,
  stored_path TEXT NOT NULL,
  file_size INTEGER NOT NULL DEFAULT 0,
  mime_type TEXT,
  file_hash TEXT,
  remark TEXT,
  uploaded_by INTEGER,
  uploaded_at TEXT NOT NULL,
  updated_at TEXT,
  deleted_at TEXT,
  FOREIGN KEY (counterparty_id) REFERENCES counterparty(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_cp_file_party ON counterparty_file(counterparty_id, deleted_at);

-- 相对方与模板的标签关联（标签名与 contract_tag_master.name 保持同步）
CREATE TABLE IF NOT EXISTS counterparty_tag (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  counterparty_id INTEGER NOT NULL,
  tag TEXT NOT NULL,
  created_at TEXT NOT NULL,
  UNIQUE (counterparty_id, tag),
  FOREIGN KEY (counterparty_id) REFERENCES counterparty(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_counterparty_tag ON counterparty_tag(tag, counterparty_id);

CREATE TABLE IF NOT EXISTS template_tag (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  template_id INTEGER NOT NULL,
  tag TEXT NOT NULL,
  created_at TEXT NOT NULL,
  UNIQUE (template_id, tag),
  FOREIGN KEY (template_id) REFERENCES contract_template(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_template_tag ON template_tag(tag, template_id);

-- 合同主表
CREATE TABLE IF NOT EXISTS contract (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  contract_no TEXT NOT NULL UNIQUE,
  title TEXT NOT NULL,
  contract_type TEXT NOT NULL,
  counterparty TEXT NOT NULL,
  amount REAL,
  pricing_type TEXT NOT NULL DEFAULT 'fixed_total',  -- 计价方式：fixed_total 付款 / unit_price 按量计费 / mixed 付款+按量（字典）
  currency TEXT DEFAULT 'CNY',
  start_date TEXT,
  end_date TEXT,
  owner_id INTEGER NOT NULL,
  department TEXT,                   -- legacy free text, kept for compatibility
  department_id INTEGER,
  template_id INTEGER,
  template_values TEXT,                      -- JSON of {{field}} -> filled value
  seal_enabled INTEGER NOT NULL DEFAULT 1,   -- stamp our company e-seal on the PDF
  source TEXT NOT NULL DEFAULT 'internal',   -- internal / external
  group_name TEXT,                           -- 分组（项目 / 业务线 / 客户群）
  status TEXT NOT NULL DEFAULT 'draft',
  -- draft / approving / approved / signed / archived / terminated
  signed_date TEXT,
  signer TEXT,
  original_location TEXT,
  remark TEXT,
  renewed_from_id INTEGER,           -- 续期合同来源（原合同 id）
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  FOREIGN KEY (owner_id) REFERENCES user(id),
  FOREIGN KEY (template_id) REFERENCES contract_template(id)
);
CREATE INDEX IF NOT EXISTS idx_contract_status ON contract(status);
CREATE INDEX IF NOT EXISTS idx_contract_end_date ON contract(end_date);

-- 合同处理费明细（按量计费/付款+按量：每项一行，项目取自标签，单价不进金额统计）
CREATE TABLE IF NOT EXISTS contract_fee_item (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  contract_id INTEGER NOT NULL,
  item_name TEXT NOT NULL,        -- 处理项目（标签名）
  unit_price REAL NOT NULL DEFAULT 0,  -- 固定单价（按量计费依据=market 时存 0，不参与价格统计）
  price_unit TEXT,                -- 计价单位，如 吨 / 立方米
  pricing_basis TEXT NOT NULL DEFAULT 'fixed', -- 计价依据：fixed 固定单价 / market 交易时市场行情价（字典）
  price_note TEXT,                -- 市场行情价参考说明，如「按交易当日市场行情价」
  sort_order INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  FOREIGN KEY (contract_id) REFERENCES contract(id)
);
CREATE INDEX IF NOT EXISTS idx_fee_item_contract ON contract_fee_item(contract_id);

-- 合同编号按日原子自增，避免并发下 COUNT(*) 产生重号
CREATE TABLE IF NOT EXISTS contract_sequence (
  day TEXT PRIMARY KEY,
  seq INTEGER NOT NULL
);

-- 合同文件（正文、附件、已盖章扫描件统一存此表）
CREATE TABLE IF NOT EXISTS contract_file (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  contract_id INTEGER NOT NULL,
  file_category TEXT NOT NULL DEFAULT 'attachment',  -- draft / attachment / sealed_scan
  file_type TEXT,                                    -- main / annex / supplement
  original_name TEXT NOT NULL,
  stored_path TEXT NOT NULL,
  file_size INTEGER,
  mime_type TEXT,
  file_hash TEXT,
  version_no INTEGER NOT NULL DEFAULT 1,
  is_current INTEGER NOT NULL DEFAULT 1,
  remark TEXT,
  frozen_at TEXT,                            -- set when the body was approved
  frozen_by INTEGER,
  uploaded_by INTEGER,
  uploaded_at TEXT NOT NULL,
  deleted_at TEXT,
  FOREIGN KEY (contract_id) REFERENCES contract(id),
  FOREIGN KEY (uploaded_by) REFERENCES user(id)
);
CREATE INDEX IF NOT EXISTS idx_file_contract_category
  ON contract_file(contract_id, file_category, is_current);

-- 独立上传暂存区：文件选择后即可上传并展示进度，表单保存时再按 token 绑定到合同。
-- 仅保存于 UPLOAD_FOLDER/_staging 下，绑定后或过期即清理，不进入合同文件列表。
CREATE TABLE IF NOT EXISTS staged_upload (
  token TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL,
  token_version INTEGER NOT NULL DEFAULT 0,
  file_category TEXT NOT NULL,    -- sealed_scan / attachment
  original_name TEXT NOT NULL,
  stored_path TEXT NOT NULL,
  file_size INTEGER,
  mime_type TEXT,
  file_hash TEXT,
  remark TEXT,
  sort_order INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL,
  consumed_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_staged_upload_owner
  ON staged_upload(user_id, consumed_at, expires_at);

-- 标签主数据（独立管理：名称、描述、排序、启停、引用统计）
CREATE TABLE IF NOT EXISTS contract_tag_master (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL UNIQUE,
  group_name TEXT,
  description TEXT,
  sort_order INTEGER NOT NULL DEFAULT 0,
  is_active INTEGER NOT NULL DEFAULT 1,
  renewal_enabled INTEGER NOT NULL DEFAULT 1,  -- 1=长期/年度合同需续签提醒；0=单次/一次性合同无需提醒
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

-- 合同标签关联（一个合同可多选；标签名称与 contract_tag_master.name 保持同步）
CREATE TABLE IF NOT EXISTS contract_tag (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  contract_id INTEGER NOT NULL,
  tag TEXT NOT NULL,
  created_at TEXT NOT NULL,
  UNIQUE (contract_id, tag),
  FOREIGN KEY (contract_id) REFERENCES contract(id)
);
CREATE INDEX IF NOT EXISTS idx_contract_tag
  ON contract_tag(tag, contract_id);

-- 合同管理人（授权用户 / 部门 / 职位管理非本人创建的合同；支持查看/修改/文件/删除细粒度权限）
CREATE TABLE IF NOT EXISTS contract_manager (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  contract_id INTEGER NOT NULL,
  subject_type TEXT NOT NULL DEFAULT '', -- department / position / user（兼容旧数据空值）
  user_id INTEGER,                     -- 指定用户授权
  department_id INTEGER,               -- 部门授权或部门锚点（职位授权可空）
  position_id INTEGER,                 -- 职位授权（按锚点部门限定任职者）
  can_view INTEGER NOT NULL DEFAULT 1,
  can_edit INTEGER NOT NULL DEFAULT 1,
  can_manage_files INTEGER NOT NULL DEFAULT 1,
  can_delete INTEGER NOT NULL DEFAULT 0,
  granted_by INTEGER,
  granted_at TEXT NOT NULL,
  UNIQUE (contract_id, user_id),
  FOREIGN KEY (contract_id) REFERENCES contract(id),
  FOREIGN KEY (user_id) REFERENCES user(id)
);
CREATE INDEX IF NOT EXISTS idx_manager_user ON contract_manager(user_id, contract_id);

-- 合同收付款计划：每期一行，实际收付按已收/已付累计记录。
-- 状态（待收付/部分/逾期/已结清）由金额和计划日期实时计算，不落库。
CREATE TABLE IF NOT EXISTS contract_payment (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  contract_id INTEGER NOT NULL,
  direction TEXT NOT NULL DEFAULT 'receivable',  -- receivable 应收 / payable 应付
  stage TEXT,                                    -- 期次名称，如 首付款 / 尾款
  due_date TEXT,                                 -- 计划收付日期 YYYY-MM-DD
  amount REAL NOT NULL DEFAULT 0,                -- 计划金额
  paid_amount REAL NOT NULL DEFAULT 0,           -- 已收/已付累计
  paid_date TEXT,                                -- 最近一次收付日期
  method TEXT,                                   -- 收付方式，如 银行转账
  note TEXT,
  created_by INTEGER,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  FOREIGN KEY (contract_id) REFERENCES contract(id)
);
CREATE INDEX IF NOT EXISTS idx_payment_contract
  ON contract_payment(contract_id, direction, due_date);
CREATE INDEX IF NOT EXISTS idx_payment_due ON contract_payment(due_date);

-- 合同补充协议：对已签合同的变更/续签记录。金额变动与变更后到期日可"应用"
-- 回主合同（applied_at 记录，保证幂等）；盖章件存于 contract_file 的 supplement 类别。
CREATE TABLE IF NOT EXISTS contract_supplement (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  contract_id INTEGER NOT NULL,
  supplement_no TEXT NOT NULL,                  -- 补充协议编号
  title TEXT NOT NULL,                          -- 名称/标题
  supp_type TEXT NOT NULL DEFAULT 'other',      -- amount/term/scope/other
  signed_date TEXT,                             -- 签署日期
  effective_date TEXT,                          -- 生效日期
  amount_delta REAL NOT NULL DEFAULT 0,         -- 金额变动（可正可负）
  new_end_date TEXT,                            -- 变更后的到期日
  reason TEXT,                                  -- 变更事由/主要内容
  note TEXT,                                    -- 备注
  status TEXT NOT NULL DEFAULT 'effective',     -- effective 已生效 / draft 草拟
  applied_at TEXT,                              -- 应用回主合同的时间（幂等标记）
  applied_by INTEGER,
  created_by INTEGER,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  FOREIGN KEY (contract_id) REFERENCES contract(id)
);
CREATE INDEX IF NOT EXISTS idx_supplement_contract
  ON contract_supplement(contract_id, signed_date);

-- 审批实例
CREATE TABLE IF NOT EXISTS approval_instance (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  contract_id INTEGER NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending',  -- pending / approved / rejected / cancelled
  current_node_order INTEGER,
  created_at TEXT NOT NULL,
  finished_at TEXT,
  notify_user_ids TEXT,              -- JSON list of internally notified user ids
  notify_emails TEXT,                -- JSON list of external e-mail addresses
  notify_message TEXT,               -- optional message included in the notice
  FOREIGN KEY (contract_id) REFERENCES contract(id)
);
CREATE INDEX IF NOT EXISTS idx_instance_contract ON approval_instance(contract_id);

-- 审批节点
CREATE TABLE IF NOT EXISTS approval_node (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  instance_id INTEGER NOT NULL,
  node_order INTEGER NOT NULL,
  node_name TEXT NOT NULL,
  approver_id INTEGER NOT NULL,
  result TEXT NOT NULL DEFAULT 'pending',  -- pending / approved / rejected / transferred / skipped
  comment TEXT,
  acted_at TEXT,
  sign_mode TEXT NOT NULL DEFAULT 'single', -- single / or / and
  group_id INTEGER,                  -- peers in one countersign/or-sign node
  created_at TEXT NOT NULL,
  FOREIGN KEY (instance_id) REFERENCES approval_instance(id),
  FOREIGN KEY (approver_id) REFERENCES user(id)
);
CREATE INDEX IF NOT EXISTS idx_node_approver_result ON approval_node(approver_id, result);
CREATE INDEX IF NOT EXISTS idx_node_instance ON approval_node(instance_id, node_order);

-- One row per or-sign / and-sign node; approval_node.group_id points here.
CREATE TABLE IF NOT EXISTS approval_node_sign_group (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  instance_id INTEGER NOT NULL,
  node_order INTEGER NOT NULL,
  mode TEXT NOT NULL,                  -- or / and
  created_at TEXT NOT NULL,
  FOREIGN KEY (instance_id) REFERENCES approval_instance(id)
);

-- 站内通知：审批完成等事件产生的个人消息
CREATE TABLE IF NOT EXISTS notification (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL,
  contract_id INTEGER,
  instance_id INTEGER,
  node_id INTEGER,                   -- approval_node.id when this is a todo reminder
  notify_type TEXT NOT NULL DEFAULT 'approval_completed',
  title TEXT NOT NULL,
  body TEXT,
  link TEXT,
  is_read INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  read_at TEXT,
  FOREIGN KEY (user_id) REFERENCES user(id),
  FOREIGN KEY (contract_id) REFERENCES contract(id)
);
CREATE INDEX IF NOT EXISTS idx_notification_user_read
  ON notification(user_id, is_read, created_at DESC);

-- 审批流程模板（按合同类型配置，节点存于 approval_flow_node）
-- approver_type: role（按角色）/ department_manager（按部门负责人）
CREATE TABLE IF NOT EXISTS approval_flow (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  contract_type TEXT NOT NULL UNIQUE,
  source TEXT NOT NULL DEFAULT 'internal',  -- internal: 按合同类型匹配；external: 外部登记合同专用
  description TEXT,
  is_active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS approval_flow_node (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  flow_id INTEGER NOT NULL,
  node_order INTEGER NOT NULL,
  node_name TEXT NOT NULL,
  approver_type TEXT NOT NULL DEFAULT 'role',
  approver_role TEXT,
  department_id INTEGER,            -- NULL = contract's own department
  sign_mode TEXT NOT NULL DEFAULT 'single',  -- single / or / and
  condition_field TEXT,             -- optional gate: amount / contract_type / ...
  condition_op TEXT,                -- eq / ne / gt / gte / lt / lte / contains
  condition_value TEXT,
  created_at TEXT NOT NULL,
  FOREIGN KEY (flow_id) REFERENCES approval_flow(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_flow_node_order ON approval_flow_node(flow_id, node_order);

-- 操作日志
CREATE TABLE IF NOT EXISTS operation_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  object_type TEXT NOT NULL,           -- contract / file / user / template
  object_id INTEGER,
  contract_id INTEGER,
  action TEXT NOT NULL,                -- create / update / submit / approve / reject /
                                       -- transfer / upload / download / delete / export /
                                       -- archive / terminate / sign / login / set_current
  operator_id INTEGER,
  detail TEXT,
  ip TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_log_created ON operation_log(created_at DESC);

-- 提醒记录
CREATE TABLE IF NOT EXISTS reminder (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  contract_id INTEGER NOT NULL,
  reminder_type TEXT NOT NULL,         -- due_30 / due_7 / due_1 / pending_sealed_scan
  remind_at TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending',  -- pending / sent
  created_at TEXT NOT NULL,
  FOREIGN KEY (contract_id) REFERENCES contract(id)
);
CREATE INDEX IF NOT EXISTS idx_reminder_contract_type ON reminder(contract_id, reminder_type);

-- 数据字典：合同类型 / 币种 / 性别等枚举值统一在此维护。
-- 外键用 code 文本关联，兼容历史自由文本数据。
CREATE TABLE IF NOT EXISTS dict_type (
  code TEXT PRIMARY KEY,             -- 如 contract_type / currency / gender
  name TEXT NOT NULL,                -- 中文名称，如 合同类型
  description TEXT,
  is_system INTEGER NOT NULL DEFAULT 0,  -- 系统内置类型不可删除
  sort_order INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS dict_entry (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  type_code TEXT NOT NULL,           -- -> dict_type.code
  value TEXT NOT NULL,               -- 存储值（合同表里保存的就是它）
  label TEXT NOT NULL,               -- 展示文案
  sort_order INTEGER NOT NULL DEFAULT 0,
  is_active INTEGER NOT NULL DEFAULT 1,
  is_default INTEGER NOT NULL DEFAULT 0,
  remark TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE (type_code, value),
  FOREIGN KEY (type_code) REFERENCES dict_type(code)
);
CREATE INDEX IF NOT EXISTS idx_dict_entry_type ON dict_entry(type_code, is_active, sort_order);

-- 应用设置（单行键值表）。邮件/SMTP 配置在后台维护，不依赖环境变量。
CREATE TABLE IF NOT EXISTS app_settings (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  smtp_enabled INTEGER NOT NULL DEFAULT 0,
  smtp_host TEXT NOT NULL DEFAULT '',
  smtp_port INTEGER NOT NULL DEFAULT 25,
  smtp_user TEXT NOT NULL DEFAULT '',
  smtp_password TEXT NOT NULL DEFAULT '',
  smtp_from TEXT NOT NULL DEFAULT '',
  reminder_recipients TEXT NOT NULL DEFAULT '',
  use_tls INTEGER NOT NULL DEFAULT 0,
  -- Our own company profile, injected into templates as fixed variables.
  company_name TEXT NOT NULL DEFAULT '',
  company_credit_code TEXT NOT NULL DEFAULT '',
  company_address TEXT NOT NULL DEFAULT '',
  company_legal_person TEXT NOT NULL DEFAULT '',
  company_phone TEXT NOT NULL DEFAULT '',
  company_email TEXT NOT NULL DEFAULT '',
  company_bank_name TEXT NOT NULL DEFAULT '',
  company_bank_account TEXT NOT NULL DEFAULT '',
  company_seal_path TEXT NOT NULL DEFAULT '',   -- uploaded company e-seal image
  updated_at TEXT,
  updated_by INTEGER,
  FOREIGN KEY (updated_by) REFERENCES user(id)
);
"""


# Demo accounts used only by the optional `python seed.py` CLI. Automatic
# first-run seeding deliberately creates ONLY the admin account.
DEFAULT_USERS = (
    ("admin", "Admin@123", "系统管理员", "admin", "管理层"),
    ("legal", "Legal@123", "李法务", "legal", "法务部"),
    ("zhangsan", "Biz@123", "张三", "business", "销售部"),
    ("finance", "Fin@123", "王财务", "approver", "财务部"),
    ("viewer", "View@123", "观察员", "viewer", "销售部"),
)


# Contract tags are entirely user-managed: no built-in/seeded tags ship with
# the system. Users create every tag (and its optional group) in 标签管理.

# Built-in dictionary types. ``entries`` are (value, label, is_default).
# contract_type values intentionally equal their labels so legacy free-text
# contract rows (e.g. "服务协议") keep rendering without a data migration.
DEFAULT_DICTIONARIES = (
    ("contract_type", "合同类型", "合同台账、模板、审批流程共用的合同类型", 10, (
        ("服务协议", "服务协议", 1),
        ("服务合同", "服务合同", 0),
        ("危废处置合同", "危废处置合同", 0),
        ("一次性服务合同", "一次性服务合同", 0),
        ("年度服务合同", "年度服务合同", 0),
        ("采购合同", "采购合同", 0),
        ("销售合同", "销售合同", 0),
        ("NDA", "NDA（保密协议）", 0),
        ("劳动合同", "劳动合同", 0),
        ("租赁合同", "租赁合同", 0),
    )),
    ("currency", "币种", "合同金额使用的货币币种", 20, (
        ("CNY", "人民币 (CNY)", 1),
        ("USD", "美元 (USD)", 0),
        ("EUR", "欧元 (EUR)", 0),
        ("HKD", "港币 (HKD)", 0),
        ("JPY", "日元 (JPY)", 0),
        ("GBP", "英镑 (GBP)", 0),
    )),
    ("pricing_type", "计价方式", "合同金额的计价方式：付款/收款两类，各含固定金额、按量计费（单价×实际量）、固定+按量；仅固定金额计入金额统计", 25, (
        ("fixed_total", "付款", 1),
        ("unit_price", "付款按量", 0),
        ("mixed", "付款+付款按量", 0),
        ("receivable_fixed", "收款", 0),
        ("receivable_unit", "收款按量", 0),
        ("receivable_mixed", "收款+收款按量", 0),
    )),
    ("fee_pricing_basis", "处理费计价依据", "按量计费处理费的定价方式：固定单价 / 交易时市场行情价", 26, (
        ("fixed", "固定单价", 1),
        ("market", "交易时市场行情价", 0),
    )),
    ("gender", "性别", "用户档案中的性别选项", 30, (
        ("male", "男", 1),
        ("female", "女", 0),
        ("unknown", "未知", 0),
    )),
    ("attachment_ext", "附件允许类型", "普通附件允许上传的扩展名（值为扩展名；启用/停用控制是否允许）", 40, (
        ("pdf", "PDF 文档", 1),
        ("doc", "Word 文档 (.doc)", 0),
        ("docx", "Word 文档 (.docx)", 0),
        ("xls", "Excel 表格 (.xls)", 0),
        ("xlsx", "Excel 表格 (.xlsx)", 0),
        ("ppt", "PPT 演示文稿 (.ppt)", 0),
        ("pptx", "PPT 演示文稿 (.pptx)", 0),
        ("csv", "CSV 表格", 0),
        ("txt", "纯文本", 0),
        ("zip", "ZIP 压缩包", 0),
        ("rar", "RAR 压缩包", 0),
        ("7z", "7Z 压缩包", 0),
        ("png", "PNG 图片", 0),
        ("jpg", "JPG 图片", 0),
        ("jpeg", "JPEG 图片", 0),
        ("gif", "GIF 图片", 0),
        ("webp", "WebP 图片", 0),
        ("bmp", "BMP 图片", 0),
    )),
    ("counterparty_category", "相对方类别", "相对方管理中的类别选项（客户 / 供应商 / 合作方等）", 55, (
        ("客户", "客户", 1),
        ("供应商", "供应商", 0),
        ("合作方", "合作方", 0),
        ("个人", "个人", 0),
    )),
    ("sealed_scan_ext", "合同文件上传类型", "上传已盖章合同文件（选择扫描件或照片）允许的文件格式扩展名，启用/停用控制是否允许", 58, (
        ("pdf", "PDF 文档", 1),
        ("jpg", "JPG 图片", 0),
        ("jpeg", "JPEG 图片", 0),
        ("png", "PNG 图片", 0),
    )),
    ("table_page_size", "表格每页条数", "各列表表格分页可选的每页显示条数；设为默认的选项作为表格初始每页条数", 60, (
        ("10", "10 条/页", 0),
        ("20", "20 条/页", 1),
        ("50", "50 条/页", 0),
        ("100", "100 条/页", 0),
    )),
)


def _migrate_contract_tags(conn, now):
    """Migrate legacy waste links + dictionary tags into the tag master table."""
    has_old_table = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='contract_waste'"
    ).fetchone()
    if has_old_table:
        cols = {row[1] for row in conn.execute("PRAGMA table_info(contract_waste)")}
        if "waste_type" in cols:
            conn.execute(
                """INSERT OR IGNORE INTO contract_tag (contract_id, tag, created_at)
                   SELECT contract_id, waste_type, created_at FROM contract_waste"""
            )
        conn.execute("DROP TABLE contract_waste")

    # Tags were briefly stored as dictionary entries; move them to the
    # dedicated master table and remove them from 数据字典.
    for code in ("contract_tag", "waste_type"):
        rows = conn.execute(
            """SELECT value, label, remark, sort_order, is_active
                 FROM dict_entry WHERE type_code = ? ORDER BY sort_order, id""",
            (code,),
        ).fetchall()
        for row in rows:
            name = (row["value"] or row["label"] or "").strip()
            if not name:
                continue
            description = row["remark"] or (
                row["label"] if row["label"] and row["label"] != name else None
            )
            conn.execute(
                """INSERT OR IGNORE INTO contract_tag_master
                     (name, description, sort_order, is_active, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (name, description, row["sort_order"] or 0,
                 1 if row["is_active"] else 0, now, now),
            )
        conn.execute("DELETE FROM dict_entry WHERE type_code = ?", (code,))
        conn.execute("DELETE FROM dict_type WHERE code = ?", (code,))

    # Safety net: any tag already attached to a contract must exist in master.
    for row in conn.execute(
        "SELECT DISTINCT TRIM(tag) AS name FROM contract_tag "
        "WHERE tag IS NOT NULL AND TRIM(tag) != ''"
    ).fetchall():
        conn.execute(
            """INSERT OR IGNORE INTO contract_tag_master
                 (name, description, sort_order, is_active, created_at, updated_at)
               VALUES (?, NULL, 100, 1, ?, ?)""",
            (row["name"], now, now),
        )


def _migrate_system_config(conn, now):
    """Create the unified 系统配置 dictionary type and fold old entries in."""
    from .system_config import DEFAULT_SYSTEM_CONFIG, SYSTEM_CONFIG_TYPE

    conn.execute(
        """INSERT OR IGNORE INTO dict_type
             (code, name, description, is_system, sort_order, created_at, updated_at)
           VALUES (?, '系统配置', ?, 1, 5, ?, ?)""",
        (
            SYSTEM_CONFIG_TYPE,
            "系统级单项参数配置：附件数量、附件大小、合同大小、合同数量等（备注即配置值）",
            now, now,
        ),
    )
    # Migrate legacy standalone dictionary types before removing them.
    legacy = ("attachment_max_count", "attachment_max_size_mb")
    migrated = {}
    for code in legacy:
        row = conn.execute(
            "SELECT value FROM dict_entry WHERE type_code = ? AND is_active = 1 "
            "ORDER BY is_default DESC, sort_order, id LIMIT 1",
            (code,),
        ).fetchone()
        if row and str(row["value"]).strip():
            migrated[code] = str(row["value"]).strip()

    for index, (key, label, default_value, _description) in enumerate(
        DEFAULT_SYSTEM_CONFIG
    ):
        existing = conn.execute(
            "SELECT id, remark FROM dict_entry WHERE type_code = ? AND value = ?",
            (SYSTEM_CONFIG_TYPE, key),
        ).fetchone()
        if existing is None:
            conn.execute(
                """INSERT INTO dict_entry
                     (type_code, value, label, sort_order, is_active, is_default,
                      remark, created_at, updated_at)
                   VALUES (?, ?, ?, ?, 1, 0, ?, ?, ?)""",
                (
                    SYSTEM_CONFIG_TYPE, key, label, index + 1,
                    migrated.get(key, default_value), now, now,
                ),
            )
        elif key in migrated and not (existing["remark"] or "").strip():
            conn.execute(
                "UPDATE dict_entry SET remark = ?, updated_at = ? WHERE id = ?",
                (migrated[key], now, existing["id"]),
            )
    for code in legacy:
        conn.execute("DELETE FROM dict_entry WHERE type_code = ?", (code,))
        conn.execute("DELETE FROM dict_type WHERE code = ?", (code,))
    # The brief page-subtype dictionary was replaced by the upload-format
    # dictionary (sealed_scan_ext); remove any leftover rows.
    conn.execute("DELETE FROM dict_entry WHERE type_code = 'sealed_scan_type'")
    conn.execute("DELETE FROM dict_type WHERE code = 'sealed_scan_type'")
    # 表格每页条数 briefly lived here as single-value settings; it is now
    # its own list dictionary (table_page_size) like 性别/币种.
    conn.execute(
        "DELETE FROM dict_entry WHERE type_code = ? AND value IN (?, ?)",
        (SYSTEM_CONFIG_TYPE, "table_page_size_options", "table_default_page_size"),
    )


def _seed_dictionaries(conn, now):
    """Insert built-in dictionary types/entries idempotently.

    Existing rows are never overwritten so admin customisations (renamed
    labels, newly added entries) survive restarts. Historical values found in
    the contract table are imported as extra entries so old contracts can
    still be edited through a dictionary-backed select.
    """
    for code, name, description, order, entries in DEFAULT_DICTIONARIES:
        conn.execute(
            """INSERT OR IGNORE INTO dict_type
                 (code, name, description, is_system, sort_order, created_at, updated_at)
               VALUES (?, ?, ?, 1, ?, ?, ?)""",
            (code, name, description, order, now, now),
        )
        for index, (value, label, is_default) in enumerate(entries):
            conn.execute(
                """INSERT OR IGNORE INTO dict_entry
                     (type_code, value, label, sort_order, is_active, is_default,
                      remark, created_at, updated_at)
                   VALUES (?, ?, ?, ?, 1, ?, NULL, ?, ?)""",
                (code, value, label, order + index, is_default, now, now),
            )

    # v2.27.0 pricing_type 六模式：付款类三种 + 收款类三种。
    # 不删除任何行以保留管理员自定义；只按已知 value 更新 label/sort/default/is_active。
    pricing_entries = (
        ("fixed_total", "付款", 25, 1),
        ("unit_price", "付款按量", 26, 0),
        ("mixed", "付款+付款按量", 27, 0),
        ("receivable_fixed", "收款", 28, 0),
        ("receivable_unit", "收款按量", 29, 0),
        ("receivable_mixed", "收款+收款按量", 30, 0),
    )
    for value, label, sort_order, is_default in pricing_entries:
        conn.execute(
            """INSERT OR IGNORE INTO dict_entry
                 (type_code, value, label, sort_order, is_active, is_default,
                  remark, created_at, updated_at)
               VALUES ('pricing_type', ?, ?, ?, 1, ?, NULL, ?, ?)""",
            (value, label, sort_order, is_default, now, now),
        )
        conn.execute(
            """UPDATE dict_entry
                 SET label = ?, sort_order = ?, is_default = ?, is_active = 1,
                     updated_at = ?
               WHERE type_code = 'pricing_type' AND value = ?""",
            (label, sort_order, is_default, now, value),
        )
    conn.execute(
        """UPDATE dict_type SET description = ?, updated_at = ?
           WHERE code = 'pricing_type'""",
        (
            "合同金额的计价方式：付款/收款两类，各含固定金额、按量计费（单价×实际量）、固定+按量；仅固定金额计入金额统计",
            now,
        ),
    )

    # Pull distinct legacy values used by real data into the dictionary.
    # ``default`` is an approval-flow fallback key, not a real contract type.
    for table, column, type_code in (
        ("contract", "contract_type", "contract_type"),
        ("contract_template", "contract_type", "contract_type"),
        ("approval_flow", "contract_type", "contract_type"),
        ("contract", "currency", "currency"),
    ):
        cols = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
        if column not in cols:
            continue
        for row in conn.execute(
            f"SELECT DISTINCT TRIM({column}) AS v FROM {table} "
            f"WHERE {column} IS NOT NULL AND TRIM({column}) != ''"
        ).fetchall():
            value = row["v"]
            if type_code == "contract_type" and value == "default":
                continue
            conn.execute(
                """INSERT OR IGNORE INTO dict_entry
                     (type_code, value, label, sort_order, is_active, is_default,
                      remark, created_at, updated_at)
                   VALUES (?, ?, ?, 100, 1, 0, '历史数据导入', ?, ?)""",
                (type_code, value, value, now, now),
            )


def ensure_default_users(conn):
    """Create login accounts on a brand-new database; never touch existing ones.

    Docker deployments mount empty ``data/`` volumes, so without this the app
    starts with an empty ``user`` table and every default credential fails.

    Only the ``admin`` account is created automatically — never the weak demo
    accounts. Set ``ADMIN_PASSWORD`` to override its default password, or leave
    it unset to use ``Admin@123``. ``SEED_AUTO=0`` disables seeding entirely.

    Returns True when accounts were created.
    """
    if os.environ.get("SEED_AUTO", "1") != "1":
        return False
    if conn.execute("SELECT COUNT(*) FROM user").fetchone()[0] > 0:
        return False

    # Lazy import: app.utils imports get_db from this module.
    from .utils import hash_password, now_str

    import json

    admin_password = os.environ.get("ADMIN_PASSWORD", "").strip() or "Admin@123"
    users = [("admin", admin_password, "系统管理员", "admin", "管理层")]
    created_at = now_str()
    for username, password, display_name, role, department in users:
        conn.execute(
            """INSERT INTO user
                 (username, password_hash, display_name, role, roles,
                  department, is_active, created_at)
               VALUES (?, ?, ?, ?, ?, ?, 1, ?)""",
            (username, hash_password(password), display_name, role,
             json.dumps([role]), department, created_at),
        )
    return True


def _migrate_departments(conn, now):
    """Import legacy free-text department labels into the department master."""
    for table in ("user", "contract"):
        cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        if "department" not in cols:
            continue
        names = conn.execute(
            f"SELECT DISTINCT TRIM(department) AS name FROM {table} "
            "WHERE department IS NOT NULL AND TRIM(department) != ''"
        ).fetchall()
        for row in names:
            conn.execute(
                """INSERT OR IGNORE INTO department
                     (name, code, parent_id, manager_id, description, is_active,
                      sort_order, created_at, updated_at)
                   VALUES (?, NULL, NULL, NULL, NULL, 1, 0, ?, ?)""",
                (row["name"], now, now),
            )
        if "department_id" in cols:
            conn.execute(
                f"""UPDATE {table} SET department_id = (
                        SELECT id FROM department WHERE department.name = {table}.department
                    )
                    WHERE (department_id IS NULL OR department_id = '')
                      AND department IS NOT NULL AND TRIM(department) != ''"""
            )

    # Give the first department a manager so department-manager approval nodes
    # are resolvable out of the box on a fresh installation.
    admin = conn.execute("SELECT id FROM user WHERE username = 'admin'").fetchone()
    if admin and not conn.execute(
        "SELECT 1 FROM department WHERE manager_id IS NOT NULL LIMIT 1"
    ).fetchone():
        dept = conn.execute(
            "SELECT id FROM department WHERE name = '管理层'"
        ).fetchone() or conn.execute(
            "SELECT id FROM department ORDER BY id LIMIT 1"
        ).fetchone()
        if dept:
            conn.execute(
                "UPDATE department SET manager_id = ?, updated_at = ? WHERE id = ?",
                (admin["id"], now, dept["id"]),
            )


def _migrate_approval_flows(conn, now, chains_path):
    """Import the legacy approval_chains.json into database-backed flows."""
    if conn.execute("SELECT COUNT(*) FROM approval_flow").fetchone()[0] > 0:
        return
    if not chains_path or not os.path.exists(chains_path):
        return
    with open(chains_path, "r", encoding="utf-8") as handle:
        chains = json.load(handle)
    for contract_type, nodes in chains.items():
        if not isinstance(nodes, list) or not nodes:
            continue
        cursor = conn.execute(
            """INSERT INTO approval_flow
                 (name, contract_type, description, is_active, created_at, updated_at)
               VALUES (?, ?, NULL, 1, ?, ?)""",
            ("默认流程" if contract_type == "default" else contract_type,
             contract_type, now, now),
        )
        flow_id = cursor.lastrowid
        for order, node in enumerate(nodes, start=1):
            name = node.get("name") or f"审批节点 {order}"
            role = (node.get("role") or "").strip()
            if role and name not in ("部门负责人", "部门主管"):
                approver_type, approver_role = "role", role
            else:
                approver_type, approver_role = "department_manager", None
            conn.execute(
                """INSERT INTO approval_flow_node
                     (flow_id, node_order, node_name, approver_type,
                      approver_role, department_id, created_at)
                   VALUES (?, ?, ?, ?, ?, NULL, ?)""",
                (flow_id, order, name, approver_type, approver_role, now),
            )


EXTERNAL_FLOW_KEY = "__external__"


def _seed_external_flow(conn, now):
    """Create the default counterparty-stamped (external) approval flow once.

    External contracts are registered from an already-stamped counterparty
    document and can be any contract type, so they use a single dedicated flow
    matched by ``source='external'`` instead of the per-type flows. Admins can
    edit it freely; disabling it (is_active=0) keeps the row so it is not
    recreated, while a fresh seed only happens when no external flow exists.
    """
    if conn.execute(
        "SELECT 1 FROM approval_flow WHERE source = 'external' LIMIT 1"
    ).fetchone():
        return
    cursor = conn.execute(
        """INSERT INTO approval_flow
             (name, contract_type, source, description, is_active, created_at, updated_at)
           VALUES (?, ?, 'external', ?, 1, ?, ?)""",
        (
            "外部合同审批",
            EXTERNAL_FLOW_KEY,
            "外部登记合同（对方盖章件）审批：业务复核 → 法务审核 → 管理员终审",
            now, now,
        ),
    )
    flow_id = cursor.lastrowid
    nodes = (
        ("业务部门复核", "department_manager", None),
        ("法务审核", "role", "legal"),
        ("管理员终审", "role", "admin"),
    )
    for order, (name, approver_type, role) in enumerate(nodes, start=1):
        conn.execute(
            """INSERT INTO approval_flow_node
                 (flow_id, node_order, node_name, approver_type,
                  approver_role, department_id, sign_mode, created_at)
               VALUES (?, ?, ?, ?, ?, NULL, 'single', ?)""",
            (flow_id, order, name, approver_type, role, now),
        )


SYSTEM_ADMIN_POSITION_CODE = "SYS_ADMIN"
SYSTEM_ADMIN_POSITION_NAME = "系统管理员"


def _seed_system_admin_position(conn, now):
    """Seed the standalone 「系统管理员」 position and bind admin accounts.

    In the v2 permission model a position is a pure organizational attribute;
    system-maintenance capabilities live in the built-in ``system_admin`` role
    pack, not in the position.  The position row is kept so existing accounts
    keep their organizational assignment.
    """
    row = conn.execute(
        "SELECT id FROM position WHERE code = ? OR name = ?",
        (SYSTEM_ADMIN_POSITION_CODE, SYSTEM_ADMIN_POSITION_NAME),
    ).fetchone()
    if row is None:
        cursor = conn.execute(
            """INSERT INTO position
                 (name, code, department_id, scope, description, permissions,
                  is_active, sort_order, created_at, updated_at)
               VALUES (?, ?, NULL, 'independent', ?, '[]', 1, 0, ?, ?)""",
            (
                SYSTEM_ADMIN_POSITION_NAME,
                SYSTEM_ADMIN_POSITION_CODE,
                "系统构建与维护岗位（独立于部门）；功能权限由 system_admin 角色承载",
                now, now,
            ),
        )
        position_id = cursor.lastrowid
    else:
        position_id = row["id"]
        conn.execute(
            "UPDATE position SET permissions = '[]' WHERE id = ?", (position_id,)
        )
    conn.execute(
        "UPDATE user SET position_id = ? WHERE role = 'admin' AND position_id IS NULL",
        (position_id,),
    )


def _migrate_contract_manager(conn, now):
    """Upgrade contract_manager to support department grants + granular flags.

    The original table declared ``user_id NOT NULL``; SQLite cannot relax that
    in place, so a one-off table rebuild is performed when needed.
    """
    cols = {
        row[1]: row for row in conn.execute("PRAGMA table_info(contract_manager)")
    }
    if not cols:
        return
    needs_rebuild = cols["user_id"][3] == 1  # notnull flag
    if needs_rebuild:
        conn.execute("DROP TABLE IF EXISTS contract_manager_new")
        conn.execute(
            """CREATE TABLE contract_manager_new (
                 id INTEGER PRIMARY KEY AUTOINCREMENT,
                 contract_id INTEGER NOT NULL,
                 subject_type TEXT NOT NULL DEFAULT '',
                 user_id INTEGER,
                 department_id INTEGER,
                 position_id INTEGER,
                 can_view INTEGER NOT NULL DEFAULT 1,
                 can_edit INTEGER NOT NULL DEFAULT 1,
                 can_manage_files INTEGER NOT NULL DEFAULT 1,
                 can_delete INTEGER NOT NULL DEFAULT 0,
                 granted_by INTEGER,
                 granted_at TEXT NOT NULL,
                 UNIQUE (contract_id, user_id),
                 FOREIGN KEY (contract_id) REFERENCES contract(id),
                 FOREIGN KEY (user_id) REFERENCES user(id)
               )"""
        )
        sel_dept = "department_id" if "department_id" in cols else "NULL"
        sel_pos = "position_id" if "position_id" in cols else "NULL"
        if "can_view" in cols:
            sel_flags = "can_view, can_edit, can_manage_files, can_delete"
        else:
            sel_flags = "1, 1, 1, 0"
        conn.execute(
            f"""INSERT INTO contract_manager_new
                  (id, contract_id, subject_type, user_id, department_id, position_id,
                   can_view, can_edit, can_manage_files, can_delete,
                   granted_by, granted_at)
                SELECT id, contract_id,
                       CASE WHEN user_id IS NOT NULL THEN 'user'
                            WHEN position_id IS NOT NULL THEN 'position'
                            ELSE 'department' END,
                       user_id, {sel_dept}, {sel_pos},
                       {sel_flags}, granted_by, granted_at
                  FROM contract_manager"""
        )
        conn.execute("DROP TABLE contract_manager")
        conn.execute("ALTER TABLE contract_manager_new RENAME TO contract_manager")
    else:
        for column, ddl in (
            ("department_id", "INTEGER"),
            ("position_id", "INTEGER"),
            ("can_view", "INTEGER NOT NULL DEFAULT 1"),
            ("can_edit", "INTEGER NOT NULL DEFAULT 1"),
            ("can_manage_files", "INTEGER NOT NULL DEFAULT 1"),
            ("can_delete", "INTEGER NOT NULL DEFAULT 0"),
            ("subject_type", "TEXT NOT NULL DEFAULT ''"),
        ):
            if column not in cols:
                conn.execute(
                    f"ALTER TABLE contract_manager ADD COLUMN {column} {ddl}"
                )
    conn.execute(
        "UPDATE contract_manager SET subject_type = CASE "
        "WHEN user_id IS NOT NULL THEN 'user' "
        "WHEN position_id IS NOT NULL THEN 'position' ELSE 'department' END "
        "WHERE subject_type IS NULL OR subject_type = ''"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_manager_user "
        "ON contract_manager(user_id, contract_id)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_manager_dept "
        "ON contract_manager(department_id, contract_id)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_manager_position "
        "ON contract_manager(position_id, contract_id)"
    )
    conn.execute("DROP INDEX IF EXISTS idx_manager_contract_dept")
    conn.execute("DROP INDEX IF EXISTS idx_manager_contract_position")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_manager_subject "
        "ON contract_manager(contract_id, subject_type, department_id, "
        "position_id, user_id)"
    )


def get_db():
    """Return the request-scoped SQLite connection."""
    if "db" not in g:
        conn = sqlite3.connect(current_app.config["DATABASE"], timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        g.db = conn
    return g.db


def close_db(_error=None):
    """Close the connection at the end of the request."""
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db(app=None):
    """Create data directories, enable WAL and apply the idempotent schema."""
    config = app.config if app is not None else current_app.config
    db_path = config["DATABASE"]
    os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)
    os.makedirs(config["UPLOAD_FOLDER"], exist_ok=True)

    conn = sqlite3.connect(db_path, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA foreign_keys = ON")
        conn.executescript(SCHEMA)

        # Templates can flag which of their fields are mandatory; the list is
        # stored as a JSON array of field names.
        template_cols = {row[1] for row in conn.execute(
            "PRAGMA table_info(contract_template)"
        )}
        if "required_fields" not in template_cols:
            conn.execute(
                "ALTER TABLE contract_template ADD COLUMN required_fields TEXT"
            )

        # v2.25.0: 相对方与模板也可归属分组和标签，用于在新建/录入合同时
        # 提前过滤模板与相对方下拉。旧库补列即可，默认不分组、无标签。
        if "group_name" not in template_cols:
            conn.execute("ALTER TABLE contract_template ADD COLUMN group_name TEXT")

        # Company profile columns were added after the settings table shipped.
        settings_cols = {row[1] for row in conn.execute(
            "PRAGMA table_info(app_settings)"
        )}
        for column in (
            "company_name", "company_credit_code", "company_address",
            "company_legal_person", "company_phone", "company_email",
            "company_bank_name", "company_bank_account", "company_seal_path",
        ):
            if column not in settings_cols:
                conn.execute(
                    f"ALTER TABLE app_settings ADD COLUMN {column} TEXT NOT NULL DEFAULT ''"
                )

        # Counterparties gained a bank name for payment clauses.
        party_cols = {row[1] for row in conn.execute(
            "PRAGMA table_info(counterparty)"
        )}
        if "bank_name" not in party_cols:
            conn.execute("ALTER TABLE counterparty ADD COLUMN bank_name TEXT")
        if "group_name" not in party_cols:
            conn.execute("ALTER TABLE counterparty ADD COLUMN group_name TEXT")

        # A contract body is frozen when its approval flow completes, marking
        # the version that was actually approved.
        file_cols = {row[1] for row in conn.execute(
            "PRAGMA table_info(contract_file)"
        )}
        if "frozen_at" not in file_cols:
            conn.execute("ALTER TABLE contract_file ADD COLUMN frozen_at TEXT")
        if "frozen_by" not in file_cols:
            conn.execute("ALTER TABLE contract_file ADD COLUMN frozen_by INTEGER")

        # Additive migrations for databases created before these fields existed.
        # Indexes are created afterwards because CREATE INDEX on a missing
        # column would fail when upgrading an old database.
        columns = {row[1] for row in conn.execute("PRAGMA table_info(contract)")}
        if "source" not in columns:
            conn.execute(
                "ALTER TABLE contract ADD COLUMN source TEXT NOT NULL DEFAULT 'internal'"
            )
        if "group_name" not in columns:
            conn.execute("ALTER TABLE contract ADD COLUMN group_name TEXT")
        if "template_values" not in columns:
            conn.execute("ALTER TABLE contract ADD COLUMN template_values TEXT")
        if "seal_enabled" not in columns:
            conn.execute(
                "ALTER TABLE contract ADD COLUMN seal_enabled INTEGER NOT NULL DEFAULT 1"
            )
        if "renewed_from_id" not in columns:
            conn.execute("ALTER TABLE contract ADD COLUMN renewed_from_id INTEGER")
        if "deleted_at" not in columns:
            conn.execute("ALTER TABLE contract ADD COLUMN deleted_at TEXT")
        if "pricing_type" not in columns:
            conn.execute(
                "ALTER TABLE contract ADD COLUMN pricing_type "
                "TEXT NOT NULL DEFAULT 'fixed_total'"
            )
        # v2.18.0: 单价从合同主字段移除，改由 contract_fee_item 明细承载。
        # SQLite 3.35+ 支持 DROP COLUMN；仅当列仍存在时移除（幂等）。
        for legacy_col in ("unit_price", "price_unit"):
            if legacy_col in columns:
                conn.execute(f"ALTER TABLE contract DROP COLUMN {legacy_col}")

        # v2.24.0: 处理费明细支持「固定单价 / 交易时市场行情价」两种计价依据。
        fee_cols = {row[1] for row in conn.execute(
            "PRAGMA table_info(contract_fee_item)"
        )}
        if "pricing_basis" not in fee_cols:
            conn.execute(
                "ALTER TABLE contract_fee_item ADD COLUMN pricing_basis "
                "TEXT NOT NULL DEFAULT 'fixed'"
            )
        if "price_note" not in fee_cols:
            conn.execute(
                "ALTER TABLE contract_fee_item ADD COLUMN price_note TEXT"
            )
        for table in ("user", "contract"):
            cols = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
            if "department_id" not in cols:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN department_id INTEGER")

        # Paper-original archive location is company-wide now: normalise any
        # legacy per-user values so every contract shares one directory.
        archive_location = (
            config.get("CONTRACT_ARCHIVE_LOCATION") or ""
        ).strip() or "合同档案（纸质原件）"
        conn.execute(
            "UPDATE contract SET original_location = ? "
            "WHERE original_location IS NULL OR original_location != ?",
            (archive_location, archive_location),
        )

        # User profile fields used by the dictionary / auto-location features.
        user_cols = {row[1] for row in conn.execute("PRAGMA table_info(user)")}
        if "position_id" not in user_cols:
            conn.execute("ALTER TABLE user ADD COLUMN position_id INTEGER")
        if "permissions" not in user_cols:
            conn.execute(
                "ALTER TABLE user ADD COLUMN permissions TEXT NOT NULL DEFAULT '[]'"
            )
        pos_cols = {row[1] for row in conn.execute("PRAGMA table_info(position)")}
        if "department_id" not in pos_cols:
            conn.execute("ALTER TABLE position ADD COLUMN department_id INTEGER")
        if "scope" not in pos_cols:
            # v2.28.0: 职位归属类型（部门通用 / 部门独有 / 独立于部门）。
            # 旧数据：绑定部门的视为部门独有；系统管理员职位独立于部门；
            # 其余空部门职位视为部门通用。
            conn.execute(
                "ALTER TABLE position ADD COLUMN scope TEXT NOT NULL DEFAULT 'shared'"
            )
            conn.execute(
                "UPDATE position SET scope = 'department' "
                "WHERE department_id IS NOT NULL"
            )
            conn.execute(
                "UPDATE position SET scope = 'independent' WHERE code = ?",
                (SYSTEM_ADMIN_POSITION_CODE,),
            )

        # Attachments used to share the version chain with sealed scans; now
        # every attachment is independent, so restore them as current v1.
        conn.execute(
            "UPDATE contract_file SET is_current = 1, version_no = 1 "
            "WHERE file_category = 'attachment' AND deleted_at IS NULL"
        )

        # Tag groups come only from 分组维护 (contract_group); when adding the
        # column to legacy databases, leave tags ungrouped — do not seed a
        # hardcoded group name.
        tag_cols = {
            row[1] for row in conn.execute("PRAGMA table_info(contract_tag_master)")
        }
        if "group_name" not in tag_cols:
            conn.execute(
                "ALTER TABLE contract_tag_master ADD COLUMN group_name TEXT"
            )
        if "renewal_enabled" not in tag_cols:
            conn.execute(
                "ALTER TABLE contract_tag_master ADD COLUMN renewal_enabled INTEGER NOT NULL DEFAULT 1"
            )
        dept_cols = {row[1] for row in conn.execute("PRAGMA table_info(department)")}
        if "permissions" not in dept_cols:
            conn.execute(
                "ALTER TABLE department ADD COLUMN permissions TEXT NOT NULL DEFAULT '[]'"
            )
        if "token_version" not in user_cols:
            conn.execute(
                "ALTER TABLE user ADD COLUMN token_version INTEGER NOT NULL DEFAULT 0"
            )
        if "gender" not in user_cols:
            conn.execute("ALTER TABLE user ADD COLUMN gender TEXT")
        if "original_location" not in user_cols:
            conn.execute("ALTER TABLE user ADD COLUMN original_location TEXT")
        if "email" not in user_cols:
            conn.execute("ALTER TABLE user ADD COLUMN email TEXT")

        # Approval recipients are recorded on the instance so the audit trail
        # shows exactly who was notified when the flow completed.
        instance_cols = {row[1] for row in conn.execute(
            "PRAGMA table_info(approval_instance)"
        )}
        for column in ("notify_user_ids", "notify_emails", "notify_message"):
            if column not in instance_cols:
                conn.execute(
                    f"ALTER TABLE approval_instance ADD COLUMN {column} TEXT"
                )

        # Todo reminders link back to the approval node they refer to. Create
        # the column first, then the dedupe index (which needs the column).
        notif_cols = {row[1] for row in conn.execute(
            "PRAGMA table_info(notification)"
        )}
        if "node_id" not in notif_cols:
            conn.execute("ALTER TABLE notification ADD COLUMN node_id INTEGER")
        conn.execute(
            """CREATE UNIQUE INDEX IF NOT EXISTS idx_notification_todo
                 ON notification(instance_id, node_id, user_id, notify_type)
               WHERE notify_type = 'approval_todo'"""
        )

        flow_cols = {row[1] for row in conn.execute(
            "PRAGMA table_info(approval_flow)"
        )}
        if "source" not in flow_cols:
            conn.execute(
                "ALTER TABLE approval_flow ADD COLUMN source TEXT NOT NULL DEFAULT 'internal'"
            )

        # Approval-flow rules: sign mode (single/or/and), conditional gates and
        # the group id that links countersign/or-sign peers inside an instance.
        flow_node_cols = {row[1] for row in conn.execute(
            "PRAGMA table_info(approval_flow_node)"
        )}
        for column, ddl in (
            ("sign_mode", "TEXT NOT NULL DEFAULT 'single'"),
            ("condition_field", "TEXT"),
            ("condition_op", "TEXT"),
            ("condition_value", "TEXT"),
        ):
            if column not in flow_node_cols:
                conn.execute(f"ALTER TABLE approval_flow_node ADD COLUMN {column} {ddl}")
        node_cols = {row[1] for row in conn.execute("PRAGMA table_info(approval_node)")}
        for column, ddl in (
            ("sign_mode", "TEXT NOT NULL DEFAULT 'single'"),
            ("group_id", "INTEGER"),
        ):
            if column not in node_cols:
                conn.execute(f"ALTER TABLE approval_node ADD COLUMN {column} {ddl}")

        # Import free-text group labels used before contract_group existed.
        # INSERT OR IGNORE keeps manually edited names intact on later starts.
        imported_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        legacy_groups = conn.execute(
            "SELECT DISTINCT TRIM(group_name) AS name FROM contract "
            "WHERE group_name IS NOT NULL AND TRIM(group_name) != ''"
        ).fetchall()
        for row in legacy_groups:
            conn.execute(
                """INSERT OR IGNORE INTO contract_group
                     (name, description, is_active, sort_order, created_at, updated_at)
                   VALUES (?, NULL, 1, 0, ?, ?)""",
                (row[0], imported_at, imported_at),
            )

        # Import free-text counterparties used before the master table existed.
        # Names are stored verbatim so existing contracts keep resolving; later
        # edits in the master page can enrich the record without touching rows.
        legacy_counterparties = conn.execute(
            "SELECT DISTINCT TRIM(counterparty) AS name FROM contract "
            "WHERE counterparty IS NOT NULL AND TRIM(counterparty) != ''"
        ).fetchall()
        for row in legacy_counterparties:
            conn.execute(
                """INSERT OR IGNORE INTO counterparty
                     (name, is_active, created_at, updated_at)
                   VALUES (?, 1, ?, ?)""",
                (row[0], imported_at, imported_at),
            )

        # Staged uploads gained an optional remark (used by counterparty files).
        staged_cols = {
            row[1] for row in conn.execute("PRAGMA table_info(staged_upload)")
        }
        if "remark" not in staged_cols:
            conn.execute("ALTER TABLE staged_upload ADD COLUMN remark TEXT")

        conn.execute("CREATE INDEX IF NOT EXISTS idx_contract_source ON contract(source)")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_contract_group ON contract(group_name)"
        )

        # v2.32.0: 角色权限包（多角色 + 内置角色元数据）与 user.roles 回填。
        from .roles import migrate_roles
        migrate_roles(conn, imported_at)

        # Full-text index (optional). Rebuild only on first creation so we do
        # not pay the cost on every boot; triggers keep it in sync afterwards.
        from .search import ensure_schema, rebuild
        fts_table_before = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='contract_fts'"
        ).fetchone()
        if ensure_schema(conn) and not fts_table_before:
            rebuild(conn)

        conn.commit()

        seeded = ensure_default_users(conn)
        if seeded:
            conn.commit()
            hint = (
                "admin / <ADMIN_PASSWORD>"
                if os.environ.get("ADMIN_PASSWORD", "").strip()
                else "admin / Admin@123"
            )
            print(
                "[contract-manager] Fresh database: admin account created. "
                "Login: " + hint,
                flush=True,
            )

        _migrate_contract_manager(conn, imported_at)
        _migrate_departments(conn, imported_at)
        _migrate_approval_flows(
            conn, imported_at, config.get("APPROVAL_CHAINS_PATH")
        )
        _seed_external_flow(conn, imported_at)
        _migrate_contract_tags(conn, imported_at)
        _seed_dictionaries(conn, imported_at)
        _migrate_system_config(conn, imported_at)
        _seed_system_admin_position(conn, imported_at)
        # v2 permission model: one-time data-scope / role-pack migration.
        from .permission_migration import migrate_permission_model
        migrate_permission_model(conn, imported_at)
        conn.commit()
    finally:
        conn.close()
