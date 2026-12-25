"""Role permission pack administration.

Roles are positive-only permission packs stored in ``role_permission``.
Users may hold several roles; the effective baseline is the union of all
active packs, then department / position / personal rules can add or deny.
"""
from ..authz import is_admin, role_match_sql
from ..db import get_db
from ..permission_catalog import (
    forbidden_entries, invalidate_permission_cache, normalize_rules,
    serialize_rules, user_permission_keys,
)
from ..roles import (
    BUILTIN_ROLE_CODES, list_role_rows, role_code_errors, role_row,
    role_rule_errors,
)
from ..utils import log_action, now_str
from ._helpers import (
    api_bp, api_permission_required, body, fail, ok, resolve_user,
)


def _role_payload(row):
    perms = normalize_rules(row["permissions"])
    return {
        "role": row["role"],
        "value": row["role"],
        "name": (row["name"] or "").strip() or row["role"],
        "label": (row["name"] or "").strip() or row["role"],
        "description": row["description"] or "",
        "permissions": perms,
        "permission_count": len(perms),
        "is_builtin": bool(row["is_builtin"]),
        "is_active": bool(row["is_active"]),
        "sort_order": row["sort_order"] or 0,
        "user_count": row["user_count"] if "user_count" in row.keys() else 0,
    }


def _role_escalation_error(db, caller, target_row, permissions,
                           creating=False, code=""):
    """Non-admin managers may only hand out keys they already hold."""
    if is_admin(caller):
        return None
    if code == "admin" or (target_row is not None and target_row["role"] == "admin"):
        return "只有管理员可以维护管理员角色。"
    caller_keys = user_permission_keys(db, caller)
    if target_row is not None:
        existing = normalize_rules(target_row["permissions"])
        if forbidden_entries(caller_keys, existing):
            return "不能修改权限高于自己的角色。"
    if forbidden_entries(caller_keys, normalize_rules(permissions)):
        return "不能授予超出自身权限范围的权限。"
    return None


def _int_or_zero(value):
    try:
        return int(value) if value not in (None, "", "null") else 0
    except (TypeError, ValueError):
        return 0


@api_bp.get("/admin/roles")
@api_permission_required("role:manage", "user:manage", "user:read")
def list_roles():
    db = get_db()
    rows = list_role_rows(db, include_inactive=True)
    return ok({
        "items": [_role_payload(row) for row in rows],
        "total": len(rows),
    })


@api_bp.post("/admin/roles")
@api_permission_required("role:manage")
def create_role():
    db = get_db()
    caller = resolve_user()
    payload = body() or {}
    code = (payload.get("role") or payload.get("code") or "").strip().lower()
    name = (payload.get("name") or "").strip()
    description = (payload.get("description") or "").strip() or None
    raw_permissions = payload.get("permissions") or []
    errors = role_code_errors(code, name, editing=False)
    errors.extend(role_rule_errors(raw_permissions))
    if code and role_row(db, code) is not None:
        errors.append("角色标识已存在。")
    if errors:
        return fail("提交的信息有误。", 422, errors)
    escalation = _role_escalation_error(
        db, caller, None, raw_permissions, creating=True, code=code
    )
    if escalation:
        return fail(escalation, 403)
    now = now_str()
    db.execute(
        """INSERT INTO role_permission
             (role, name, description, permissions, is_builtin, is_active,
              sort_order, created_at, updated_at)
           VALUES (?, ?, ?, ?, 0, ?, ?, ?, ?)""",
        (code, name, description, serialize_rules(raw_permissions),
         1 if payload.get("is_active", True) else 0,
         _int_or_zero(payload.get("sort_order")), now, now),
    )
    db.commit()
    invalidate_permission_cache()
    log_action("role", "create", detail=f"新建角色权限包 {code}（{name}）")
    return ok({"role": code}, message=f"角色「{name}」已创建。")


@api_bp.put("/admin/roles/<code>")
@api_permission_required("role:manage")
def update_role(code):
    db = get_db()
    caller = resolve_user()
    row = role_row(db, code)
    if row is None:
        return fail("角色不存在。", 404)
    payload = body() or {}
    name = (payload.get("name") if "name" in payload else row["name"] or "").strip()
    description = (
        (payload.get("description") or "").strip()
        if "description" in payload else (row["description"] or "")
    ) or None
    raw_permissions = (
        payload.get("permissions") if "permissions" in payload
        else normalize_rules(row["permissions"])
    )
    errors = role_code_errors(code, name, editing=True)
    errors.extend(role_rule_errors(raw_permissions))
    if row["role"] == "admin" and payload.get("is_active") is False:
        errors.append("内置管理员角色不能停用。")
    if errors:
        return fail("提交的信息有误。", 422, errors)
    escalation = _role_escalation_error(db, caller, row, raw_permissions)
    if escalation:
        return fail(escalation, 403)
    permissions = serialize_rules(
        [entry for entry in normalize_rules(raw_permissions)
         if not entry.startswith("!")]
        if row["role"] == "admin" else raw_permissions
    )
    if row["role"] == "admin":
        permissions = "[]"
    is_active = 1 if row["role"] == "admin" else (
        1 if payload.get("is_active", row["is_active"]) else 0
    )
    sort_order = (
        _int_or_zero(payload.get("sort_order"))
        if "sort_order" in payload else (row["sort_order"] or 0)
    )
    db.execute(
        """UPDATE role_permission
              SET name = ?, description = ?, permissions = ?, is_active = ?,
                  sort_order = ?, updated_at = ?
            WHERE role = ?""",
        (name, description, permissions, is_active, sort_order, now_str(), code),
    )
    db.commit()
    invalidate_permission_cache()
    log_action("role", "update", object_id=code,
               detail=f"编辑角色权限包 {code}（{name}），状态"
                      f"{'启用' if is_active else '停用'}")
    return ok({"role": code}, message=f"角色「{name}」已更新。")


@api_bp.delete("/admin/roles/<code>")
@api_permission_required("role:manage")
def delete_role(code):
    db = get_db()
    caller = resolve_user()
    row = role_row(db, code)
    if row is None:
        return fail("角色不存在。", 404)
    if row["is_builtin"] or code in BUILTIN_ROLE_CODES:
        return fail("内置角色不可删除，可停用或调整其权限包。", 409)
    escalation = _role_escalation_error(db, caller, row, [])
    if escalation:
        return fail(escalation, 403)
    count = db.execute(
        f"SELECT COUNT(*) AS c FROM user u WHERE {role_match_sql('u')}",
        (code, code),
    ).fetchone()["c"]
    if count:
        return fail(
            f"仍有 {count} 名用户使用角色「{row['name'] or code}」，请先调整用户角色再删除。",
            409,
        )
    db.execute("DELETE FROM role_permission WHERE role = ?", (code,))
    db.commit()
    invalidate_permission_cache()
    log_action("role", "delete", object_id=code,
               detail=f"删除角色权限包 {code}（{row['name'] or code}）")
    return ok({"deleted": code}, message="角色已删除。")


@api_bp.get("/admin/roles/options")
@api_permission_required("role:manage", "user:manage", "user:read")
def role_choice_options():
    """Active role packs for user / approval-flow selectors."""
    from ..roles import role_options

    db = get_db()
    options = role_options(db, include_inactive=False)
    return ok({
        "items": options,
        "roles": [{"value": row["value"], "label": row["label"]} for row in options],
    })
