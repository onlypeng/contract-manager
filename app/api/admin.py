"""User administration, audit log and e-mail settings."""
import os
import uuid

from flask import current_app, request, send_file

from ..admin import VALID_ROLES, _save_settings, _settings_from_form
from ..company import (
    SEAL_EXTENSIONS,
    company_has_seal,
    company_seal_file,
    read_company,
    read_company_seal_path,
    save_company,
    save_company_seal_path,
)
from ..authz import position_applies_to_department
from ..db import get_db
from ..departments import department_choices
from ..permission_catalog import (
    explain_user_permissions, has_permission, invalidate_permission_cache,
    normalize_rules, permission_explanation, rule_validation_errors,
    serialize_rules, user_permission_keys,
)
from ..template_vars import company_field_labels
from ..dictionaries import dict_options
from ..utils import hash_password, log_action, now_str, safe_upload_path
from ._helpers import (
    allow_ticket, api_bp, api_login_required, api_permission_required,
    arg, arg_int, as_list, body, fail, ok, resolve_user, revoke_tokens,
)

PER_PAGE = 50


# ---------------------------------------------------------------------------
# Privilege-escalation guards for user / position / department management.
# Only role=admin is unrestricted; every other manager may only hand out
# permissions they already hold and may not touch higher-privileged accounts.
# ---------------------------------------------------------------------------
def _target_manage_error(db, caller, target):
    """Return an error message when ``caller`` must not manage ``target``."""
    if caller["role"] == "admin" or target["id"] == caller["id"]:
        return None
    if target["role"] == "admin":
        return "只有管理员可以操作管理员账号。"
    caller_keys = user_permission_keys(db, caller)
    target_keys = user_permission_keys(db, target)
    if not target_keys.issubset(caller_keys):
        return "不能操作权限高于自己的账号。"
    return None


def _assignment_escalation_error(db, caller, role, department_id, position_id,
                                 rules):
    """Return an error message when the new assignment exceeds caller rights."""
    if caller["role"] == "admin":
        return None
    if role == "admin":
        return "只有管理员可以设置管理员角色。"
    caller_keys = user_permission_keys(db, caller)
    for entry in normalize_rules(rules):
        if not entry.startswith("!") and entry not in caller_keys:
            return "不能分配超出自身权限范围的权限。"
    explanation = permission_explanation(
        db, role, department_id=department_id, position_id=position_id,
        user_rules=rules,
    )
    over = [key for key in explanation["effective_keys"] if key not in caller_keys]
    if over:
        return "不能分配超出自身权限范围的权限。"
    return None


# ---------------------------------------------------------------------------
# Users
# ---------------------------------------------------------------------------
@api_bp.get("/admin/users")
@api_permission_required("menu_users", "user_manage")
def list_users():
    db = get_db()
    rows = db.execute(
        """SELECT u.id, u.username, u.display_name, u.role, u.department,
                  u.department_id, u.position_id, u.permissions, u.gender,
                  u.original_location, u.email, u.is_active, u.created_at,
                  d.name AS dept_name, p.name AS position_name
             FROM user u
             LEFT JOIN department d ON d.id = u.department_id
             LEFT JOIN position p ON p.id = u.position_id
            ORDER BY u.id"""
    ).fetchall()
    items = []
    for row in rows:
        item = dict(row)
        item["permissions"] = normalize_rules(item.get("permissions"))
        items.append(item)
    return ok({
        "items": items,
        "roles": [{"value": role, "label": role} for role in VALID_ROLES],
        "departments": [
            {"id": row["id"], "name": row["name"], "parent_id": row["parent_id"],
             "depth": depth, "label": ("　" * depth) + row["name"]}
            for row, depth in department_choices(db, include_inactive=False)
        ],
        "positions": as_list(db.execute(
            """SELECT p.id, p.name, p.department_id, p.scope,
                      d.name AS department_name
                 FROM position p
                 LEFT JOIN department d ON d.id = p.department_id
                WHERE p.is_active = 1
                ORDER BY p.sort_order, p.name"""
        ).fetchall()),
        "genders": dict_options(db, "gender"),
    })


