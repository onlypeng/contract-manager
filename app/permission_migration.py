"""One-time migration from the legacy four-layer rules to the v2 model.

Runtime now resolves only:

1. role packs (functional permissions, positive-only, implication closure);
2. data-scope policies (``data_scope_policy`` table);
3. contract ACL / approval tasks.

This migration preserves existing effective capabilities as far as possible
without keeping the old resolver:

* legacy ``data_scope_*`` keys found on roles / department chain / position /
  personal rules are materialised into one user-level scope policy per user;
* role packs are rewritten to ``resource:action`` keys (admin stays wildcard);
* legacy positive functional keys on positions / departments / personal rules
  are materialised into ordinary role packs assigned to the affected users;
* deny rules (``!key``) cannot be represented and are reported only by the
  legacy columns left untouched for audit.
"""
import json

from .authz import DATA_SCOPE_LEVELS, data_scope_from_keys
from .data_scope import ensure_schema as ensure_scope_schema, legacy_scope_key_level
from .permission_catalog import PERMISSIONS
from .roles import BUILTIN_ROLE_DEFAULTS, parse_role_codes

MARKER_TABLE = "permission_model_migration"

# Old key -> new key map, used only by the one-time data migration.
LEGACY_KEY_MAP = {
    "menu_dashboard": "dashboard:read",
    "menu_contracts": "contract:read",
    "menu_signed_contracts": "contract:read",
    "menu_approvals": "approval:read",
    "menu_notifications": "notification:read",
    "menu_groups": "group:read",
    "menu_group_summary": "group:read",
    "menu_contract_tags": "tag:read",
    "menu_counterparties": "counterparty:read",
    "menu_templates": "template:read",
    "menu_template_guide": "template:read",
    "menu_users": "user:read",
    "menu_departments": "department:read",
    "menu_positions": "position:read",
    "menu_flows": "flow:read",
    "menu_dictionaries": "dictionary:read",
    "menu_company": "company:read",
    "menu_email": "email:read",
    "menu_logs": "logs:read",
    "menu_system_upgrade": "system:upgrade",
    "contract_create": "contract:create",
    "contract_external": "contract:external",
    "contract_signed_entry": "contract:signed_entry",
    "contract_import": "contract:import",
    "contract_export": "contract:export",
    "contract_edit": "contract:update",
    "contract_submit": "contract:submit",
    "contract_sign": "contract:sign",
    "contract_renew": "contract:renew",
    "contract_archive": "contract:archive",
    "contract_terminate": "contract:terminate",
    "contract_delete": "contract:delete",
    "contract_manage_files": "contract_file:manage",
    "contract_grant": "contract:grant",
    "contract_manage_all": "contract:manage_all",
    "contract_approve": "approval:act",
    "payment_manage": "payment:manage",
    "supplement_manage": "supplement:manage",
    "group_manage": "group:manage",
    "tag_manage": "tag:manage",
    "counterparty_manage": "counterparty:manage",
    "template_manage": "template:manage",
    "dict_manage": "dictionary:manage",
    "flow_manage": "flow:manage",
    "user_manage": "user:manage",
    "department_manage": "department:manage",
    "position_manage": "position:manage",
    "role_manage": "role:manage",
    "company_manage": "company:manage",
    "email_manage": "email:manage",
    "logs_view": "logs:read",
    "system_upgrade": "system:upgrade",
}


def _migrate_rule_keys(raw):
    """Map stored legacy keys to new catalog keys (positive only)."""
    from .permission_catalog import expand_permission_keys

    out = []
    for entry in _raw_list(raw):
        if entry.startswith("!"):
            continue
        mapped = LEGACY_KEY_MAP.get(entry, entry)
        if mapped not in PERMISSIONS:
            continue
        for key in sorted(expand_permission_keys([mapped])):
            if key in PERMISSIONS and key not in out:
                out.append(key)
    return out


def _raw_list(raw):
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


def _scope_level(raw):
    entries = [e for e in _raw_list(raw) if not e.startswith("!")]
    scope_keys = [mapped for mapped in (legacy_scope_key_level(e) for e in entries) if mapped]
    return data_scope_from_keys(scope_keys)


def _max_level(a, b):
    return a if DATA_SCOPE_LEVELS.get(a, 0) >= DATA_SCOPE_LEVELS.get(b, 0) else b


def _department_ancestors(conn):
    """``{department_id: [ancestor ids root..self]}`` for every department."""
    rows = conn.execute("SELECT id, parent_id FROM department").fetchall()
    parent = {row["id"]: row["parent_id"] for row in rows}
    chains = {}
    for dept_id in parent:
        chain = []
        seen = set()
        current = dept_id
        while current and current not in seen:
            chain.append(current)
            seen.add(current)
            current = parent.get(current)
        chains[dept_id] = list(reversed(chain))
    return chains


