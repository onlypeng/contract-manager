"""Department master data: hierarchy, manager assignment and safe deletion."""
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from .db import get_db
from .permissions import current_user, login_required, role_required
from .utils import log_action, now_str

departments_bp = Blueprint("departments", __name__)


def department_choices(db, exclude_id=None, include_inactive=True):
    """Return ``(row, depth)`` pairs in hierarchy order for select boxes."""
    sql = "SELECT * FROM department"
    if not include_inactive:
        sql += " WHERE is_active = 1"
    rows = db.execute(sql + " ORDER BY sort_order, name").fetchall()
    by_parent = {}
    for row in rows:
        if row["id"] == exclude_id:
            continue
        by_parent.setdefault(row["parent_id"], []).append(row)

    result = []

    def walk(parent_id, depth, seen):
        for row in by_parent.get(parent_id, []):
            if row["id"] in seen:
                continue
            result.append((row, depth))
            walk(row["id"], depth + 1, seen | {row["id"]})

    walk(None, 0, set())
    # Helpdesk: rows whose parent was deleted are shown at the top level.
    known = {row["id"] for row in rows}
    for row in rows:
        if row["parent_id"] is not None and row["parent_id"] not in known:
            result.append((row, 0))
    return result


def active_department_names(db):
    return {
        row["name"] for row in db.execute(
            "SELECT name FROM department WHERE is_active = 1"
        ).fetchall()
    }


def _descendant_ids(db, department_id):
    """All descendant ids (used to refuse cycles when changing parent)."""
    found = set()
    frontier = [department_id]
    while frontier:
        rows = db.execute(
            "SELECT id FROM department WHERE parent_id = ?", (frontier.pop(),)
        ).fetchall()
        for row in rows:
            if row["id"] not in found:
                found.add(row["id"])
                frontier.append(row["id"])
    return found


def _references(db, department_id):
    """Count live references that must be migrated before deletion."""
    return {
        "children": db.execute(
            "SELECT COUNT(*) AS c FROM department WHERE parent_id = ?",
            (department_id,),
        ).fetchone()["c"],
        "users": db.execute(
            "SELECT COUNT(*) AS c FROM user WHERE department_id = ?",
            (department_id,),
        ).fetchone()["c"],
        "contracts": db.execute(
            "SELECT COUNT(*) AS c FROM contract WHERE department_id = ?",
            (department_id,),
        ).fetchone()["c"],
        "flow_nodes": db.execute(
            "SELECT COUNT(*) AS c FROM approval_flow_node WHERE department_id = ?",
            (department_id,),
        ).fetchone()["c"],
        "managers": db.execute(
            "SELECT COUNT(*) AS c FROM department WHERE manager_id IN "
            "(SELECT id FROM user WHERE department_id = ?)",
            (department_id,),
        ).fetchone()["c"],
    }


@departments_bp.route("/departments")
@login_required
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
    return render_template(
        "departments/list.html",
        departments=rows,
        choices=choices,
        # Plain list for the delete dialog's migrate-target picker.
        dept_options=[{"id": row["id"], "name": row["name"]} for row, _d in choices],
        can_manage=current_user()["role"] == "admin",
    )


def _form_context(db, form):
    return {
        "choices": department_choices(db),
        "users": db.execute(
            "SELECT id, display_name, role FROM user WHERE is_active = 1 "
            "ORDER BY display_name"
        ).fetchall(),
        "form": form,
    }


