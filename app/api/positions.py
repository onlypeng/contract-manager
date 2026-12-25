"""Position (岗位) master data: organizational attribute + data-scope policy."""
from ..authz import (
    DATA_SCOPE_LEVELS, POSITION_SCOPE_LABELS, is_admin,
    normalize_position_scope,
)
from ..data_scope import SCOPE_LEVELS, policy_for_subject, set_policy
from ..db import get_db
from ..org_hierarchy import department_ancestor_ids
from ..permission_catalog import (
    ORG_READ_PERMS, invalidate_permission_cache, user_permission_context,
)
from ..utils import log_action, now_str
from ._helpers import (
    api_bp, api_login_required, api_permission_required, as_list, body, fail,
    ok, resolve_user,
)


def _scope_ceiling_error(db, caller, data_scope):
    if not data_scope or is_admin(caller):
        return None
    caller_scope = user_permission_context(db, caller).data_scope
    if DATA_SCOPE_LEVELS.get(data_scope, 0) > DATA_SCOPE_LEVELS.get(caller_scope, 0):
        return "不能设置超出自身范围的数据范围。"
    return None


def _validate(db, payload, position_id=None):
    from ..validators import validate_fields

    errors = []
    validate_fields(payload, errors=errors, limits={"name": 50}, labels={
        "name": "岗位名称", "code": "岗位编码", "description": "岗位说明",
        "sort_order": "排序号",
    })
    name = (payload.get("name") or "").strip()
    code = (payload.get("code") or "").strip() or None
    raw_department = payload.get("department_id")
    try:
        department_id = (
            int(raw_department)
            if raw_department not in (None, "", "null", 0, "0")
            else None
        )
    except (TypeError, ValueError):
        department_id = None

    # 归属类型：部门通用 / 部门独有 / 独立于部门。
    # 兼容旧客户端：未传 scope 时，带部门视为「部门独有」，否则「部门通用」。
    raw_scope = (payload.get("scope") or "").strip()
    if raw_scope and raw_scope not in POSITION_SCOPE_LABELS:
        errors.append("职位归属类型无效，请选择部门通用 / 部门独有 / 独立于部门。")
        raw_scope = ""
    scope = normalize_position_scope(
        {"scope": raw_scope, "department_id": department_id}
    )
    if scope == "department":
        if not department_id:
            errors.append("部门独有职位必须选择所属部门。")
        elif not db.execute(
            "SELECT 1 FROM department WHERE id = ?", (department_id,)
        ).fetchone():
            errors.append("所属部门不存在。")
            department_id = None
    else:
        # 部门通用 / 独立于部门的职位不绑定具体部门。
        department_id = None

    if not name:
        errors.append("岗位名称不能为空。")
    elif db.execute(
        "SELECT 1 FROM position WHERE name = ? AND id IS NOT ?", (name, position_id)
    ).fetchone():
        errors.append("岗位名称已存在，请换一个名称。")
    if code and db.execute(
        "SELECT 1 FROM position WHERE code = ? AND id IS NOT ?", (code, position_id)
    ).fetchone():
        errors.append("岗位编码已存在，请换一个编码。")
    if payload.get("permissions"):
        errors.append("职位不再配置功能权限，请通过角色包授予；数据范围请使用 data_scope。")
    raw_data_scope = payload.get("data_scope")
    data_scope = None
    if raw_data_scope not in (None, ""):
        raw_data_scope = str(raw_data_scope).strip()
        if raw_data_scope not in SCOPE_LEVELS:
            errors.append("数据范围参数无效。")
        else:
            data_scope = raw_data_scope
    return errors, name, code, department_id, scope, data_scope


@api_bp.get("/positions")
@api_permission_required(*ORG_READ_PERMS)
def list_positions():
    db = get_db()
    user = resolve_user()
    rows = db.execute(
        """SELECT p.*, d.name AS department_name,
                  (SELECT COUNT(*) FROM user u WHERE u.position_id = p.id) AS user_count
             FROM position p
             LEFT JOIN department d ON d.id = p.department_id
            ORDER BY p.is_active DESC, p.sort_order, p.name"""
    ).fetchall()
    items = []
    for row in rows:
        item = dict(row)
        item["permissions"] = []
        item["data_scope"] = policy_for_subject(db, "position", row["id"])
        item["scope"] = normalize_position_scope(item)
        item["scope_label"] = POSITION_SCOPE_LABELS[item["scope"]]
        item["is_active"] = bool(item["is_active"])
        items.append(item)
    from ..permission_catalog import user_permission_keys
    perm_keys = user_permission_keys(db, user)
    can_manage = "position:manage" in perm_keys
    can_view_rules = can_manage or "position:read" in perm_keys
    return ok({"items": items, "can_manage": can_manage}) if can_view_rules else ok({
        "items": [{k: v for k, v in item.items() if k != "permissions"} for item in items],
        "can_manage": can_manage,
    })


@api_bp.post("/positions")
@api_permission_required("position:manage")
def create_position():
    db = get_db()
    caller = resolve_user()
    payload = body()
    errors, name, code, department_id, scope, data_scope = _validate(db, payload)
    if errors:
        return fail("提交的信息有误。", 422, errors)
    scope_error = _scope_ceiling_error(db, caller, data_scope)
    if scope_error:
        return fail(scope_error, 403)
    now = now_str()
    cursor = db.execute(
        """INSERT INTO position
             (name, code, department_id, scope, description, permissions,
              is_active, sort_order, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, '[]', ?, ?, ?, ?)""",
        (
            name, code, department_id, scope,
            (payload.get("description") or "").strip() or None,
            1 if payload.get("is_active", True) else 0,
            int(payload.get("sort_order") or 0), now, now,
        ),
    )
    if data_scope:
        set_policy(db, "position", cursor.lastrowid, data_scope)
    db.commit()
    invalidate_permission_cache()
    log_action("position", "create", object_id=cursor.lastrowid,
               detail=f"新建岗位 {name}")
    return ok({"id": cursor.lastrowid}, message=f"岗位「{name}」已创建。")