def _ensure_role(conn, code, name, description, keys, now):
    stored = json.dumps(list(keys), ensure_ascii=False)
    row = conn.execute(
        "SELECT role FROM role_permission WHERE role = ?", (code,)
    ).fetchone()
    if row is None:
        conn.execute(
            """INSERT INTO role_permission
                 (role, name, description, permissions, is_builtin, is_active,
                  sort_order, created_at, updated_at)
               VALUES (?, ?, ?, ?, 0, 1, 90, ?, ?)""",
            (code, name, description, stored, now, now),
        )
    else:
        conn.execute(
            "UPDATE role_permission SET permissions = ?, updated_at = ? WHERE role = ?",
            (stored, now, code),
        )


def _add_roles_to_user(conn, user_id, roles, extra_codes):
    existing = parse_role_codes(roles)
    changed = False
    for code in extra_codes:
        if code and code not in existing:
            existing.append(code)
            changed = True
    if changed:
        conn.execute(
            "UPDATE user SET roles = ? WHERE id = ?",
            (json.dumps(existing, ensure_ascii=False), user_id),
        )


def _migrate_role_packs(conn, now):
    rows = conn.execute(
        "SELECT role, permissions FROM role_permission"
    ).fetchall()
    for row in rows:
        raw = row["permissions"]
        if row["role"] == "admin":
            conn.execute(
                "UPDATE role_permission SET permissions = '[]', updated_at = ? "
                "WHERE role = ?",
                (now, "admin"),
            )
            continue
        migrated = _migrate_rule_keys(raw)
        stored = json.dumps(migrated, ensure_ascii=False)
        if stored != raw:
            conn.execute(
                "UPDATE role_permission SET permissions = ?, updated_at = ? "
                "WHERE role = ?",
                (stored, now, row["role"]),
            )


def _migrate_user_scopes(conn):
    chains = _department_ancestors(conn)
    users = conn.execute("SELECT * FROM user").fetchall()
    for user in users:
        if not user["is_active"]:
            continue
        if "admin" in parse_role_codes(
            [user["role"]] + parse_role_codes(user["roles"])
        ):
            continue
        level = "self"
        for code in set(parse_role_codes(user["roles"]) + ([user["role"]] if user["role"] else [])):
            row = conn.execute(
                "SELECT permissions FROM role_permission WHERE role = ?", (code,)
            ).fetchone()
            if row:
                level = _max_level(level, _scope_level(row["permissions"]))
        dept_id = user["department_id"]
        for ancestor_id in chains.get(dept_id, []):
            dept = conn.execute(
                "SELECT permissions FROM department WHERE id = ?", (ancestor_id,)
            ).fetchone()
            if dept:
                level = _max_level(level, _scope_level(dept["permissions"]))
        if user["position_id"]:
            pos = conn.execute(
                "SELECT permissions FROM position WHERE id = ?", (user["position_id"],)
            ).fetchone()
            if pos:
                level = _max_level(level, _scope_level(pos["permissions"]))
        level = _max_level(level, _scope_level(user["permissions"] if "permissions" in user.keys() else None))
        if level != "self":
            conn.execute(
                """INSERT INTO data_scope_policy
                     (resource_type, subject_type, subject_id, scope_level, created_at, updated_at)
                   VALUES ('contract', 'user', ?, ?, datetime('now'), datetime('now'))
                   ON CONFLICT(resource_type, subject_type, subject_id)
                   DO UPDATE SET scope_level = excluded.scope_level,
                                 updated_at = excluded.updated_at""",
                (user["id"], level),
            )


