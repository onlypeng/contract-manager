"""Department master data with hierarchy, managers and safe deletion."""
from ..db import get_db
from ..departments import _descendant_ids, _references, department_choices
from ..utils import log_action, now_str
from ._helpers import (
    api_bp, api_login_required, api_role_required, as_list, body, fail, ok,
)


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
    }


def _validate(db, form, department_id=None):
    errors = []
    name = form["name"]
    if not name:
        errors.append("部门名称不能为空。")
    elif len(name) > 50:
        errors.append("部门名称不能超过 50 个字符。")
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
    return errors


@api_bp.get("/departments")
@api_login_required
def list_departments():
    db = get_db()
    rows = db.execute(
        """SELECT d.*, p.name AS parent_name, u.display_name AS manager_name,
                  (SELECT COUNT(*) FROM user x WHERE x.department_id = d.id) AS user_count,
                  (SELECT COUNT(*) FROM contract c WHERE c.department_id = d.id) AS contract_count
             FROM department d
             LEFT JOIN department p ON p.id = d.parent_id
             LEFT JOIN user u ON u.id = d.manager_id
            ORDER BY d.sort_order, d.name"""
    ).fetchall()
    choices = department_choices(db)
    return ok({
        "items": as_list(rows),
        "choices": [
            {"id": row["id"], "name": row["name"], "depth": depth,
             "label": ("　" * depth) + row["name"]}
            for row, depth in choices
        ],
        "users": as_list(db.execute(
            "SELECT id, display_name, role FROM user WHERE is_active = 1 "
            "ORDER BY display_name"
        ).fetchall()),
        "can_manage": True,
    })


@api_bp.get("/departments/<int:department_id>")
@api_role_required("admin")
def department_detail(department_id):
    db = get_db()
    dept = db.execute(
        "SELECT * FROM department WHERE id = ?", (department_id,)
    ).fetchone()
    if dept is None:
        return fail("部门不存在。", 404)
    return ok({
        "department": dict(dept),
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
@api_role_required("admin")
def create_department():
    db = get_db()
    form = _form(body())
    errors = _validate(db, form)
    if errors:
        return fail("提交的信息有误。", 422, errors)

    now = now_str()
    cursor = db.execute(
        """INSERT INTO department
             (name, code, parent_id, manager_id, description, is_active,
              sort_order, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (form["name"], form["code"], form["parent_id"], form["manager_id"],
         form["description"], form["is_active"], form["sort_order"], now, now),
    )
    db.commit()
    log_action("department", "create", object_id=cursor.lastrowid,
               detail=f"新建部门 {form['name']}")
    return ok({"id": cursor.lastrowid}, message=f"部门「{form['name']}」已创建。")


@api_bp.put("/departments/<int:department_id>")
@api_role_required("admin")
def update_department(department_id):
    db = get_db()
    dept = db.execute(
        "SELECT * FROM department WHERE id = ?", (department_id,)
    ).fetchone()
    if dept is None:
        return fail("部门不存在。", 404)

    payload = body()
    form = _form(payload)
    errors = _validate(db, form, department_id)
    if errors:
        return fail("提交的信息有误。", 422, errors)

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
             is_active = ?, sort_order = ?, updated_at = ?
           WHERE id = ?""",
        (form["name"], form["code"], form["parent_id"], form["manager_id"],
         form["description"], form["is_active"], form["sort_order"],
         now_str(), department_id),
    )
    db.commit()
    detail = f"编辑部门 {dept['name']} → {form['name']}"
    if synced:
        detail += f"，同步 {synced} 条名称"
    log_action("department", "update", object_id=department_id, detail=detail)
    return ok({"synced": synced},
              message="部门已更新" + (f"，并同步了 {synced} 条名称。" if synced else "。"))


@api_bp.post("/departments/<int:department_id>/toggle")
@api_role_required("admin")
def toggle_department(department_id):
    db = get_db()
    dept = db.execute(
        "SELECT id, name, is_active FROM department WHERE id = ?", (department_id,)
    ).fetchone()
    if dept is None:
        return fail("部门不存在。", 404)
    new_value = 0 if dept["is_active"] else 1
    db.execute(
        "UPDATE department SET is_active = ?, updated_at = ? WHERE id = ?",
        (new_value, now_str(), department_id),
    )
    db.commit()
    log_action("department", "toggle", object_id=department_id,
               detail=f"部门 {dept['name']} 设为{'启用' if new_value else '停用'}")
    return ok({"is_active": bool(new_value)},
              message=f"部门「{dept['name']}」已{'启用' if new_value else '停用'}。")


@api_bp.delete("/departments/<int:department_id>")
@api_role_required("admin")
def delete_department(department_id):
    db = get_db()
    dept = db.execute(
        "SELECT * FROM department WHERE id = ?", (department_id,)
    ).fetchone()
    if dept is None:
        return fail("部门不存在。", 404)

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
    db.execute("DELETE FROM department WHERE id = ?", (department_id,))
    db.commit()
    log_action("department", "delete", object_id=department_id,
               detail=f"删除部门 {dept['name']}"
                      + (f"，迁移到 {target_name or '未分配'}" if total else ""))
    return ok({"migrated": total}, message=f"部门「{dept['name']}」已删除。")
