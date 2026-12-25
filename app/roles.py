"""Role permission packs: data-driven roles assignable many-to-many.

A role is a **positive-only functional permission pack** stored in
``role_permission``.  Users may hold several roles (``user.roles`` JSON array,
with ``user.role`` kept as the primary role for legacy code / approval flows).
Effective permissions are the union of all active role packs (implication
closure applied); data visibility is configured separately in
:mod:`app.data_scope` and contract-level exceptions live in contract ACL.

Only the built-in ``admin`` role keeps a code-level super-admin safety net;
every other role's keys live in its pack.
"""
import json
import re

ROLE_CODE_RE = re.compile(r"^[a-z][a-z0-9_]{1,29}$")

# code: (name, description, sort_order)
BUILTIN_ROLE_META = {
    "admin": ("管理员", "超级管理员，固定拥有全部权限", 1),
    "system_admin": ("系统管理员", "用户、角色、部门、职位、流程等系统维护", 2),
    "legal": ("法务", "合同与法务管理", 3),
    "business": ("业务发起人", "发起并经办合同", 4),
    "approver": ("审批人", "处理待办审批", 5),
    "viewer": ("只读", "查看与导出合同", 6),
}
BUILTIN_ROLE_CODES = tuple(BUILTIN_ROLE_META)

BUILTIN_ROLE_DEFAULTS = {
    "system_admin": [
        "dashboard:read", "notification:read", "notification:manage",
        "user:read", "user:manage", "role:read", "role:manage",
        "department:read", "department:manage",
        "position:read", "position:manage",
        "flow:read", "flow:manage",
        "dictionary:read", "dictionary:manage",
        "company:read", "company:manage", "email:read", "email:manage",
        "tag:read", "tag:manage", "logs:read", "system:upgrade",
    ],
    "legal": [
        "dashboard:read", "notification:read",
        "contract:read", "contract:create", "contract:external",
        "contract:signed_entry", "contract:import", "contract:export",
        "contract:update", "contract:submit", "contract:sign",
        "contract:renew", "contract:archive", "contract:terminate",
        "contract:grant", "contract:manage_all", "contract_file:manage",
        "approval:read", "approval:act", "payment:manage", "supplement:manage",
        "counterparty:manage", "template:manage", "group:manage", "tag:manage",
    ],
    "business": [
        "dashboard:read", "notification:read",
        "contract:read", "contract:create", "contract:external",
        "contract:signed_entry", "contract:import", "contract:export",
        "contract:update", "contract:submit", "contract:sign",
        "contract:renew", "contract:grant", "contract_file:manage",
        "approval:read", "approval:act", "payment:manage", "supplement:manage",
    ],
    "approver": [
        "dashboard:read", "notification:read",
        "contract:read", "contract:export", "approval:read", "approval:act",
    ],
    "viewer": [
        "dashboard:read", "notification:read",
        "contract:read", "contract:export", "approval:read",
    ],
}

ROLE_LABELS = {code: meta[0] for code, meta in BUILTIN_ROLE_META.items()}

_ROLE_TABLE_COLUMNS = (
    ("name", "TEXT NOT NULL DEFAULT ''"),
    ("description", "TEXT"),
    ("is_builtin", "INTEGER NOT NULL DEFAULT 0"),
    ("is_active", "INTEGER NOT NULL DEFAULT 1"),
    ("sort_order", "INTEGER NOT NULL DEFAULT 0"),
    ("created_at", "TEXT"),
)


def parse_role_codes(raw):
    """Normalise a stored JSON / list / string into unique role codes."""
    if raw is None:
        return []
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return []
        try:
            raw = json.loads(text)
        except (TypeError, ValueError):
            raw = [entry.strip() for entry in text.split(",")]
    if isinstance(raw, dict):
        raw = [raw] if raw else []
    if not isinstance(raw, (list, tuple)):
        return []
    codes = []
    for entry in raw:
        if isinstance(entry, dict):
            entry = entry.get("value") or entry.get("code") or entry.get("role")
        code = str(entry or "").strip()
        if code and code not in codes:
            codes.append(code)
    return codes


def roles_for_user(user):
    """All role codes held by a user row/dict (multi-role first, legacy fallback)."""
    if user is None:
        return []
    keys = user.keys() if hasattr(user, "keys") else []
    codes = parse_role_codes(user["roles"] if "roles" in keys else None)
    primary = (user["role"] if "role" in keys else None) or ""
    primary = str(primary).strip()
    if primary and primary not in codes:
        codes.insert(0, primary)
    return codes


def role_row(db, code):
    code = (code or "").strip()
    if not code:
        return None
    return db.execute(
        "SELECT * FROM role_permission WHERE role = ?", (code,)
    ).fetchone()


def role_label(db, code):
    row = role_row(db, code)
    if row is not None and (row["name"] or "").strip():
        return (row["name"] or "").strip()
    return ROLE_LABELS.get(code, code)


def role_labels_map(db):
    labels = {}
    for row in db.execute(
        "SELECT role, name FROM role_permission ORDER BY sort_order, role"
    ).fetchall():
        labels[row["role"]] = (row["name"] or "").strip() or ROLE_LABELS.get(
            row["role"], row["role"]
        )
    return labels


