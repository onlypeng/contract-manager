"""User administration, audit log and e-mail settings."""
import re

from flask import current_app

from ..admin import VALID_ROLES, _save_settings, _settings_from_form
from ..db import get_db
from ..dictionaries import dict_options
from ..utils import hash_password, log_action, now_str
from ._helpers import (
    api_bp, api_role_required, arg, arg_int, as_list, body, fail, ok, resolve_user,
)

PER_PAGE = 50


# ---------------------------------------------------------------------------
# Users
# ---------------------------------------------------------------------------
@api_bp.get("/admin/users")
@api_role_required("admin")
def list_users():
    db = get_db()
    rows = db.execute(
        """SELECT u.id, u.username, u.display_name, u.role, u.department,
                  u.department_id, u.gender, u.original_location, u.email,
                  u.is_active, u.created_at, d.name AS dept_name
             FROM user u LEFT JOIN department d ON d.id = u.department_id
            ORDER BY u.id"""
    ).fetchall()
    return ok({
        "items": as_list(rows),
        "roles": [{"value": role, "label": role} for role in VALID_ROLES],
        "departments": as_list(db.execute(
            "SELECT id, name FROM department WHERE is_active = 1 "
            "ORDER BY sort_order, name"
        ).fetchall()),
        "genders": dict_options(db, "gender"),
    })


@api_bp.get("/admin/users/<int:user_id>")
@api_role_required("admin")
def user_detail(user_id):
    db = get_db()
    user = db.execute("SELECT * FROM user WHERE id = ?", (user_id,)).fetchone()
    if user is None:
        return fail("用户不存在。", 404)
    payload = dict(user)
    payload.pop("password_hash", None)
    return ok({"user": payload})


def _validate_user(db, payload, user=None):
    errors = []
    display_name = (payload.get("display_name") or "").strip()
    role = (payload.get("role") or "").strip()
    password = payload.get("password") or ""
    username = (payload.get("username") or "").strip()
    department_id = payload.get("department_id")
    try:
        department_id = int(department_id) if department_id not in (None, "", "null") else None
    except (TypeError, ValueError):
        department_id = None

    if user is None:
        if not username or not display_name or len(password) < 6:
            errors.append("用户名、姓名必填，密码至少 6 位。")
        elif db.execute("SELECT 1 FROM user WHERE username = ?", (username,)).fetchone():
            errors.append("用户名已存在。")
    else:
        if not display_name:
            errors.append("姓名不能为空。")
        if password and len(password) < 6:
            errors.append("密码至少 6 位，留空表示不修改。")
    if role not in VALID_ROLES:
        errors.append("请选择有效的角色。")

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

    gender = (payload.get("gender") or "").strip() or None
    if gender and gender not in {
        row["value"] for row in dict_options(db, "gender", include_inactive=True)
    }:
        errors.append("请选择有效的性别选项。")

    email = (payload.get("email") or "").strip() or None
    if email and not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email):
        errors.append("邮箱格式不正确。")

    return errors, {
        "username": username,
        "display_name": display_name,
        "role": role,
        "password": password,
        "department": department,
        "department_id": department_id,
        "gender": gender,
        "original_location": (payload.get("original_location") or "").strip() or None,
        "email": email,
    }


@api_bp.post("/admin/users")
@api_role_required("admin")
def create_user():
    db = get_db()
    payload = body()
    errors, values = _validate_user(db, payload)
    if errors:
        return fail("提交的信息有误。", 422, errors)

    db.execute(
        """INSERT INTO user
             (username, password_hash, display_name, role, department,
              department_id, gender, original_location, email,
              is_active, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)""",
        (values["username"], hash_password(values["password"]),
         values["display_name"], values["role"], values["department"],
         values["department_id"], values["gender"],
         values["original_location"], values["email"], now_str()),
    )
    db.commit()
    log_action("user", "create",
               detail=f"创建用户 {values['username']}（{values['role']}）")
    return ok({"username": values["username"]},
              message=f"用户 {values['username']} 已创建。")


@api_bp.put("/admin/users/<int:user_id>")
@api_role_required("admin")
def update_user(user_id):
    db = get_db()
    user = db.execute("SELECT * FROM user WHERE id = ?", (user_id,)).fetchone()
    if user is None:
        return fail("用户不存在。", 404)

    payload = body()
    errors, values = _validate_user(db, payload, user=user)
    if errors:
        return fail("提交的信息有误。", 422, errors)

    if values["password"]:
        db.execute(
            """UPDATE user SET display_name = ?, role = ?, password_hash = ?,
                    department = ?, department_id = ?, gender = ?,
                    original_location = ?, email = ? WHERE id = ?""",
            (values["display_name"], values["role"],
             hash_password(values["password"]), values["department"],
             values["department_id"], values["gender"],
             values["original_location"], values["email"], user_id),
        )
    else:
        db.execute(
            """UPDATE user SET display_name = ?, role = ?,
                    department = ?, department_id = ?, gender = ?,
                    original_location = ?, email = ? WHERE id = ?""",
            (values["display_name"], values["role"], values["department"],
             values["department_id"], values["gender"],
             values["original_location"], values["email"], user_id),
        )
    db.commit()
    log_action("user", "update", object_id=user_id,
               detail=f"编辑用户 {user['username']}（{values['role']}）")
    return ok({"id": user_id}, message=f"用户 {user['username']} 已更新。")


