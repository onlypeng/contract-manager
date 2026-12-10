"""SQLite connection management and schema initialization.

The application uses the stdlib sqlite3 driver directly (no ORM). WAL mode is
enabled once at initialization so a single gunicorn worker can serve reads
while a write transaction is in progress.
"""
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
  department TEXT,
  is_active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL
);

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
  department TEXT,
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

        if ensure_default_users(conn):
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
    finally:
        conn.close()