def list_role_rows(db, include_inactive=True):
    from .authz import role_match_sql

    where = "" if include_inactive else "WHERE r.is_active = 1"
    match = role_match_sql("u", value_sql="r.role")
    return db.execute(
        f"""SELECT r.*,
                   (SELECT COUNT(*) FROM user u
                     WHERE {match}) AS user_count
              FROM role_permission r
              {where}
             ORDER BY r.sort_order, r.role"""
    ).fetchall()


def role_options(db, include_inactive=False):
    from .permission_catalog import normalize_rules

    items = []
    for row in list_role_rows(db, include_inactive=include_inactive):
        keys = normalize_rules(row["permissions"])
        items.append({
            "value": row["role"],
            "label": (row["name"] or "").strip() or ROLE_LABELS.get(row["role"], row["role"]),
            "name": (row["name"] or "").strip(),
            "description": row["description"] or "",
            "is_builtin": bool(row["is_builtin"]),
            "is_active": bool(row["is_active"]),
            "sort_order": row["sort_order"],
            "permissions": keys,
            "permission_count": len(keys),
        })
    return items


def roles_baseline_keys(db, roles):
    """Union of functional keys across active role packs (admin = all keys)."""
    from .permission_catalog import (
        ALL_KEYS, PERMISSIONS, expand_permission_keys, normalize_rules,
    )

    codes = parse_role_codes(roles)
    keys = set()
    for code in codes:
        if code == "admin":
            return set(ALL_KEYS)
        row = role_row(db, code)
        if row is None or not row["is_active"]:
            continue
        keys.update(normalize_rules(row["permissions"]))
    expanded = expand_permission_keys(keys)
    return {key for key in expanded if key in PERMISSIONS}


def role_rule_errors(raw):
    """Validate a role pack: known functional keys, positive-only rules."""
    from .permission_catalog import rule_validation_errors

    return rule_validation_errors(raw)


def role_code_errors(code, name, editing=False):
    errors = []
    if not editing and not ROLE_CODE_RE.match((code or "").strip()):
        errors.append("角色标识需以小写字母开头，仅含小写字母、数字、下划线，长度 2-30 位。")
    if not (name or "").strip():
        errors.append("角色名称不能为空。")
    elif len((name or "").strip()) > 30:
        errors.append("角色名称不能超过 30 个字。")
    return errors


def migrate_roles(conn, now):
    """Idempotent schema additions + legacy data backfill for role packs."""
    cols = {row[1] for row in conn.execute("PRAGMA table_info(role_permission)")}
    if not cols:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS role_permission (
                 role TEXT PRIMARY KEY,
                 name TEXT NOT NULL DEFAULT '',
                 description TEXT,
                 permissions TEXT NOT NULL DEFAULT '[]',
                 is_builtin INTEGER NOT NULL DEFAULT 0,
                 is_active INTEGER NOT NULL DEFAULT 1,
                 sort_order INTEGER NOT NULL DEFAULT 0,
                 created_at TEXT,
                 updated_at TEXT
               )"""
        )
        cols = {row[1] for row in conn.execute("PRAGMA table_info(role_permission)")}
    for column, ddl in _ROLE_TABLE_COLUMNS:
        if column not in cols:
            conn.execute(f"ALTER TABLE role_permission ADD COLUMN {column} {ddl}")

    for code, (name, description, order) in BUILTIN_ROLE_META.items():
        conn.execute(
            """INSERT OR IGNORE INTO role_permission
                 (role, name, description, permissions, is_builtin, is_active,
                  sort_order, created_at, updated_at)
               VALUES (?, ?, ?, '[]', 1, 1, ?, ?, ?)""",
            (code, name, description, order, now, now),
        )
        conn.execute(
            """UPDATE role_permission
                  SET name = CASE WHEN name IS NULL OR name = '' THEN ? ELSE name END,
                      description = CASE WHEN description IS NULL OR description = ''
                                         THEN ? ELSE description END,
                      is_builtin = 1,
                      sort_order = CASE WHEN sort_order IS NULL OR sort_order = 0
                                        THEN ? ELSE sort_order END
                WHERE role = ?""",
            (name, description, order, code),
        )
    conn.execute("UPDATE role_permission SET is_active = 1 WHERE role = 'admin'")

    user_cols = {row[1] for row in conn.execute("PRAGMA table_info(user)")}
    if "roles" not in user_cols:
        conn.execute(
            "ALTER TABLE user ADD COLUMN roles TEXT NOT NULL DEFAULT '[]'"
        )
    rows = conn.execute(
        "SELECT id, role, roles FROM user"
    ).fetchall()
    for row in rows:
        codes = parse_role_codes(row["roles"])
        primary = (row["role"] or "").strip()
        if primary and primary not in codes:
            codes.insert(0, primary)
        if not codes:
            continue
        stored = json.dumps(codes, ensure_ascii=False)
        if row["roles"] != stored:
            conn.execute(
                "UPDATE user SET roles = ? WHERE id = ?", (stored, row["id"])
            )
