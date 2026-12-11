"""Administration: users, roles, e-mail settings and the operation audit log."""
from flask import (
    Blueprint, abort, current_app, flash, redirect, render_template, request, url_for
)

from .db import get_db
from .dictionaries import dict_options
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
        department_id = request.form.get("department_id", type=int) or None
        gender = request.form.get("gender", "").strip() or None
        original_location = request.form.get("original_location", "").strip() or None

        errors = []
        department = None
        if not username or not display_name or len(password) < 6:
            errors.append("用户名、姓名必填，密码至少 6 位。")
        elif role not in VALID_ROLES:
            errors.append("请选择有效的角色。")
        elif db.execute(
            "SELECT 1 FROM user WHERE username = ?", (username,)
        ).fetchone():
            errors.append("用户名已存在。")
        if department_id:
            dept = db.execute(
                "SELECT name FROM department WHERE id = ? AND is_active = 1",
                (department_id,),
            ).fetchone()
            if dept:
                department = dept["name"]
            else:
                errors.append("请选择有效的部门。")
        if gender and gender not in {
            row["value"] for row in dict_options(db, "gender", include_inactive=True)
        }:
            errors.append("请选择有效的性别选项。")
        if errors:
            for error in errors:
                flash(error, "danger")
            return render_template(
                "admin/user_form.html", roles=VALID_ROLES, form=request.form,
                user=None, departments=_active_departments(db),
                gender_options=dict_options(db, "gender"),
                action=url_for("admin.users"),
            )

        db.execute(
            """INSERT INTO user
                 (username, password_hash, display_name, role, department,
                  department_id, gender, original_location, is_active, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?)""",
            (username, hash_password(password), display_name, role,
             department, department_id, gender, original_location, now_str()),
        )
        db.commit()
        log_action("user", "create", detail=f"创建用户 {username}（{role}）")
        flash(f"用户 {username} 已创建。", "success")
        return redirect(url_for("admin.users"))

    rows = db.execute(
        """SELECT u.*, d.name AS dept_name
             FROM user u LEFT JOIN department d ON d.id = u.department_id
            ORDER BY u.id"""
    ).fetchall()
    return render_template(
        "admin/users.html", users=rows, roles=VALID_ROLES,
        departments=_active_departments(db),
        gender_map={
            row["value"]: row["label"]
            for row in db.execute(
                "SELECT value, label FROM dict_entry WHERE type_code = 'gender'"
            ).fetchall()
        },
    )


def _active_departments(db):
    return db.execute(
        "SELECT id, name FROM department WHERE is_active = 1 "
        "ORDER BY sort_order, name"
    ).fetchall()


@admin_bp.route("/admin/users/new")
@role_required("admin")
def new_user():
    """Standalone create-user form, also used inside the global dialog."""
    return render_template(
        "admin/user_form.html", roles=VALID_ROLES, form={"role": "business"},
        user=None, departments=_active_departments(get_db()),
        gender_options=dict_options(get_db(), "gender"),
        action=url_for("admin.users"),
    )


