"""Department master data with hierarchy, managers and safe deletion."""
from ..authz import DATA_SCOPE_LEVELS, is_admin
from ..data_scope import SCOPE_LEVELS, policy_for_subject, set_policy
from ..db import get_db
from ..departments import _descendant_ids, _references, department_choices
from ..org_hierarchy import department_ancestor_ids
from ..permission_catalog import (
    ORG_READ_PERMS, invalidate_permission_cache, user_permission_context,
    user_permission_keys,
)
from ..utils import log_action, now_str
from ._helpers import (
    api_bp, api_login_required, api_permission_required, as_list, body, fail, ok,
    resolve_user,
)


def _caller_department_chain_contains(db, caller, department_id):
    """True when ``department_id`` is the caller's own department or an ancestor."""
    if is_admin(caller):
        return False
    caller_dept = caller["department_id"] if "department_id" in caller.keys() else None
    if not caller_dept:
        return False
    return department_id in department_ancestor_ids(db, caller_dept)


def _int(value):
    try:
        return int(value) if value not in (None, "", "null") else None
    except (TypeError, ValueError):
        return None


def _form(payload):
    return {
        "name": (payload.get("name") or "").strip(),
        "code": (payload.get("code") or "").strip() or None,
        "parent_id": _int(payload.get("parent_id")),
        "manager_id": _int(payload.get("manager_id")),
        "description": (payload.get("description") or "").strip() or None,
        "is_active": 1 if payload.get("is_active", True) else 0,
        "sort_order": _int(payload.get("sort_order")) or 0,
        "data_scope": (
            str(payload.get("data_scope")).strip()
            if "data_scope" in payload and payload.get("data_scope") not in (None, "")
            else None
        ),
    }


def _validate(db, form, department_id=None):
    from ..validators import validate_fields

    errors = []
    validate_fields(form, errors=errors, limits={"name": 50}, labels={
        "name": "部门名称", "code": "部门编码", "description": "部门说明",
        "sort_order": "排序号",
    })
    name = form["name"]
    if not name:
        errors.append("部门名称不能为空。")
    elif db.execute(
        "SELECT 1 FROM department WHERE name = ? AND id IS NOT ?",
        (name, department_id),
    ).fetchone():
        errors.append("部门名称已存在，请换一个名称。")

    if form["code"] and db.execute(
        "SELECT 1 FROM department WHERE code = ? AND id IS NOT ?",
        (form["code"], department_id),
    ).fetchone():
        errors.append("部门编码已存在，请换一个编码。")

    parent_id = form["parent_id"]
    if parent_id == department_id and department_id is not None:
        errors.append("上级部门不能是自己。")
    elif parent_id and department_id is not None and parent_id in _descendant_ids(db, department_id):
        errors.append("上级部门不能是自己的下级部门。")
    elif parent_id and not db.execute(
        "SELECT 1 FROM department WHERE id = ?", (parent_id,)
    ).fetchone():
        errors.append("上级部门不存在。")

    if form["manager_id"] and not db.execute(
        "SELECT 1 FROM user WHERE id = ? AND is_active = 1", (form["manager_id"],)
    ).fetchone():
        errors.append("部门负责人必须是启用的用户。")
    if form.get("data_scope") and form["data_scope"] not in SCOPE_LEVELS:
        errors.append("数据范围参数无效。")
    return errors


def _permission_payload_error(payload):
    if payload.get("permissions"):
        return "部门不再配置功能权限，请通过角色包授予；数据范围请使用 data_scope。"
    return None


def _scope_ceiling_error(db, caller, data_scope):
    if not data_scope or is_admin(caller):
        return None
    caller_scope = user_permission_context(db, caller).data_scope
    if DATA_SCOPE_LEVELS.get(data_scope, 0) > DATA_SCOPE_LEVELS.get(caller_scope, 0):
        return "不能设置超出自身范围的数据范围。"
    return None