@api_bp.get("/admin/users/<int:user_id>")
@api_permission_required("menu_users", "user_manage")
def user_detail(user_id):
    db = get_db()
    user = db.execute("SELECT * FROM user WHERE id = ?", (user_id,)).fetchone()
    if user is None:
        return fail("用户不存在。", 404)
    payload = dict(user)
    payload.pop("password_hash", None)
    payload["permissions"] = normalize_rules(payload.get("permissions"))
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
    position_id = payload.get("position_id")
    try:
        position_id = int(position_id) if position_id not in (None, "", "null") else None
    except (TypeError, ValueError):
        position_id = None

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

    if position_id:
        position = db.execute(
            """SELECT p.id, p.name, p.department_id, p.scope,
                      d.name AS department_name
                 FROM position p
                 LEFT JOIN department d ON d.id = p.department_id
                WHERE p.id = ?""",
            (position_id,),
        ).fetchone()
        if position is None:
            errors.append("请选择有效的岗位。")
        elif not position_applies_to_department(db, position, department_id):
            owner = position["department_name"] or "所属部门"
            errors.append(
                f"岗位「{position['name']}」属于「{owner}」，仅适用于该部门及其下级部门，"
                "与所选部门不一致，请重新选择岗位。"
            )

    gender = (payload.get("gender") or "").strip() or None
    if gender and gender not in {
        row["value"] for row in dict_options(db, "gender", include_inactive=True)
    }:
        errors.append("请选择有效的性别选项。")

    email = (payload.get("email") or "").strip() or None
    # Shared format rules (username / email / display_name / text length).
    from ..validators import validate_fields
    validate_fields(
        {key: value for key, value in payload.items() if key != "password"},
        errors=errors,
        labels={"email": "邮箱", "username": "用户名"},
    )
    errors.extend(rule_validation_errors(payload.get("permissions")))

    return errors, {
        "username": username,
        "display_name": display_name,
        "role": role,
        "password": password,
        "department": department,
        "department_id": department_id,
        "position_id": position_id,
        "gender": gender,
        "original_location": (payload.get("original_location") or "").strip() or None,
        "email": email,
        "permissions": serialize_rules(payload.get("permissions")),
    }


@api_bp.post("/admin/users")
@api_permission_required("user_manage")
def create_user():
    db = get_db()
    payload = body()
    caller = resolve_user()
    errors, values = _validate_user(db, payload)
    if errors:
        return fail("提交的信息有误。", 422, errors)
    escalation = _assignment_escalation_error(
        db, caller, values["role"], values["department_id"],
        values["position_id"], values["permissions"],
    )
    if escalation:
        return fail(escalation, 403)

    db.execute(
        """INSERT INTO user
             (username, password_hash, display_name, role, department,
              department_id, position_id, permissions, gender, original_location,
              email, is_active, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)""",
        (values["username"], hash_password(values["password"]),
         values["display_name"], values["role"], values["department"],
         values["department_id"], values["position_id"], values["permissions"],
         values["gender"], values["original_location"], values["email"], now_str()),
    )
    db.commit()
    invalidate_permission_cache()
    log_action("user", "create",
               detail=f"创建用户 {values['username']}（{values['role']}）")
    return ok({"username": values["username"]},
              message=f"用户 {values['username']} 已创建。")