@departments_bp.route("/departments/new", methods=["GET", "POST"])
@role_required("admin")
def new_department():
    db = get_db()
    if request.method == "POST":
        form = request.form
        name = form.get("name", "").strip()
        code = form.get("code", "").strip() or None
        errors = []
        if not name:
            errors.append("部门名称不能为空。")
        elif len(name) > 50:
            errors.append("部门名称不能超过 50 个字符。")
        elif db.execute("SELECT 1 FROM department WHERE name = ?", (name,)).fetchone():
            errors.append("部门名称已存在，请换一个名称。")
        if code and db.execute(
            "SELECT 1 FROM department WHERE code = ?", (code,)
        ).fetchone():
            errors.append("部门编码已存在，请换一个编码。")
        parent_id = form.get("parent_id", type=int) or None
        if parent_id and not db.execute(
            "SELECT 1 FROM department WHERE id = ?", (parent_id,)
        ).fetchone():
            errors.append("上级部门不存在。")
        manager_id = form.get("manager_id", type=int) or None
        if manager_id and not db.execute(
            "SELECT 1 FROM user WHERE id = ? AND is_active = 1", (manager_id,)
        ).fetchone():
            errors.append("部门负责人必须是启用的用户。")
        if errors:
            for error in errors:
                flash(error, "danger")
            return render_template("departments/form.html", department=None,
                                   **_form_context(db, form))

        now = now_str()
        cursor = db.execute(
            """INSERT INTO department
                 (name, code, parent_id, manager_id, description, is_active,
                  sort_order, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (name, code, parent_id, manager_id,
             form.get("description", "").strip() or None,
             1 if form.get("is_active") else 0,
             form.get("sort_order", type=int) or 0, now, now),
        )
        db.commit()
        log_action("department", "create", object_id=cursor.lastrowid,
                   detail=f"新建部门 {name}")
        flash(f"部门「{name}」已创建。", "success")
        return redirect(url_for("departments.list_departments"))

    return render_template("departments/form.html", department=None,
                           **_form_context(db, {"is_active": 1}))


@departments_bp.route("/departments/<int:department_id>/edit", methods=["GET", "POST"])
@role_required("admin")
def edit_department(department_id):
    db = get_db()
    dept = db.execute(
        "SELECT * FROM department WHERE id = ?", (department_id,)
    ).fetchone()
    if dept is None:
        abort(404)

    if request.method == "POST":
        form = request.form
        name = form.get("name", "").strip()
        code = form.get("code", "").strip() or None
        errors = []
        if not name:
            errors.append("部门名称不能为空。")
        elif len(name) > 50:
            errors.append("部门名称不能超过 50 个字符。")
        elif db.execute(
            "SELECT 1 FROM department WHERE name = ? AND id != ?",
            (name, department_id),
        ).fetchone():
            errors.append("部门名称已存在，请换一个名称。")
        if code and db.execute(
            "SELECT 1 FROM department WHERE code = ? AND id != ?",
            (code, department_id),
        ).fetchone():
            errors.append("部门编码已存在，请换一个编码。")
        parent_id = form.get("parent_id", type=int) or None
        if parent_id == department_id:
            errors.append("上级部门不能是自己。")
        elif parent_id and parent_id in _descendant_ids(db, department_id):
            errors.append("上级部门不能是自己的下级部门。")
        elif parent_id and not db.execute(
            "SELECT 1 FROM department WHERE id = ?", (parent_id,)
        ).fetchone():
            errors.append("上级部门不存在。")
        manager_id = form.get("manager_id", type=int) or None
        if manager_id and not db.execute(
            "SELECT 1 FROM user WHERE id = ? AND is_active = 1", (manager_id,)
        ).fetchone():
            errors.append("部门负责人必须是启用的用户。")
        if errors:
            for error in errors:
                flash(error, "danger")
            return render_template("departments/form.html", department=dept,
                                   **_form_context(db, form))

        renamed = name != dept["name"]
        synced = 0
        if renamed and form.get("sync_names"):
            synced = db.execute(
                "SELECT COUNT(*) AS c FROM user WHERE department_id = ?",
                (department_id,),
            ).fetchone()["c"] + db.execute(
                "SELECT COUNT(*) AS c FROM contract WHERE department_id = ?",
                (department_id,),
            ).fetchone()["c"]
            db.execute("UPDATE user SET department = ? WHERE department_id = ?",
                       (name, department_id))
            db.execute("UPDATE contract SET department = ? WHERE department_id = ?",
                       (name, department_id))

        db.execute(
            """UPDATE department SET
                 name = ?, code = ?, parent_id = ?, manager_id = ?, description = ?,
                 is_active = ?, sort_order = ?, updated_at = ?
               WHERE id = ?""",
            (name, code, parent_id, manager_id,
             form.get("description", "").strip() or None,
             1 if form.get("is_active") else 0,
             form.get("sort_order", type=int) or 0, now_str(), department_id),
        )
        db.commit()
        detail = f"编辑部门 {dept['name']} → {name}"
        if synced:
            detail += f"，同步 {synced} 条名称"
        log_action("department", "update", object_id=department_id, detail=detail)
        flash("部门已更新" + (f"，并同步了 {synced} 条名称。" if synced else "。"), "success")
        return redirect(url_for("departments.list_departments"))

    return render_template("departments/form.html", department=dept,
                           **_form_context(db, {
                               "name": dept["name"],
                               "code": dept["code"] or "",
                               "parent_id": dept["parent_id"] or "",
                               "manager_id": dept["manager_id"] or "",
                               "description": dept["description"] or "",
                               "is_active": dept["is_active"],
                               "sort_order": dept["sort_order"],
                           }))


@departments_bp.route("/departments/<int:department_id>/toggle", methods=["POST"])
@role_required("admin")
def toggle_department(department_id):
    db = get_db()
    dept = db.execute(
        "SELECT id, name, is_active FROM department WHERE id = ?", (department_id,)
    ).fetchone()
    if dept is None:
        abort(404)
    new_value = 0 if dept["is_active"] else 1
    db.execute(
        "UPDATE department SET is_active = ?, updated_at = ? WHERE id = ?",
        (new_value, now_str(), department_id),
    )
    db.commit()
    log_action("department", "toggle", object_id=department_id,
               detail=f"部门 {dept['name']} 设为{'启用' if new_value else '停用'}")
    flash(f"部门「{dept['name']}」已{'启用' if new_value else '停用'}。", "success")
    return redirect(url_for("departments.list_departments"))


@departments_bp.route("/departments/<int:department_id>/delete", methods=["POST"])
@role_required("admin")
def delete_department(department_id):
    db = get_db()
    dept = db.execute(
        "SELECT * FROM department WHERE id = ?", (department_id,)
    ).fetchone()
    if dept is None:
        abort(404)

    refs = _references(db, department_id)
    total = sum(refs.values())
    migrate_to = request.form.get("migrate_to", "").strip()
    if total and not migrate_to:
        flash(
            f"部门「{dept['name']}」仍被引用（下级 {refs['children']}、用户 "
            f"{refs['users']}、合同 {refs['contracts']}、审批节点 "
            f"{refs['flow_nodes']}），请先选择迁移目标再删除。",
            "danger",
        )
        return redirect(url_for("departments.list_departments"))

    target_id = None
    target_name = None
    if migrate_to != "__none__":
        try:
            target_id = int(migrate_to)
        except ValueError:
            abort(400)
        target = db.execute(
            "SELECT name FROM department WHERE id = ? AND id != ?",
            (target_id, department_id),
        ).fetchone()
        if target is None:
            abort(400)
        target_name = target["name"]

    # Clear manager references BEFORE moving users away, otherwise the lookup
    # would no longer find them (they are being reassigned below).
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
    log_action(
        "department", "delete", object_id=department_id,
        detail=(f"删除部门 {dept['name']}，{total} 条引用迁至 "
                f"{target_name or '无'}"),
    )
    flash(
        f"部门「{dept['name']}」已删除"
        + (f"，相关引用已迁至「{target_name or '无'}」。" if total else "。"),
        "success",
    )
    return redirect(url_for("departments.list_departments"))