@api_bp.get("/departments")
@api_permission_required(*ORG_READ_PERMS)
def list_departments():
    db = get_db()
    rows = db.execute(
        """SELECT d.*, p.name AS parent_name, u.display_name AS manager_name,
                  (SELECT COUNT(*) FROM user x WHERE x.department_id = d.id) AS user_count,
                  (SELECT COUNT(*) FROM position pos WHERE pos.department_id = d.id) AS position_count,
                  (SELECT COUNT(*) FROM contract c WHERE c.department_id = d.id) AS contract_count
             FROM department d
             LEFT JOIN department p ON p.id = d.parent_id
             LEFT JOIN user u ON u.id = d.manager_id
            ORDER BY d.sort_order, d.name"""
    ).fetchall()
    choices = department_choices(db)
    joined = {row["id"]: row for row in rows}
    perm_keys = user_permission_keys(db, resolve_user())
    can_manage = "department:manage" in perm_keys
    can_view_rules = can_manage or "department:read" in perm_keys
    items = []
    # Return rows in org-tree order (root → children) with a depth field so
    # the UI can indent the hierarchy consistently.
    for row, depth in choices:
        joined_row = joined.get(row["id"])
        if joined_row is None:
            continue
        item = dict(joined_row)
        item["permissions"] = []
        item["data_scope"] = policy_for_subject(db, "department", row["id"])
        item["depth"] = depth
        items.append(item)
    return ok({
        "items": items,
        "choices": [
            {"id": row["id"], "name": row["name"], "depth": depth,
             "label": ("　" * depth) + row["name"]}
            for row, depth in choices
        ],
        "users": as_list(db.execute(
            "SELECT id, display_name, role FROM user WHERE is_active = 1 "
            "ORDER BY display_name"
        ).fetchall()) if can_view_rules else [],
        "can_manage": can_manage,
    })


@api_bp.get("/departments/<int:department_id>")
@api_permission_required("department:manage")
def department_detail(department_id):
    db = get_db()
    dept = db.execute(
        "SELECT * FROM department WHERE id = ?", (department_id,)
    ).fetchone()
    if dept is None:
        return fail("部门不存在。", 404)
    dept_payload = dict(dept)
    dept_payload["permissions"] = []
    dept_payload["data_scope"] = policy_for_subject(db, "department", department_id)
    return ok({
        "department": dept_payload,
        "references": _references(db, department_id),
        "choices": [
            {"id": row["id"], "name": row["name"], "depth": depth,
             "label": ("　" * depth) + row["name"]}
            for row, depth in department_choices(db, exclude_id=department_id)
        ],
        "users": as_list(db.execute(
            "SELECT id, display_name, role FROM user WHERE is_active = 1 "
            "ORDER BY display_name"
        ).fetchall()),
    })