@api_bp.put("/admin/users/<int:user_id>")
@api_permission_required("user_manage")
def update_user(user_id):
    db = get_db()
    caller = resolve_user()
    user = db.execute("SELECT * FROM user WHERE id = ?", (user_id,)).fetchone()
    if user is None:
        return fail("用户不存在。", 404)
    target_error = _target_manage_error(db, caller, user)
    if target_error:
        return fail(target_error, 403)

    payload = body()
    errors, values = _validate_user(db, payload, user=user)
    if errors:
        return fail("提交的信息有误。", 422, errors)

    # Non-admins may not change their own role / personal permission rules;
    # combined with the assignment guard below this closes the self-escalation
    # path (including moving oneself into a more permissive department).
    if caller["id"] == user["id"] and caller["role"] != "admin":
        role_changed = values["role"] != user["role"]
        old_rules = set(normalize_rules(user["permissions"]))
        new_rules = set(normalize_rules(values["permissions"]))
        if role_changed or old_rules != new_rules:
            return fail("不能修改自己的角色或权限。", 403)
    escalation = _assignment_escalation_error(
        db, caller, values["role"], values["department_id"],
        values["position_id"], values["permissions"],
    )
    if escalation:
        return fail(escalation, 403)

    if values["password"]:
        db.execute(
            """UPDATE user SET display_name = ?, role = ?, password_hash = ?,
                    department = ?, department_id = ?, position_id = ?,
                    permissions = ?, gender = ?, original_location = ?, email = ?
                  WHERE id = ?""",
            (values["display_name"], values["role"],
             hash_password(values["password"]), values["department"],
             values["department_id"], values["position_id"], values["permissions"],
             values["gender"], values["original_location"], values["email"], user_id),
        )
    else:
        db.execute(
            """UPDATE user SET display_name = ?, role = ?,
                    department = ?, department_id = ?, position_id = ?,
                    permissions = ?, gender = ?, original_location = ?, email = ?
                  WHERE id = ?""",
            (values["display_name"], values["role"], values["department"],
             values["department_id"], values["position_id"], values["permissions"],
             values["gender"], values["original_location"], values["email"], user_id),
        )
    db.commit()
    if values["password"]:
        revoke_tokens(user_id)
    invalidate_permission_cache(user_id)
    log_action("user", "update", object_id=user_id,
               detail=f"编辑用户 {user['username']}（{values['role']}）")
    return ok({"id": user_id}, message=f"用户 {user['username']} 已更新。")


@api_bp.post("/admin/users/<int:user_id>/toggle")
@api_permission_required("user_manage")
def toggle_user(user_id):
    db = get_db()
    caller = resolve_user()
    user = db.execute("SELECT * FROM user WHERE id = ?", (user_id,)).fetchone()
    if user is None:
        return fail("用户不存在。", 404)
    if user["id"] == caller["id"]:
        return fail("不能停用当前登录账号。", 409)
    target_error = _target_manage_error(db, caller, user)
    if target_error:
        return fail(target_error, 403)
    db.execute(
        "UPDATE user SET is_active = ? WHERE id = ?",
        (0 if user["is_active"] else 1, user_id),
    )
    revoke_tokens(user_id)
    invalidate_permission_cache(user_id)
    log_action("user", "update", object_id=user_id,
               detail=f"用户 {user['username']} 启用状态变更")
    return ok({"is_active": not bool(user["is_active"])}, message="用户状态已更新。")


@api_bp.post("/admin/users/<int:user_id>/reset-password")
@api_permission_required("user_manage")
def reset_password(user_id):
    db = get_db()
    caller = resolve_user()
    user = db.execute("SELECT * FROM user WHERE id = ?", (user_id,)).fetchone()
    if user is None:
        return fail("用户不存在。", 404)
    target_error = _target_manage_error(db, caller, user)
    if target_error:
        return fail(target_error, 403)
    new_password = (body().get("new_password") or "").strip()
    if len(new_password) < 6:
        return fail("新密码至少 6 位。", 422)
    db.execute(
        "UPDATE user SET password_hash = ? WHERE id = ?",
        (hash_password(new_password), user_id),
    )
    revoke_tokens(user_id)
    invalidate_permission_cache(user_id)
    log_action("user", "update", object_id=user_id,
               detail=f"重置用户 {user['username']} 的密码")
    return ok({"message": "密码已重置。"})


@api_bp.get("/admin/users/<int:user_id>/permissions")
@api_permission_required("user_manage")
def user_permissions(user_id):
    """Explain the effective permissions of one user with per-layer sources."""
    db = get_db()
    user = db.execute("SELECT * FROM user WHERE id = ?", (user_id,)).fetchone()
    if user is None:
        return fail("用户不存在。", 404)
    explanation = explain_user_permissions(db, user)
    return ok({
        "user": {
            "id": user["id"],
            "username": user["username"],
            "display_name": user["display_name"],
            "role": user["role"],
            "department": user["department"],
        },
        **explanation,
    })