@admin_bp.route("/admin/users/<int:user_id>/edit", methods=["GET", "POST"])
@role_required("admin")
def edit_user(user_id):
    db = get_db()
    user = db.execute("SELECT * FROM user WHERE id = ?", (user_id,)).fetchone()
    if user is None:
        abort(404)

    if request.method == "POST":
        form = request.form
        display_name = form.get("display_name", "").strip()
        role = form.get("role", "").strip()
        password = form.get("password", "")
        department_id = form.get("department_id", type=int) or None
        gender = form.get("gender", "").strip() or None
        original_location = form.get("original_location", "").strip() or None
        errors = []
        if not display_name:
            errors.append("姓名不能为空。")
        elif role not in VALID_ROLES:
            errors.append("请选择有效的角色。")
        if password and len(password) < 6:
            errors.append("密码至少 6 位，留空表示不修改。")
        department = None
        if department_id:
            dept = db.execute(
                "SELECT name FROM department WHERE id = ? AND is_active = 1",
                (department_id,),
            ).fetchone()
            if dept:
                department = dept["name"]
            else:
                errors.append("请选择有效的部门。")
        if gender and gender not in {
            row["value"] for row in dict_options(db, "gender", include_inactive=True)
        }:
            errors.append("请选择有效的性别选项。")
        if errors:
            for error in errors:
                flash(error, "danger")
            return render_template(
                "admin/user_form.html", roles=VALID_ROLES, form=form, user=user,
                departments=_active_departments(db),
                gender_options=dict_options(db, "gender"),
                action=url_for("admin.edit_user", user_id=user_id),
            )

        if password:
            db.execute(
                """UPDATE user SET display_name = ?, role = ?, password_hash = ?,
                        department = ?, department_id = ?, gender = ?,
                        original_location = ? WHERE id = ?""",
                (display_name, role, hash_password(password),
                 department, department_id, gender, original_location, user_id),
            )
        else:
            db.execute(
                """UPDATE user SET display_name = ?, role = ?,
                        department = ?, department_id = ?, gender = ?,
                        original_location = ? WHERE id = ?""",
                (display_name, role, department, department_id, gender,
                 original_location, user_id),
            )
        db.commit()
        log_action("user", "update", object_id=user_id,
                   detail=f"编辑用户 {user['username']}（{role}）")
        flash(f"用户 {user['username']} 已更新。", "success")
        return redirect(url_for("admin.users"))

    return render_template(
        "admin/user_form.html", roles=VALID_ROLES, user=user,
        form={
            "username": user["username"],
            "display_name": user["display_name"],
            "role": user["role"],
            "department_id": user["department_id"] or "",
            "gender": user["gender"] or "",
            "original_location": user["original_location"] or "",
        },
        departments=_active_departments(db),
        gender_options=dict_options(db, "gender"),
        action=url_for("admin.edit_user", user_id=user_id),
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


def _settings_from_form(form, previous):
    """Build a settings dict from the submitted form.

    The password field is intentionally write-only: a blank value means
    "keep the stored password", so it never leaks back into the page.
    """
    password = form.get("smtp_password", "").strip()
    if not password:
        password = previous.get("smtp_password", "")
    try:
        port = int(form.get("smtp_port", "25").strip() or 25)
    except ValueError:
        port = 25
    return {
        "smtp_enabled": 1 if form.get("smtp_enabled") else 0,
        "smtp_host": form.get("smtp_host", "").strip(),
        "smtp_port": port,
        "smtp_user": form.get("smtp_user", "").strip(),
        "smtp_password": password,
        "smtp_from": form.get("smtp_from", "").strip(),
        "reminder_recipients": form.get("reminder_recipients", "").strip(),
        "use_tls": 1 if form.get("use_tls") else 0,
    }


def _save_settings(values):
    db = get_db()
    db.execute(
        """INSERT INTO app_settings
             (id, smtp_enabled, smtp_host, smtp_port, smtp_user, smtp_password,
              smtp_from, reminder_recipients, use_tls, updated_at, updated_by)
           VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(id) DO UPDATE SET
             smtp_enabled = excluded.smtp_enabled,
             smtp_host = excluded.smtp_host,
             smtp_port = excluded.smtp_port,
             smtp_user = excluded.smtp_user,
             smtp_password = excluded.smtp_password,
             smtp_from = excluded.smtp_from,
             reminder_recipients = excluded.reminder_recipients,
             use_tls = excluded.use_tls,
             updated_at = excluded.updated_at,
             updated_by = excluded.updated_by""",
        (
            values["smtp_enabled"], values["smtp_host"], values["smtp_port"],
            values["smtp_user"], values["smtp_password"], values["smtp_from"],
            values["reminder_recipients"], values["use_tls"], now_str(),
            current_user()["id"],
        ),
    )
    db.commit()


@admin_bp.route("/admin/email-settings", methods=["GET", "POST"])
@role_required("admin")
def email_settings():
    """Maintain SMTP settings in the database instead of environment variables."""
    from .reminders import get_email_settings, parse_recipients, send_email

    db = get_db()
    previous = get_email_settings(current_app)

    if request.method == "POST":
        action = request.form.get("action", "save")
        values = _settings_from_form(request.form, previous)

        if action == "test":
            # Persist first so the test uses exactly what is on screen, then
            # send to an optional override address (or the saved recipients).
            _save_settings(values)
            override = request.form.get("test_recipient", "").strip()
            recipients = [override] if override else parse_recipients(
                values["reminder_recipients"]
            )
            ok, message = send_email(
                current_app,
                values,
                "合同管理系统 - 邮件配置测试",
                "这是一封来自合同管理系统的测试邮件。\n收到此邮件说明 SMTP 配置正确。",
                recipients,
            )
            log_action(
                "settings", "test_email",
                detail=f"测试邮件发送{'成功' if ok else '失败'}：{message}",
            )
            flash(f"测试邮件{('发送成功' if ok else '发送失败：' + message)}。",
                  "success" if ok else "danger")
        else:
            _save_settings(values)
            log_action("settings", "update", detail="更新邮件/SMTP 设置")
            flash("邮件设置已保存。", "success")
        return redirect(url_for("admin.email_settings"))

    settings = get_email_settings(current_app)
    return render_template(
        "admin/email_settings.html",
        settings=settings,
        has_saved=db.execute(
            "SELECT 1 FROM app_settings WHERE id = 1"
        ).fetchone() is not None,
    )
