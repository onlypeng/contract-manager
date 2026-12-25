"""Data-scope policies: the single source of truth for contract visibility.

Roles decide *what* a user can do; data-scope policies decide *which* org
contracts a user can see.  A policy binds one scope level to a department,
position or user and is evaluated as the maximum matching level:

* ``self``           – own / explicitly shared / participating contracts (default)
* ``department``     – contracts of the user's own department
* ``department_tree``– own department and all descendants
* ``all``            – every department

Department policies cascade down the org tree (a policy on an ancestor
department covers its descendants).  Role packs are intentionally not part of
this table and never carry scope keys; legacy ``data_scope_*`` entries are
converted once by :mod:`app.permission_migration`.
"""
import json

from .authz import DATA_SCOPE_LABELS, DATA_SCOPE_LEVELS, is_admin
from .org_hierarchy import department_ancestor_ids

SCOPE_LEVELS = ("self", "department", "department_tree", "all")
SCOPE_LABELS = DATA_SCOPE_LABELS
SUBJECT_TYPES = ("department", "position", "user")
SUBJECT_LABELS = {"department": "部门", "position": "职位", "user": "用户"}
DEFAULT_SCOPE = "self"
LEGACY_SCOPE_KEYS = (
    "data_scope_department", "data_scope_department_tree", "data_scope_all",
)


def normalize_level(value):
    value = str(value or "").strip()
    return value if value in SCOPE_LEVELS else DEFAULT_SCOPE


def ensure_schema(conn):
    conn.execute(
        """CREATE TABLE IF NOT EXISTS data_scope_policy (
             id INTEGER PRIMARY KEY AUTOINCREMENT,
             resource_type TEXT NOT NULL DEFAULT 'contract',
             subject_type TEXT NOT NULL,
             subject_id INTEGER NOT NULL,
             scope_level TEXT NOT NULL DEFAULT 'self',
             created_at TEXT,
             updated_at TEXT,
             UNIQUE(resource_type, subject_type, subject_id)
           )"""
    )


def set_policy(db, subject_type, subject_id, level, resource_type="contract"):
    """Create, update or clear (``self``) one data-scope policy."""
    subject_type = str(subject_type or "").strip()
    level = normalize_level(level)
    subject_id = int(subject_id)
    if subject_type not in SUBJECT_TYPES:
        raise ValueError("subject_type 无效")
    if level == DEFAULT_SCOPE:
        db.execute(
            "DELETE FROM data_scope_policy "
            "WHERE resource_type = ? AND subject_type = ? AND subject_id = ?",
            (resource_type, subject_type, subject_id),
        )
        return None
    existing = db.execute(
        "SELECT id FROM data_scope_policy "
        "WHERE resource_type = ? AND subject_type = ? AND subject_id = ?",
        (resource_type, subject_type, subject_id),
    ).fetchone()
    if existing:
        db.execute(
            "UPDATE data_scope_policy SET scope_level = ?, updated_at = datetime('now') "
            "WHERE id = ?",
            (level, existing["id"]),
        )
        return existing["id"]
    cursor = db.execute(
        """INSERT INTO data_scope_policy
             (resource_type, subject_type, subject_id, scope_level, created_at, updated_at)
           VALUES (?, ?, ?, ?, datetime('now'), datetime('now'))""",
        (resource_type, subject_type, subject_id, level),
    )
    return cursor.lastrowid


def policy_for_subject(db, subject_type, subject_id, resource_type="contract"):
    row = db.execute(
        "SELECT * FROM data_scope_policy "
        "WHERE resource_type = ? AND subject_type = ? AND subject_id = ?",
        (resource_type, subject_type, subject_id),
    ).fetchone()
    return row["scope_level"] if row else DEFAULT_SCOPE


def list_policies(db, resource_type="contract"):
    return db.execute(
        "SELECT * FROM data_scope_policy WHERE resource_type = ? "
        "ORDER BY subject_type, subject_id",
        (resource_type,),
    ).fetchall()


def _raw_entries(raw):
    if raw is None:
        return []
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return []
        try:
            raw = json.loads(text)
        except (TypeError, ValueError):
            return [text]
    if not isinstance(raw, list):
        return []
    return [str(item or "").strip() for item in raw if str(item or "").strip()]


def legacy_scope_key_level(entry):
    """Map a legacy ``data_scope_*`` key (or plain level) to a scope level."""
    entry = str(entry or "").strip()
    if entry in DATA_SCOPE_LEVELS:
        return entry
    if entry.startswith("data_scope_"):
        candidate = entry[len("data_scope_"):]
        if candidate in DATA_SCOPE_LEVELS:
            return candidate
    return None


def scope_for_user(db, user, roles=(), resource_type="contract"):
    """Return ``(scope_level, source_label)`` for one user."""
    if user is None:
        return DEFAULT_SCOPE, "默认"
    if is_admin(user):
        return "all", "管理员"
    user_id = user["id"] if hasattr(user, "keys") and "id" in user.keys() else None
    keys = user.keys() if hasattr(user, "keys") else ()
    dept_id = user["department_id"] if "department_id" in keys else None
    dept_ids = set(department_ancestor_ids(db, dept_id)) if dept_id else set()
    position_id = user["position_id"] if "position_id" in keys else None

    best_level = DEFAULT_SCOPE
    best_value = DATA_SCOPE_LEVELS[DEFAULT_SCOPE]
    source = "默认"
    rows = db.execute(
        "SELECT * FROM data_scope_policy WHERE resource_type = ?",
        (resource_type,),
    ).fetchall()
    for row in rows:
        matches = False
        if row["subject_type"] == "user" and row["subject_id"] == user_id:
            matches = True
        elif row["subject_type"] == "department" and row["subject_id"] in dept_ids:
            matches = True
        elif row["subject_type"] == "position" and position_id and row["subject_id"] == position_id:
            matches = True
        if not matches:
            continue
        level = normalize_level(row["scope_level"])
        value = DATA_SCOPE_LEVELS[level]
        if value > best_value:
            best_value = value
            best_level = level
            source = f"{SUBJECT_LABELS.get(row['subject_type'], row['subject_type'])}数据范围"
    return best_level, source


def preview_scope(db, department_id=None, position_id=None, user_id=None,
                  roles=(), resource_type="contract"):
    """Data scope for a hypothetical user (permission preview)."""
    best_level = DEFAULT_SCOPE
    best_value = DATA_SCOPE_LEVELS[DEFAULT_SCOPE]
    source = "默认"
    if "admin" in tuple(roles or ()):
        return "all", "管理员"
    rows = db.execute(
        "SELECT * FROM data_scope_policy WHERE resource_type = ?",
        (resource_type,),
    ).fetchall()
    dept_ids = set(department_ancestor_ids(db, department_id)) if department_id else set()
    for row in rows:
        matches = (
            (row["subject_type"] == "user" and user_id and row["subject_id"] == user_id)
            or (row["subject_type"] == "department" and row["subject_id"] in dept_ids)
            or (row["subject_type"] == "position" and position_id and row["subject_id"] == position_id)
        )
        if not matches:
            continue
        level = normalize_level(row["scope_level"])
        value = DATA_SCOPE_LEVELS[level]
        if value > best_value:
            best_value = value
            best_level = level
            source = f"{SUBJECT_LABELS.get(row['subject_type'], row['subject_type'])}数据范围"
    return best_level, source