@api_bp.post("/departments")
@api_permission_required("department:manage")
def create_department():
    db = get_db()
    caller = resolve_user()
    payload = body()
    form = _form(payload)
    errors = _validate(db, form)
    perm_error = _permission_payload_error(payload)
    if perm_error:
        errors.append(perm_error)
    if errors:
        return fail("提交的信息有误。", 422, errors)
    scope_error = _scope_ceiling_error(db, caller, form.get("data_scope"))
    if scope_error:
        return fail(scope_error, 403)

    # A non-admin must not make themselves a department manager: that would
    # let them land on department_manager approval nodes and self-approve
    # their own contracts (separation-of-duties, H-2/F-04).
    if (not is_admin(caller) and form["manager_id"]
            and form["manager_id"] == caller["id"]):
        return fail("不能将本人设置为部门负责人。", 403)

    now = now_str()
    cursor = db.execute(
        """INSERT INTO department
             (name, code, parent_id, manager_id, description, permissions,
              is_active, sort_order, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (form["name"], form["code"], form["parent_id"], form["manager_id"],
         form["description"], "[]", form["is_active"],
         form["sort_order"], now, now),
    )
    if form.get("data_scope"):
        set_policy(db, "department", cursor.lastrowid, form["data_scope"])
    db.commit()
    invalidate_permission_cache()
    log_action("department", "create", object_id=cursor.lastrowid,
               detail=f"新建部门 {form['name']}")
    return ok({"id": cursor.lastrowid}, message=f"部门「{form['name']}」已创建。")


@api_bp.put("/departments/<int:department_id>")
@api_permission_required("department:manage")
def update_department(department_id):
    db = get_db()
    caller = resolve_user()
    dept = db.execute(
        "SELECT * FROM department WHERE id = ?", (department_id,)
    ).fetchone()
    if dept is None:
        return fail("部门不存在。", 404)

    payload = body()
    form = _form(payload)
    errors = _validate(db, form, department_id)
    perm_error = _permission_payload_error(payload)
    if perm_error:
        errors.append(perm_error)
    if errors:
        return fail("提交的信息有误。", 422, errors)
    scope_error = _scope_ceiling_error(db, caller, form.get("data_scope"))
    if scope_error:
        return fail(scope_error, 403)
    # Separation of duties: a non-admin may not appoint themselves as a
    # manager of any department (self-approval via department_manager nodes),
    # nor change the manager of their own / an ancestor department.
    if (not is_admin(caller) and form["manager_id"]
            and form["manager_id"] == caller["id"]):
        return fail("不能将本人设置为部门负责人。", 403)
    if _caller_department_chain_contains(db, caller, department_id):
        rules_changed = False
        if (form["parent_id"] != dept["parent_id"]
                or form["is_active"] != dept["is_active"]
                or form["manager_id"] != dept["manager_id"]):
            return fail(
                "不能修改本人所在部门及上级部门的上层级、负责人或启停状态。", 403
            )

    renamed = form["name"] != dept["name"]
    synced = 0
    if renamed and payload.get("sync_names"):
        synced = db.execute(
            "SELECT COUNT(*) AS c FROM user WHERE department_id = ?", (department_id,)
        ).fetchone()["c"] + db.execute(
            "SELECT COUNT(*) AS c FROM contract WHERE department_id = ?", (department_id,)
        ).fetchone()["c"]
        db.execute("UPDATE user SET department = ? WHERE department_id = ?",
                   (form["name"], department_id))
        db.execute("UPDATE contract SET department = ? WHERE department_id = ?",
                   (form["name"], department_id))

    db.execute(
        """UPDATE department SET
             name = ?, code = ?, parent_id = ?, manager_id = ?, description = ?,
             permissions = '[]', is_active = ?, sort_order = ?, updated_at = ?
           WHERE id = ?""",
        (form["name"], form["code"], form["parent_id"], form["manager_id"],
         form["description"], form["is_active"],
         form["sort_order"], now_str(), department_id),
    )
    if form.get("data_scope") is not None:
        set_policy(db, "department", department_id, form["data_scope"])
    db.commit()
    invalidate_permission_cache()
    detail = f"编辑部门 {dept['name']} → {form['name']}"
    if synced:
        detail += f"，同步 {synced} 条名称"
    log_action("department", "update", object_id=department_id, detail=detail)
    return ok({"synced": synced},
              message="部门已更新" + (f"，并同步了 {synced} 条名称。" if synced else "。"))


@api_bp.post("/departments/<int:department_id>/toggle")
@api_permission_required("department:manage")
def toggle_department(department_id):
    db = get_db()
    caller = resolve_user()
    dept = db.execute(
        "SELECT id, name, is_active FROM department WHERE id = ?", (department_id,)
    ).fetchone()
    if dept is None:
        return fail("部门不存在。", 404)
    if _caller_department_chain_contains(db, caller, department_id):
        return fail("不能停用或启用本人所在部门及上级部门。", 403)
    new_value = 0 if dept["is_active"] else 1
    db.execute(
        "UPDATE department SET is_active = ?, updated_at = ? WHERE id = ?",
        (new_value, now_str(), department_id),
    )
    db.commit()
    invalidate_permission_cache()
    log_action("department", "toggle", object_id=department_id,
               detail=f"部门 {dept['name']} 设为{'启用' if new_value else '停用'}")
    return ok({"is_active": bool(new_value)},
              message=f"部门「{dept['name']}」已{'启用' if new_value else '停用'}。")


@api_bp.delete("/departments/<int:department_id>")
@api_permission_required("department:manage")
def delete_department(department_id):
    db = get_db()
    caller = resolve_user()
    dept = db.execute(
        "SELECT * FROM department WHERE id = ?", (department_id,)
    ).fetchone()
    if dept is None:
        return fail("部门不存在。", 404)
    if _caller_department_chain_contains(db, caller, department_id):
        return fail("不能删除本人所在部门及上级部门。", 403)

    refs = _references(db, department_id)
    total = sum(refs.values())
    migrate_to = (body().get("migrate_to") or "").strip()
    if total and not migrate_to:
        return fail(
            f"部门「{dept['name']}」仍被引用（下级 {refs['children']}、用户 "
            f"{refs['users']}、合同 {refs['contracts']}、审批节点 "
            f"{refs['flow_nodes']}），请先选择迁移目标再删除。",
            422,
        )

    target_id = None
    target_name = None
    if migrate_to != "__none__":
        try:
            target_id = int(migrate_to)
        except (TypeError, ValueError):
            return fail("迁移目标无效。", 422)
        target = db.execute(
            "SELECT name FROM department WHERE id = ? AND id != ?",
            (target_id, department_id),
        ).fetchone()
        if target is None:
            return fail("迁移目标不存在。", 422)
        target_name = target["name"]

    db.execute("UPDATE department SET manager_id = NULL WHERE manager_id IN "
               "(SELECT id FROM user WHERE department_id = ?)", (department_id,))
    if total:
        db.execute("UPDATE department SET parent_id = ? WHERE parent_id = ?",
                   (target_id, department_id))
        db.execute("UPDATE user SET department_id = ?, department = ? WHERE department_id = ?",
                   (target_id, target_name, department_id))
        db.execute(
            "UPDATE contract SET department_id = ?, department = ? WHERE department_id = ?",
            (target_id, target_name, department_id),
        )
        db.execute(
            "UPDATE approval_flow_node SET department_id = ? WHERE department_id = ?",
            (target_id, department_id),
        )
    # Department-owned positions follow the migration target (keep 部门独有),
    # or become 部门通用 (shared) when the department is removed without one.
    if target_id:
        db.execute(
            "UPDATE position SET department_id = ?, scope = 'department' "
            "WHERE department_id = ?",
            (target_id, department_id),
        )
        db.execute(
            "UPDATE contract_manager SET department_id = ? WHERE department_id = ?",
            (target_id, department_id),
        )
    else:
        db.execute(
            "UPDATE position SET department_id = NULL, scope = 'shared' "
            "WHERE department_id = ?",
            (department_id,),
        )
        # No target department: contract grants bound to it cannot cascade
        # anywhere, so remove them together with the department.
        db.execute(
            "DELETE FROM contract_manager WHERE department_id = ?",
            (department_id,),
        )
    db.execute(
        "DELETE FROM data_scope_policy WHERE subject_type = 'department' AND subject_id = ?",
        (department_id,),
    )
    db.execute("DELETE FROM department WHERE id = ?", (department_id,))
    db.commit()
    invalidate_permission_cache()
    log_action("department", "delete", object_id=department_id,
               detail=f"删除部门 {dept['name']}"
                      + (f"，迁移到 {target_name or '未分配'}" if total else ""))
    return ok({"migrated": total}, message=f"部门「{dept['name']}」已删除。")