@api_bp.put("/positions/<int:position_id>")
@api_permission_required("position:manage")
def update_position(position_id):
    db = get_db()
    caller = resolve_user()
    position = db.execute(
        "SELECT * FROM position WHERE id = ?", (position_id,)
    ).fetchone()
    if position is None:
        return fail("岗位不存在。", 404)
    if (not is_admin(caller)
            and caller["position_id"] == position_id):
        return fail("不能修改本人所属岗位，请联系管理员。", 403)
    payload = body()
    errors, name, code, department_id, scope, data_scope = _validate(
        db, payload, position_id
    )
    if errors:
        return fail("提交的信息有误。", 422, errors)
    scope_error = _scope_ceiling_error(db, caller, data_scope)
    if scope_error:
        return fail(scope_error, 403)
    if scope == "department" and department_id:
        users = db.execute(
            "SELECT id, department_id FROM user WHERE position_id = ?",
            (position_id,),
        ).fetchall()
        mismatched = sum(
            1 for row in users
            if not row["department_id"]
            or department_id not in department_ancestor_ids(db, row["department_id"])
        )
        if mismatched:
            owner = db.execute(
                "SELECT name FROM department WHERE id = ?", (department_id,)
            ).fetchone()
            owner_name = owner["name"] if owner else "目标部门"
            return fail(
                f"该岗位下仍有 {mismatched} 名用户不在「{owner_name}」及其下级部门，"
                "请先调整用户部门或岗位后再变更所属部门。",
                422,
            )
    db.execute(
        """UPDATE position SET name = ?, code = ?, department_id = ?, scope = ?,
                description = ?, permissions = '[]', is_active = ?, sort_order = ?,
                updated_at = ?
            WHERE id = ?""",
        (
            name, code, department_id, scope,
            (payload.get("description") or "").strip() or None,
            1 if payload.get("is_active", True) else 0,
            int(payload.get("sort_order") or 0), now_str(), position_id,
        ),
    )
    if data_scope is not None:
        set_policy(db, "position", position_id, data_scope)
    db.commit()
    invalidate_permission_cache()
    log_action("position", "update", object_id=position_id,
               detail=f"编辑岗位 {position['name']} → {name}")
    return ok({"id": position_id}, message="岗位已更新。")


@api_bp.post("/positions/<int:position_id>/toggle")
@api_permission_required("position:manage")
def toggle_position(position_id):
    db = get_db()
    caller = resolve_user()
    position = db.execute(
        "SELECT id, name, is_active FROM position WHERE id = ?", (position_id,)
    ).fetchone()
    if position is None:
        return fail("岗位不存在。", 404)
    if (not is_admin(caller)
            and caller["position_id"] == position_id):
        return fail("不能停用或启用本人所属岗位，请联系管理员。", 403)
    new_value = 0 if position["is_active"] else 1
    db.execute(
        "UPDATE position SET is_active = ?, updated_at = ? WHERE id = ?",
        (new_value, now_str(), position_id),
    )
    db.commit()
    invalidate_permission_cache()
    log_action("position", "toggle", object_id=position_id,
               detail=f"岗位 {position['name']} 设为{'启用' if new_value else '停用'}")
    return ok({"is_active": bool(new_value)},
              message=f"岗位「{position['name']}」已{'启用' if new_value else '停用'}。")


@api_bp.delete("/positions/<int:position_id>")
@api_permission_required("position:manage")
def delete_position(position_id):
    db = get_db()
    caller = resolve_user()
    position = db.execute(
        "SELECT * FROM position WHERE id = ?", (position_id,)
    ).fetchone()
    if position is None:
        return fail("岗位不存在。", 404)
    if (not is_admin(caller)
            and caller["position_id"] == position_id):
        return fail("不能删除本人所属岗位，请联系管理员。", 403)
    count = db.execute(
        "SELECT COUNT(*) AS c FROM user WHERE position_id = ?", (position_id,)
    ).fetchone()["c"]
    if count:
        return fail(
            f"岗位「{position['name']}」仍被 {count} 个用户使用，请先调整用户岗位再删除。",
            422,
        )
    # Remove contract-level grants attached to this position so no orphan
    # authorization rows remain (users of the position are already prevented
    # above when still assigned).
    grants = db.execute(
        "SELECT COUNT(*) AS c FROM contract_manager WHERE position_id = ?",
        (position_id,),
    ).fetchone()["c"]
    if grants:
        db.execute(
            "DELETE FROM contract_manager WHERE position_id = ?", (position_id,)
        )
    db.execute(
        "DELETE FROM data_scope_policy WHERE subject_type = 'position' AND subject_id = ?",
        (position_id,),
    )
    db.execute("DELETE FROM position WHERE id = ?", (position_id,))
    db.commit()
    invalidate_permission_cache()
    log_action("position", "delete", object_id=position_id,
               detail=f"删除岗位 {position['name']}"
                      + (f"，同时移除 {grants} 条合同授权" if grants else ""))
    return ok({"removed_grants": grants},
              message=f"岗位「{position['name']}」已删除"
                      + (f"，并移除 {grants} 条合同授权" if grants else "") + "。")
