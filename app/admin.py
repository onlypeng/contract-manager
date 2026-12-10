"""Administration: users, roles and the operation audit log."""
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from .db import get_db
from .permissions import current_user, role_required
from .utils import hash_password, log_action, now_str

admin_bp = Blueprint("admin", __name__)

VALID_ROLES = ("admin", "legal", "business", "approver", "viewer")
PER_PAGE = 50


@admin_bp.route("/admin/users", methods=["GET", "POST"])
@role_required("admin")
def users():
    db = get_db()
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        display_name = request.form.get("display_name", "").strip()
        role = request.form.get("role", "").strip()
        department = request.form.get("department", "").strip()

        errors = []
        if not username or not display_name or len(password) < 6:
            errors.append("用户名、姓名必填，密码至少 6 位。")
        elif role not in VALID_ROLES:
            errors.append("请选择有效的角色。")
        elif db.execute(
            "SELECT 1 FROM user WHERE username = ?", (username,)
        ).fetchone():
            errors.append("用户名已存在。")
        if errors:
            for error in errors:
                flash(error, "danger")
            return render_template(
                "admin/user_form.html", roles=VALID_ROLES, form=request.form
            )

        db.execute(
            """INSERT INTO user
                 (username, password_hash, display_name, role, department,
                  is_active, created_at)
               VALUES (?, ?, ?, ?, ?, 1, ?)""",
            (username, hash_password(password), display_name, role,
             department or None, now_str()),
        )
        db.commit()
        log_action("user", "create", detail=f"创建用户 {username}（{role}）")
        flash(f"用户 {username} 已创建。", "success")
        return redirect(url_for("admin.users"))

    rows = db.execute(
        "SELECT * FROM user ORDER BY id"
    ).fetchall()
    return render_template("admin/users.html", users=rows, roles=VALID_ROLES)


@admin_bp.route("/admin/users/new")
@role_required("admin")
def new_user():
    """Standalone create-user form, also used inside the global dialog."""
    return render_template(
        "admin/user_form.html", roles=VALID_ROLES, form={"role": "business"}
    )


@admin_bp.route("/admin/users/<int:user_id>/reset-form")
@role_required("admin")
def reset_password_form(user_id):
    user = get_db().execute(
        "SELECT * FROM user WHERE id = ?", (user_id,)
    ).fetchone()
    if user is None:
        abort(404)
    return render_template("admin/reset_form.html", user=user, form={})


@admin_bp.route("/admin/users/<int:user_id>/toggle", methods=["POST"])
@role_required("admin")
def toggle_user(user_id):
    db = get_db()
    user = db.execute("SELECT * FROM user WHERE id = ?", (user_id,)).fetchone()
    if user is None:
        abort(404)
    if user["id"] == current_user()["id"]:
        flash("不能停用当前登录账号。", "warning")
        return redirect(url_for("admin.users"))
    db.execute(
        "UPDATE user SET is_active = ? WHERE id = ?",
        (0 if user["is_active"] else 1, user_id),
    )
    db.commit()
    log_action("user", "update", object_id=user_id,
               detail=f"用户 {user['username']} 启用状态变更")
    flash("用户状态已更新。", "success")
    return redirect(url_for("admin.users"))


@admin_bp.route("/admin/users/<int:user_id>/reset-password", methods=["POST"])
@role_required("admin")
def reset_password(user_id):
    db = get_db()
    user = db.execute("SELECT * FROM user WHERE id = ?", (user_id,)).fetchone()
    if user is None:
        abort(404)
    new_password = request.form.get("new_password", "").strip()
    if len(new_password) < 6:
        flash("新密码至少 6 位。", "danger")
        return render_template("admin/reset_form.html", user=user, form=request.form)
    db.execute(
        "UPDATE user SET password_hash = ? WHERE id = ?",
        (hash_password(new_password), user_id),
    )
    db.commit()
    log_action("user", "update", object_id=user_id,
               detail=f"重置用户 {user['username']} 的密码")
    flash("密码已重置。", "success")
    return redirect(url_for("admin.users"))


@admin_bp.route("/admin/logs")
@role_required("admin")
def logs():
    db = get_db()
    page = max(1, request.args.get("page", 1, type=int) or 1)
    conditions = []
    params = []

    action = request.args.get("action", "").strip()
    object_type = request.args.get("object_type", "").strip()
    operator_id = request.args.get("operator_id", type=int)
    date_from = request.args.get("date_from", "").strip()
    date_to = request.args.get("date_to", "").strip()
    if action:
        conditions.append("l.action = ?")
        params.append(action)
    if object_type:
        conditions.append("l.object_type = ?")
        params.append(object_type)
    if operator_id:
        conditions.append("l.operator_id = ?")
        params.append(operator_id)
    if date_from:
        conditions.append("date(l.created_at) >= date(?)")
        params.append(date_from)
    if date_to:
        conditions.append("date(l.created_at) <= date(?)")
        params.append(date_to)

    where = " WHERE " + " AND ".join(conditions) if conditions else ""
    total = db.execute(
        f"SELECT COUNT(*) AS c FROM operation_log l{where}", params
    ).fetchone()["c"]
    rows = db.execute(
        f"""SELECT l.*, u.display_name AS operator_name
              FROM operation_log l
              LEFT JOIN user u ON u.id = l.operator_id
              {where}
             ORDER BY l.id DESC LIMIT ? OFFSET ?""",
        params + [PER_PAGE, (page - 1) * PER_PAGE],
    ).fetchall()
    total_pages = max(1, (total + PER_PAGE - 1) // PER_PAGE)
    operators = db.execute(
        "SELECT id, display_name FROM user ORDER BY display_name"
    ).fetchall()

    return render_template(
        "admin/logs.html",
        logs=rows,
        operators=operators,
        total=total,
        page=page,
        total_pages=total_pages,
        filters={
            "action": action,
            "object_type": object_type,
            "operator_id": operator_id or "",
            "date_from": date_from,
            "date_to": date_to,
        },
    )