def _migrate_legacy_rules(conn, now):
    """Materialise legacy functional rules into ordinary role packs."""
    def functional_keys(raw):
        return _migrate_rule_keys(raw)

    # Personal rules -> legacy_user_<id>.
    for user in conn.execute("SELECT id, roles, permissions FROM user").fetchall():
        keys = functional_keys(user["permissions"] if "permissions" in user.keys() else None)
        if not keys:
            continue
        code = f"legacy_user_{user['id']}"
        _ensure_role(conn, code, f"旧个人权限 #{user['id']}",
                     "由旧个人权限规则迁移，可并入角色后删除", keys, now)
        _add_roles_to_user(conn, user["id"], user["roles"], [code])

    # Position rules -> legacy_position_<id> assigned to current holders.
    for pos in conn.execute("SELECT id, name, permissions FROM position").fetchall():
        keys = functional_keys(pos["permissions"])
        if not keys:
            continue
        code = f"legacy_position_{pos['id']}"
        _ensure_role(conn, code, f"旧职位权限：{pos['name']}",
                     "由旧职位权限规则迁移，可并入角色后删除", keys, now)
        holders = conn.execute(
            "SELECT id, roles FROM user WHERE position_id = ?", (pos["id"],)
        ).fetchall()
        for user in holders:
            _add_roles_to_user(conn, user["id"], user["roles"], [code])

    # Department rules -> legacy_department_<id> assigned to dept subtree members.
    chains = _department_ancestors(conn)
    dept_roles = {}
    for dept in conn.execute("SELECT id, name, permissions FROM department").fetchall():
        keys = functional_keys(dept["permissions"])
        if not keys:
            continue
        code = f"legacy_department_{dept['id']}"
        _ensure_role(conn, code, f"旧部门权限：{dept['name']}",
                     "由旧部门权限规则迁移，可并入角色后删除", keys, now)
        dept_roles[dept["id"]] = code
    if dept_roles:
        for user in conn.execute(
            "SELECT id, roles, department_id FROM user WHERE is_active = 1"
        ).fetchall():
            codes = [
                dept_roles[ancestor_id]
                for ancestor_id in chains.get(user["department_id"], [])
                if ancestor_id in dept_roles
            ]
            if codes:
                _add_roles_to_user(conn, user["id"], user["roles"], codes)


def _seed_builtin_roles(conn, now):
    for code, keys in BUILTIN_ROLE_DEFAULTS.items():
        row = conn.execute(
            "SELECT permissions FROM role_permission WHERE role = ?", (code,)
        ).fetchone()
        if row is None:
            continue
        existing = _raw_list(row["permissions"])
        # Built-in baselines grow with new catalog keys; append missing ones
        # without removing any extra permissions configured by administrators.
        merged = list(dict.fromkeys(list(existing) + list(keys)))
        if merged != existing:
            conn.execute(
                "UPDATE role_permission SET permissions = ?, updated_at = ? WHERE role = ?",
                (json.dumps(merged, ensure_ascii=False), now, code),
            )


def _migrate_system_admin_holders(conn, now):
    """Give legacy SYS_ADMIN position holders the ``system_admin`` role.

    Older databases expressed system-maintenance permissions on the built-in
    「系统管理员」 position.  The main migration clears that position's
    functional keys (positions no longer carry permissions), so the role pack
    must be assigned to non-admin holders explicitly.
    """
    pos = conn.execute(
        "SELECT id FROM position WHERE code = 'SYS_ADMIN' OR name = '系统管理员' "
        "ORDER BY id LIMIT 1"
    ).fetchone()
    if pos is None:
        return
    holders = conn.execute(
        "SELECT id, role, roles FROM user WHERE position_id = ? AND is_active = 1",
        (pos["id"],),
    ).fetchall()
    for user in holders:
        existing = parse_role_codes(user["roles"])
        primary = (user["role"] or "").strip()
        all_roles = set(existing + ([primary] if primary else []))
        if "admin" in all_roles or "system_admin" in all_roles:
            continue
        existing.append("system_admin")
        conn.execute(
            "UPDATE user SET roles = ? WHERE id = ?",
            (json.dumps(existing, ensure_ascii=False), user["id"]),
        )


def migrate_permission_model(conn, now):
    ensure_scope_schema(conn)
    conn.execute(
        f"""CREATE TABLE IF NOT EXISTS {MARKER_TABLE} (
              id INTEGER PRIMARY KEY CHECK (id = 1),
              migrated_at TEXT
            )"""
    )
    if not conn.execute(f"SELECT 1 FROM {MARKER_TABLE} WHERE id = 1").fetchone():
        _migrate_user_scopes(conn)
        _migrate_role_packs(conn, now)
        _migrate_legacy_rules(conn, now)
        _seed_builtin_roles(conn, now)
        conn.execute(
            f"INSERT INTO {MARKER_TABLE} (id, migrated_at) VALUES (1, ?)", (now,)
        )
    # Follow-up data fix (idempotent, one-time): legacy SYS_ADMIN holders.
    fix_table = f"{MARKER_TABLE}_fix1"
    conn.execute(
        f"""CREATE TABLE IF NOT EXISTS {fix_table} (
              id INTEGER PRIMARY KEY CHECK (id = 1),
              migrated_at TEXT
            )"""
    )
    if not conn.execute(f"SELECT 1 FROM {fix_table} WHERE id = 1").fetchone():
        _migrate_system_admin_holders(conn, now)
        conn.execute(
            f"INSERT INTO {fix_table} (id, migrated_at) VALUES (1, ?)", (now,)
        )
