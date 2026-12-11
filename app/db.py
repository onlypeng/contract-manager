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
  role TEXT NOT NULL,                -- admin / legal / business / approver / viewer
  department TEXT,                   -- legacy free text, kept for compatibility
  department_id INTEGER,             -- FK to department.id (logical, no constraint)
  gender TEXT,                       -- code from dict_entry (category 'gender')
  original_location TEXT,            -- default paper-original storage location
  email TEXT,                        -- contact address for approval notifications
  is_active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL
);

-- 部门主数据（支持上级部门与部门负责人）
CREATE TABLE IF NOT EXISTS department (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL UNIQUE,
  code TEXT UNIQUE,
  parent_id INTEGER,
  manager_id INTEGER,
  description TEXT,
  is_active INTEGER NOT NULL DEFAULT 1,
  sort_order INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_department_parent ON department(parent_id);

-- 合同模板
CREATE TABLE IF NOT EXISTS contract_template (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  contract_type TEXT NOT NULL,
  stored_path TEXT NOT NULL,
  original_name TEXT NOT NULL,
  is_active INTEGER NOT NULL DEFAULT 1,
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

-- 合同主表
CREATE TABLE IF NOT EXISTS contract (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  contract_no TEXT NOT NULL UNIQUE,
  title TEXT NOT NULL,
  contract_type TEXT NOT NULL,
  counterparty TEXT NOT NULL,
  amount REAL,
  currency TEXT DEFAULT 'CNY',
  start_date TEXT,
  end_date TEXT,
  owner_id INTEGER NOT NULL,
  department TEXT,                   -- legacy free text, kept for compatibility
  department_id INTEGER,
  template_id INTEGER,
  source TEXT NOT NULL DEFAULT 'internal',   -- internal / external
  group_name TEXT,                           -- 分组（项目 / 业务线 / 客户群）
  status TEXT NOT NULL DEFAULT 'draft',
  -- draft / approving / approved / signed / archived / terminated
  signed_date TEXT,
  signer TEXT,
  original_location TEXT,
  remark TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  FOREIGN KEY (owner_id) REFERENCES user(id),
  FOREIGN KEY (template_id) REFERENCES contract_template(id)
);
CREATE INDEX IF NOT EXISTS idx_contract_status ON contract(status);
CREATE INDEX IF NOT EXISTS idx_contract_end_date ON contract(end_date);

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
  uploaded_by INTEGER,
  uploaded_at TEXT NOT NULL,
  deleted_at TEXT,
  FOREIGN KEY (contract_id) REFERENCES contract(id),
  FOREIGN KEY (uploaded_by) REFERENCES user(id)
);
CREATE INDEX IF NOT EXISTS idx_file_contract_category
  ON contract_file(contract_id, file_category, is_current);

-- 合同管理人（授权他人管理非本人创建的合同）
CREATE TABLE IF NOT EXISTS contract_manager (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  contract_id INTEGER NOT NULL,
  user_id INTEGER NOT NULL,
  granted_by INTEGER,
  granted_at TEXT NOT NULL,
  UNIQUE (contract_id, user_id),
  FOREIGN KEY (contract_id) REFERENCES contract(id),
  FOREIGN KEY (user_id) REFERENCES user(id)
);
CREATE INDEX IF NOT EXISTS idx_manager_user ON contract_manager(user_id, contract_id);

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
  result TEXT NOT NULL DEFAULT 'pending',  -- pending / approved / rejected / transferred
  comment TEXT,
  acted_at TEXT,
  created_at TEXT NOT NULL,
  FOREIGN KEY (instance_id) REFERENCES approval_instance(id),
  FOREIGN KEY (approver_id) REFERENCES user(id)
);
CREATE INDEX IF NOT EXISTS idx_node_approver_result ON approval_node(approver_id, result);
CREATE INDEX IF NOT EXISTS idx_node_instance ON approval_node(instance_id, node_order);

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


# Built-in dictionary types. ``entries`` are (value, label, is_default).
# contract_type values intentionally equal their labels so legacy free-text
# contract rows (e.g. "服务协议") keep rendering without a data migration.
DEFAULT_DICTIONARIES = (
    ("contract_type", "合同类型", "合同台账、模板、审批流程共用的合同类型", 10, (
        ("服务协议", "服务协议", 1),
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
    ("gender", "性别", "用户档案中的性别选项", 30, (
        ("male", "男", 1),
        ("female", "女", 0),
        ("unknown", "未知", 0),
    )),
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

    admin_password = os.environ.get("ADMIN_PASSWORD", "").strip() or "Admin@123"
    users = [("admin", admin_password, "系统管理员", "admin", "管理层")]
    created_at = now_str()
    for username, password, display_name, role, department in users:
        conn.execute(
            """INSERT INTO user
                 (username, password_hash, display_name, role, department, is_active, created_at)
               VALUES (?, ?, ?, ?, ?, 1, ?)""",
            (username, hash_password(password), display_name, role, department, created_at),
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
        for table in ("user", "contract"):
            cols = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
            if "department_id" not in cols:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN department_id INTEGER")

        # User profile fields used by the dictionary / auto-location features.
        user_cols = {row[1] for row in conn.execute("PRAGMA table_info(user)")}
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

        conn.execute("CREATE INDEX IF NOT EXISTS idx_contract_source ON contract(source)")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_contract_group ON contract(group_name)"
        )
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

        _migrate_departments(conn, imported_at)
        _migrate_approval_flows(
            conn, imported_at, config.get("APPROVAL_CHAINS_PATH")
        )
        _seed_dictionaries(conn, imported_at)
        conn.commit()
    finally:
        conn.close()