@api_bp.post("/admin/permissions/preview")
@api_permission_required("user_manage")
def preview_permissions():
    """Resolve permissions for a hypothetical role / department / position.

    Accepts optional rule overrides so unsaved editor changes can be checked
    before saving.
    """
    db = get_db()
    payload = body() or {}

    for field_name, label in (
        ("permissions", "个人权限"),
        ("department_permissions", "部门规则"),
        ("position_permissions", "岗位规则"),
    ):
        if field_name in payload:
            rule_errors = rule_validation_errors(payload.get(field_name))
            if rule_errors:
                return fail(f"{label}有误。", 422, rule_errors)

    def opt_int(value):
        try:
            return int(value) if value not in (None, "", "null", 0, "0") else None
        except (TypeError, ValueError):
            return None

    explanation = permission_explanation(
        db,
        (payload.get("role") or "business").strip(),
        department_id=opt_int(payload.get("department_id")),
        position_id=opt_int(payload.get("position_id")),
        user_rules=payload.get("permissions") if "permissions" in payload else None,
        department_rules=(payload.get("department_permissions")
                          if "department_permissions" in payload else None),
        position_rules=(payload.get("position_permissions")
                        if "position_permissions" in payload else None),
    )
    return ok(explanation)


# ---------------------------------------------------------------------------
# Audit log
# ---------------------------------------------------------------------------
@api_bp.get("/admin/logs")
@api_permission_required("logs_view")
def logs():
    db = get_db()
    page = max(1, arg_int("page", 1) or 1)
    page_size = max(1, min(arg_int("page_size", PER_PAGE) or PER_PAGE, 200))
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
        params + [page_size, (page - 1) * page_size],
    ).fetchall()
    return ok({
        "items": as_list(rows),
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": max(1, (total + page_size - 1) // page_size),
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
# PDF conversion diagnostics
# ---------------------------------------------------------------------------
@api_bp.get("/admin/pdf-engine")
@api_permission_required("menu_company", "company_manage")
def pdf_engine_status():
    """Report which layout engine converts Word bodies to PDF right now."""
    from ..docx_to_pdf import describe

    return ok(describe())


# ---------------------------------------------------------------------------
# Company profile (fixed template variables)
# ---------------------------------------------------------------------------
@api_bp.get("/settings/company")
@api_login_required
def get_company_profile():
    """Return the company profile with least privilege.

    Authors need the full profile to auto-fill template variables, and company
    managers need it to edit. Viewers/approvers only need the name (for labels)
    and must not receive bank accounts, credit code or legal-person details —
    this mirrors the /api/meta/bootstrap minimisation (M-7).
    """
    db = get_db()
    user = resolve_user()
    perm_keys = user_permission_keys(db, user)
    can_manage = "company_manage" in perm_keys
    authoring = bool(perm_keys & {
        "contract_create", "contract_edit", "contract_external",
        "contract_signed_entry", "template_manage", "menu_templates",
        "menu_company",
    })
    profile = read_company(db)
    if not (can_manage or authoring):
        profile = {"company_name": profile.get("company_name", "")}
    return ok({
        "company": profile,
        "fields": company_field_labels(),
        "has_seal": company_has_seal(db),
        "can_manage": can_manage,
    })


@api_bp.put("/settings/company")
@api_permission_required("company_manage")
def save_company_profile():
    from ..validators import validate_profile_fields
    db = get_db()
    user = resolve_user()
    payload = body() or {}
    errors = validate_profile_fields(payload)
    if errors:
        return fail("提交的信息有误。", 422, errors)
    values = save_company(db, payload, user["id"])
    log_action("settings", "update", detail="更新本公司信息")
    return ok({"company": values}, message="本公司信息已保存。")


# ---------------------------------------------------------------------------
# Company electronic seal (stamped onto generated contract PDFs)
# ---------------------------------------------------------------------------
@api_bp.get("/settings/company/seal")
@allow_ticket("preview", lambda: "s:seal")
@api_permission_required("company_manage")
def download_company_seal():
    """Return the uploaded company seal image (company managers only)."""
    absolute = company_seal_file()
    if not absolute:
        return fail("尚未上传电子印章。", 404)
    ext = absolute.rsplit(".", 1)[-1].lower()
    mimetype = "image/jpeg" if ext in ("jpg", "jpeg") else "image/png"
    log_action("settings", "view_seal", detail="查看公司电子印章原图")
    return send_file(absolute, mimetype=mimetype, as_attachment=False)


@api_bp.post("/settings/company/seal")
@api_permission_required("company_manage")
def upload_company_seal():
    """Upload or replace our company's electronic seal image (PNG/JPG)."""
    db = get_db()
    user = resolve_user()
    upload = request.files.get("file")
    if upload is None or not (upload.filename or "").strip():
        return fail("请选择电子印章图片。", 422)
    ext = upload.filename.rsplit(".", 1)[-1].lower() if "." in upload.filename else ""
    if ext not in SEAL_EXTENSIONS:
        return fail("印章图片仅支持 PNG / JPG 格式。", 422)
    data = upload.read()
    if not data:
        return fail("印章图片内容为空。", 422)
    if len(data) > 2 * 1024 * 1024:
        return fail("印章图片不能超过 2MB。", 422)
    try:
        import pymupdf

        pix = pymupdf.Pixmap(data)
        if pix.colorspace is None or not pix.width or not pix.height:
            raise ValueError("invalid image")
    except Exception:
        return fail("无法识别该图片，请上传有效的 PNG / JPG 文件。", 422)

    relative = f"seal/{uuid.uuid4().hex}.{ext}"
    absolute = safe_upload_path(relative)
    if not absolute:
        return fail("印章存储路径无效。", 400)
    os.makedirs(os.path.dirname(absolute), exist_ok=True)
    with open(absolute, "wb") as handle:
        handle.write(data)

    old = read_company_seal_path(db)
    save_company_seal_path(db, relative, user["id"])
    if old and old != relative:
        old_abs = safe_upload_path(old)
        if old_abs:
            try:
                os.remove(old_abs)
            except OSError:
                pass
    log_action("settings", "update_seal", detail="上传/更新公司电子印章")
    return ok({"has_seal": True}, message="电子印章已保存。")


@api_bp.delete("/settings/company/seal")
@api_permission_required("company_manage")
def delete_company_seal():
    db = get_db()
    user = resolve_user()
    old = read_company_seal_path(db)
    save_company_seal_path(db, "", user["id"])
    if old:
        old_abs = safe_upload_path(old)
        if old_abs:
            try:
                os.remove(old_abs)
            except OSError:
                pass
    log_action("settings", "delete_seal", detail="移除公司电子印章")
    return ok({"has_seal": False}, message="电子印章已移除。")


# ---------------------------------------------------------------------------
# E-mail settings
# ---------------------------------------------------------------------------
@api_bp.get("/admin/email-settings")
@api_permission_required("email_manage")
def get_email_settings():
    from ..reminders import get_email_settings as read_settings

    settings = read_settings(current_app)
    payload = dict(settings)
    # Never leak the stored password back to the browser.
    payload["smtp_password"] = ""
    payload["has_password"] = bool(settings.get("smtp_password"))
    return ok({"settings": payload})


def _validate_email_settings(payload):
    """Shared format checks for SMTP / recipient inputs."""
    from ..validators import validate_fields

    labels = {
        "smtp_from": "发件邮箱", "smtp_host": "SMTP 服务器地址",
        "smtp_port": "SMTP 端口", "reminder_recipients": "提醒收件人",
        "test_recipient": "测试收件邮箱",
    }
    return validate_fields(payload, labels=labels)


@api_bp.put("/admin/email-settings")
@api_permission_required("email_manage")
def save_email_settings():
    from ..reminders import get_email_settings as read_settings

    payload = body() or {}
    errors = _validate_email_settings(payload)
    if errors:
        return fail("提交的信息有误，请检查。", 422, errors)
    previous = read_settings(current_app)
    values = _settings_from_form(_form_proxy(payload), previous)
    _save_settings(values)
    log_action("settings", "update", detail="更新邮件/SMTP 设置")
    return ok({"message": "邮件设置已保存。"})


@api_bp.post("/admin/email-settings/test")
@api_permission_required("email_manage")
def test_email_settings():
    from ..reminders import get_email_settings as read_settings, parse_recipients, send_email

    payload = body() or {}
    errors = _validate_email_settings(payload)
    if errors:
        return fail("提交的信息有误，请检查。", 422, errors)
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
        if value is None:
            return "" if default is None else default
        # el-input-number sends a JSON number (smtp_port); the legacy helper
        # expects a string-like form value, so normalise non-text values here.
        if not isinstance(value, str):
            return str(value)
        return value