@api_bp.post("/admin/users/<int:user_id>/toggle")
@api_role_required("admin")
def toggle_user(user_id):
    db = get_db()
    user = db.execute("SELECT * FROM user WHERE id = ?", (user_id,)).fetchone()
    if user is None:
        return fail("用户不存在。", 404)
    if user["id"] == resolve_user()["id"]:
        return fail("不能停用当前登录账号。", 409)
    db.execute(
        "UPDATE user SET is_active = ? WHERE id = ?",
        (0 if user["is_active"] else 1, user_id),
    )
    db.commit()
    log_action("user", "update", object_id=user_id,
               detail=f"用户 {user['username']} 启用状态变更")
    return ok({"is_active": not bool(user["is_active"])}, message="用户状态已更新。")


@api_bp.post("/admin/users/<int:user_id>/reset-password")
@api_role_required("admin")
def reset_password(user_id):
    db = get_db()
    user = db.execute("SELECT * FROM user WHERE id = ?", (user_id,)).fetchone()
    if user is None:
        return fail("用户不存在。", 404)
    new_password = (body().get("new_password") or "").strip()
    if len(new_password) < 6:
        return fail("新密码至少 6 位。", 422)
    db.execute(
        "UPDATE user SET password_hash = ? WHERE id = ?",
        (hash_password(new_password), user_id),
    )
    db.commit()
    log_action("user", "update", object_id=user_id,
               detail=f"重置用户 {user['username']} 的密码")
    return ok({"message": "密码已重置。"})


# ---------------------------------------------------------------------------
# Audit log
# ---------------------------------------------------------------------------
@api_bp.get("/admin/logs")
@api_role_required("admin")
def logs():
    db = get_db()
    page = max(1, arg_int("page", 1) or 1)
    conditions, params = [], []

    action = arg("action")
    object_type = arg("object_type")
    operator_id = arg_int("operator_id")
    date_from = arg("date_from")
    date_to = arg("date_to")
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
    return ok({
        "items": as_list(rows),
        "total": total,
        "page": page,
        "total_pages": max(1, (total + PER_PAGE - 1) // PER_PAGE),
        "operators": as_list(db.execute(
            "SELECT id, display_name FROM user ORDER BY display_name"
        ).fetchall()),
        "actions": [row["action"] for row in db.execute(
            "SELECT DISTINCT action FROM operation_log ORDER BY action"
        ).fetchall()],
        "object_types": [row["object_type"] for row in db.execute(
            "SELECT DISTINCT object_type FROM operation_log ORDER BY object_type"
        ).fetchall()],
    })


# ---------------------------------------------------------------------------
# E-mail settings
# ---------------------------------------------------------------------------
@api_bp.get("/admin/email-settings")
@api_role_required("admin")
def get_email_settings():
    from ..reminders import get_email_settings as read_settings

    settings = read_settings(current_app)
    payload = dict(settings)
    # Never leak the stored password back to the browser.
    payload["smtp_password"] = ""
    payload["has_password"] = bool(settings.get("smtp_password"))
    return ok({"settings": payload})


@api_bp.put("/admin/email-settings")
@api_role_required("admin")
def save_email_settings():
    from ..reminders import get_email_settings as read_settings

    previous = read_settings(current_app)
    values = _settings_from_form(_form_proxy(body()), previous)
    _save_settings(values)
    log_action("settings", "update", detail="更新邮件/SMTP 设置")
    return ok({"message": "邮件设置已保存。"})


@api_bp.post("/admin/email-settings/test")
@api_role_required("admin")
def test_email_settings():
    from ..reminders import get_email_settings as read_settings, parse_recipients, send_email

    payload = body()
    previous = read_settings(current_app)
    values = _settings_from_form(_form_proxy(payload), previous)
    _save_settings(values)
    override = (payload.get("test_recipient") or "").strip()
    recipients = [override] if override else parse_recipients(values["reminder_recipients"])
    ok_sent, message = send_email(
        current_app, values,
        "合同管理系统 - 邮件配置测试",
        "这是一封来自合同管理系统的测试邮件。\n收到此邮件说明 SMTP 配置正确。",
        recipients,
    )
    log_action("settings", "test_email",
               detail=f"测试邮件发送{'成功' if ok_sent else '失败'}：{message}")
    if not ok_sent:
        return fail(f"测试邮件发送失败：{message}", 502)
    return ok({"message": "测试邮件已发送，请检查收件箱。"})


class _form_proxy:
    """Adapt a JSON dict to the ``.get()`` interface ``_settings_from_form`` uses.

    Checkboxes arrive as booleans in JSON but the legacy helper expects
    truthy form fields, so missing keys simply return ``None``.
    """

    def __init__(self, payload):
        self._payload = payload or {}

    def get(self, key, default=None):
        value = self._payload.get(key, default)
        if isinstance(value, bool):
            return "1" if value else None
        return value
