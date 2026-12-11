"""Contract ledger, detail, lifecycle actions and Excel export."""
from datetime import date, timedelta
from io import BytesIO

from flask import request, send_file
from openpyxl import Workbook

from ..contracts import (
    SORT_OPTIONS,
    STATUS_LABELS,
    _build_filters,
    _check_contract_enums,
    _check_group,
    _department_id,
    _query_contracts,
    auto_original_location,
)
from ..approvals import create_approval_instance
from ..db import get_db
from ..dictionaries import dict_default, dict_label, dict_options
from ..files import has_current_sealed_scan, save_contract_file
from ..groups import active_group_names, group_choices
from ..notifications import (
    clear_todos_for_contract, read_recipient_selection, resolve_recipient_ids,
)
from ..permissions import (
    can_edit_contract, can_manage_contract, can_view_contract,
)
from ..utils import (
    generate_contract_no, log_action, now_str, parse_amount, parse_form_date,
    validate_date_order,
)
from ._helpers import (
    api_bp, api_login_required, api_role_required, arg, arg_int, as_dict, as_list,
    body, fail, load_contract, ok, resolve_user,
)

PER_PAGE = 20
FORM_FIELDS = (
    "title", "contract_type", "counterparty", "amount", "currency",
    "start_date", "signed_date", "end_date", "department", "template_id",
    "group_name", "remark", "signer",
)


def _form(payload):
    """Normalise a JSON body into the string form the validators expect."""
    return {
        key: "" if payload.get(key) is None else str(payload.get(key)).strip()
        for key in FORM_FIELDS
    }


def _int_or_none(value):
    try:
        return int(value) if value not in (None, "", "null") else None
    except (TypeError, ValueError):
        return None


def _validate(db, form, contract=None):
    errors = []
    title = form["title"]
    counterparty = form["counterparty"]
    if not (title and counterparty):
        errors.append("标题和相对方均为必填项。")

    contract_type, currency = _check_contract_enums(db, form, errors, current=contract)
    amount = parse_amount(form["amount"], errors)
    start_date = parse_form_date(form["start_date"], "开始日期", errors)
    signed_date = parse_form_date(form["signed_date"], "签订日期", errors)
    end_date = parse_form_date(form["end_date"], "结束日期", errors)
    validate_date_order(start_date, signed_date, end_date, errors)

    selected_group = form["group_name"]
    allowed = active_group_names(db)
    if contract is not None and contract["group_name"]:
        allowed.add(contract["group_name"])
    _check_group(selected_group, allowed, errors)

    return {
        "errors": errors,
        "title": title,
        "counterparty": counterparty,
        "contract_type": contract_type,
        "currency": currency,
        "amount": amount,
        "start_date": start_date,
        "signed_date": signed_date,
        "end_date": end_date,
        "group_name": selected_group or None,
        "department": form["department"] or None,
        "template_id": _int_or_none(form["template_id"]),
        "remark": form["remark"] or None,
    }


# ---------------------------------------------------------------------------
# List / detail
# ---------------------------------------------------------------------------
@api_bp.get("/contracts")
@api_login_required
def list_contracts():
    user = resolve_user()
    page = max(1, arg_int("page", 1) or 1)
    where, params, filters = _build_filters(user, request.args)
    rows, total, total_pages = _query_contracts(
        where, params, page, sort=filters["sort"]
    )
    db = get_db()
    return ok({
        "items": as_list(rows),
        "total": total,
        "page": page,
        "total_pages": total_pages,
        "filters": filters,
        "active_filters": {
            key: value for key, value in filters.items()
            if value and not (key == "sort" and value == "updated_desc")
        },
        "types": dict_options(db, "contract_type", include_inactive=True),
        "groups": [
            {"id": row["id"], "name": row["name"], "is_active": bool(row["is_active"])}
            for row in group_choices(db, current=filters["group_name"],
                                     include_inactive=True)
        ],
    })


@api_bp.get("/contracts/<int:contract_id>")
@api_login_required
def contract_detail(contract_id):
    contract, error = load_contract(contract_id)
    if error:
        return error

    db = get_db()
    user = resolve_user()
    files = db.execute(
        """SELECT f.*, u.display_name AS uploader_name
             FROM contract_file f
             LEFT JOIN user u ON u.id = f.uploaded_by
            WHERE f.contract_id = ? AND f.deleted_at IS NULL
            ORDER BY f.file_category, f.file_type, f.version_no DESC""",
        (contract_id,),
    ).fetchall()
    instance = db.execute(
        "SELECT * FROM approval_instance WHERE contract_id = ? ORDER BY id DESC LIMIT 1",
        (contract_id,),
    ).fetchone()
    nodes = []
    if instance:
        nodes = db.execute(
            """SELECT n.*, u.display_name AS approver_name
                 FROM approval_node n
                 LEFT JOIN user u ON u.id = n.approver_id
                WHERE n.instance_id = ?
                ORDER BY n.node_order, n.id DESC""",
            (instance["id"],),
        ).fetchall()
    logs = db.execute(
        """SELECT l.*, u.display_name AS operator_name
             FROM operation_log l
             LEFT JOIN user u ON u.id = l.operator_id
            WHERE l.contract_id = ?
            ORDER BY l.id DESC LIMIT 50""",
        (contract_id,),
    ).fetchall()
    managers = db.execute(
        """SELECT cm.user_id, cm.granted_at, u.display_name, u.username, u.department
             FROM contract_manager cm
             JOIN user u ON u.id = cm.user_id
            WHERE cm.contract_id = ?
            ORDER BY cm.granted_at""",
        (contract_id,),
    ).fetchall()
    owner = db.execute(
        "SELECT display_name FROM user WHERE id = ?", (contract["owner_id"],)
    ).fetchone()

    days_left = None
    if contract["end_date"] and contract["status"] not in ("archived", "terminated"):
        try:
            days_left = (date.fromisoformat(contract["end_date"]) - date.today()).days
        except ValueError:
            pass

    privileged = user["role"] in ("admin", "legal")
    editable = contract["status"] not in ("archived", "terminated")
    can_manage = can_manage_contract(user, contract)

    notify_recipients = []
    if instance is not None:
        saved_ids, saved_emails, saved_message = read_recipient_selection(instance)
        notify_recipients = [
            {"id": row["id"], "display_name": row["display_name"]}
            for row in resolve_recipient_ids(db, saved_ids)
        ]

    return ok({
        "contract": dict(contract),
        "owner_name": owner["display_name"] if owner else None,
        "notify_recipients": notify_recipients,
        "type_label": dict_label(db, "contract_type", contract["contract_type"]),
        "days_left": days_left,
        "files": as_list(files),
        "instance": as_dict(instance),
        "nodes": as_list(nodes),
        "logs": as_list(logs),
        "managers": as_list(managers),
        "users": as_list(db.execute(
            "SELECT id, username, display_name, department FROM user "
            "WHERE is_active = 1 ORDER BY display_name"
        ).fetchall()),
        "has_sealed": has_current_sealed_scan(contract_id),
        "permissions": {
            "editable": editable,
            "privileged": privileged,
            "can_manage": can_manage,
            "can_edit": can_edit_contract(user, contract),
            "can_grant": (privileged or contract["owner_id"] == user["id"]) and editable,
            "can_write_files": editable and (can_manage or privileged),
            "can_submit": contract["status"] == "draft" and (can_manage or privileged),
            "can_sign": (contract["status"] == "approved"
                         and (can_manage or privileged)),
            "can_archive": contract["status"] == "signed" and privileged,
            "can_terminate": editable and privileged,
        },
    })


# ---------------------------------------------------------------------------
# Create / update
# ---------------------------------------------------------------------------
@api_bp.post("/contracts")
@api_role_required("business", "legal")
def create_contract():
    db = get_db()
    user = resolve_user()
    form = _form(body())
    result = _validate(db, form)
    if result["errors"]:
        return fail("提交的信息有误，请检查。", 422, result["errors"])

    now = now_str()
    contract_no = generate_contract_no(db)
    location = auto_original_location(user)
    cursor = db.execute(
        """INSERT INTO contract
             (contract_no, title, contract_type, counterparty, amount, currency,
              start_date, signed_date, end_date, owner_id, department, department_id,
              template_id, group_name, status, original_location, remark,
              created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'draft', ?, ?, ?, ?)""",
        (
            contract_no, result["title"], result["contract_type"],
            result["counterparty"], result["amount"], result["currency"],
            result["start_date"], result["signed_date"], result["end_date"],
            user["id"],
            result["department"] or user["department"],
            _department_id(db, result["department"] or user["department"]),
            result["template_id"], result["group_name"], location,
            result["remark"], now, now,
        ),
    )
    contract_id = cursor.lastrowid
    db.commit()
    log_action("contract", "create", object_id=contract_id,
               contract_id=contract_id, detail=f"创建合同 {contract_no}")
    return ok({"id": contract_id, "contract_no": contract_no}, message="合同已创建。")


@api_bp.put("/contracts/<int:contract_id>")
@api_login_required
def update_contract(contract_id):
    contract, error = load_contract(contract_id, action="edit")
    if error:
        return error

    db = get_db()
    form = _form(body())
    result = _validate(db, form, contract=contract)
    if result["errors"]:
        return fail("提交的信息有误，请检查。", 422, result["errors"])

    location = contract["original_location"]
    if not location:
        owner = db.execute(
            "SELECT * FROM user WHERE id = ?", (contract["owner_id"],)
        ).fetchone()
        location = auto_original_location(owner) if owner else None

    db.execute(
        """UPDATE contract SET
             title = ?, contract_type = ?, counterparty = ?, amount = ?,
             currency = ?, start_date = ?, signed_date = ?, end_date = ?,
             department = ?, department_id = ?, template_id = ?, group_name = ?,
             original_location = ?, remark = ?, updated_at = ?
           WHERE id = ?""",
        (
            result["title"], result["contract_type"], result["counterparty"],
            result["amount"], result["currency"], result["start_date"],
            result["signed_date"], result["end_date"], result["department"],
            _department_id(db, result["department"]), result["template_id"],
            result["group_name"], location, result["remark"], now_str(), contract_id,
        ),
    )
    db.commit()
    log_action("contract", "update", object_id=contract_id,
               contract_id=contract_id, detail="编辑合同基本信息")
    return ok({"id": contract_id}, message="合同已更新。")


@api_bp.post("/contracts/external")
@api_role_required("business", "legal")
def create_external_contract():
    """Register an already-signed contract that was drafted outside the system."""
    db = get_db()
    user = resolve_user()
    form = _form(request.form)
    errors = []
    raw_signed = form["signed_date"]
    raw_end = form["end_date"]
    if not (form["title"] and form["counterparty"] and raw_signed and raw_end):
        errors.append("标题、相对方、签订日期和到期日期均为必填项。")
    contract_type, currency = _check_contract_enums(db, form, errors)
    signed_date = parse_form_date(raw_signed, "签订日期", errors)
    end_date = parse_form_date(raw_end, "到期日期", errors)
    amount = parse_amount(form["amount"], errors)
    validate_date_order(None, signed_date, end_date, errors)
    _check_group(form["group_name"], active_group_names(db), errors)
    if errors:
        return fail("提交的信息有误，请检查。", 422, errors)

    sealed = request.files.get("sealed_scan")
    has_sealed = bool(sealed and sealed.filename)
    status = "signed" if has_sealed else "approved"
    now = now_str()
    contract_no = generate_contract_no(db)
    location = auto_original_location(user)
    cursor = db.execute(
        """INSERT INTO contract
             (contract_no, title, contract_type, counterparty, amount, currency,
              start_date, end_date, owner_id, department, department_id, template_id,
              source, group_name, status, signed_date, signer,
              original_location, remark, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL,
                   'external', ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            contract_no, form["title"], contract_type, form["counterparty"],
            amount, currency, form["start_date"] or None, end_date,
            user["id"], form["department"] or user["department"],
            _department_id(db, form["department"] or user["department"]),
            form["group_name"] or None, status, signed_date,
            form["signer"] or user["display_name"], location,
            form["remark"] or None, now, now,
        ),
    )
    contract_id = cursor.lastrowid
    warnings = []
    if has_sealed:
        _fid, upload_error = save_contract_file(
            contract_id, sealed, "sealed_scan", "main", "外部合同盖章件"
        )
        if upload_error:
            warnings.append(f"合同已登记，但盖章件上传失败：{upload_error}")
    attachment = request.files.get("attachment")
    if attachment and attachment.filename:
        _fid, upload_error = save_contract_file(
            contract_id, attachment, "attachment", None, None
        )
        if upload_error:
            warnings.append(f"附件上传失败：{upload_error}")

    db.commit()
    log_action("contract", "register_external", object_id=contract_id,
               contract_id=contract_id,
               detail=f"登记外部合同 {contract_no}（{form['counterparty']}），状态 {status}")
    return ok({
        "id": contract_id,
        "contract_no": contract_no,
        "status": status,
        "warnings": warnings,
    }, message="外部合同已登记。")


# ---------------------------------------------------------------------------
# Lifecycle
# ---------------------------------------------------------------------------
@api_bp.post("/contracts/<int:contract_id>/submit")
@api_login_required
def submit_contract(contract_id):
    contract, error = load_contract(contract_id)
    if error:
        return error
    user = resolve_user()
    db = get_db()
    if not (can_manage_contract(user, contract) or user["role"] in ("admin", "legal")):
        return fail("你没有权限提交这份合同。", 403)
    if contract["status"] != "draft":
        return fail("只有草稿状态的合同可以提交审批。", 409)

    instance_id = create_approval_instance(contract_id)
    if not instance_id:
        return fail("审批链未配置有效审批人，请联系管理员。", 409)

    db.execute(
        "UPDATE contract SET status = 'approving', updated_at = ? WHERE id = ?",
        (now_str(), contract_id),
    )
    db.commit()
    log_action("contract", "submit", object_id=contract_id,
               contract_id=contract_id, detail="提交审批")
    return ok({"status": "approving"}, message="已提交审批。")


@api_bp.post("/contracts/<int:contract_id>/sign")
@api_login_required
def sign_contract(contract_id):
    contract, error = load_contract(contract_id)
    if error:
        return error
    user = resolve_user()
    db = get_db()
    if user["role"] not in ("admin", "legal") and not can_manage_contract(user, contract):
        return fail("你没有权限操作这份合同。", 403)
    if contract["status"] != "approved":
        return fail("只有已通过的合同可以标记为已签署。", 409)
    if not has_current_sealed_scan(contract_id):
        return fail("请先上传当前有效的已盖章扫描件。", 409)

    payload = body()
    signed_date = (payload.get("signed_date") or "").strip() or date.today().isoformat()
    signer = (payload.get("signer") or "").strip() or user["display_name"]
    db.execute(
        """UPDATE contract SET status = 'signed', signed_date = ?, signer = ?,
                updated_at = ? WHERE id = ?""",
        (signed_date, signer, now_str(), contract_id),
    )
    db.commit()
    log_action("contract", "sign", object_id=contract_id,
               contract_id=contract_id, detail=f"标记已签署，签署人 {signer}")
    return ok({"status": "signed"}, message="合同已标记为已签署。")


@api_bp.post("/contracts/<int:contract_id>/archive")
@api_role_required("legal")
def archive_contract(contract_id):
    contract, error = load_contract(contract_id)
    if error:
        return error
    if contract["status"] != "signed":
        return fail("只有已签署的合同可以归档。", 409)
    db = get_db()
    db.execute(
        "UPDATE contract SET status = 'archived', updated_at = ? WHERE id = ?",
        (now_str(), contract_id),
    )
    db.commit()
    log_action("contract", "archive", object_id=contract_id,
               contract_id=contract_id, detail="归档合同")
    return ok({"status": "archived"}, message="合同已归档，之后为只读。")


@api_bp.post("/contracts/<int:contract_id>/terminate")
@api_role_required("legal")
def terminate_contract(contract_id):
    contract, error = load_contract(contract_id)
    if error:
        return error
    if contract["status"] in ("archived", "terminated"):
        return fail("该合同已归档或已终止，不能重复操作。", 409)
    reason = (body().get("reason") or "").strip() or "无"
    db = get_db()
    db.execute(
        "UPDATE contract SET status = 'terminated', updated_at = ? WHERE id = ?",
        (now_str(), contract_id),
    )
    db.commit()
    # A contract may be terminated while an approval flow is still pending;
    # drop any unread todo reminders so they don't linger for approvers.
    clear_todos_for_contract(db, contract_id)
    log_action("contract", "terminate", object_id=contract_id,
               contract_id=contract_id, detail=f"终止合同，原因：{reason}")
    return ok({"status": "terminated"}, message="合同已终止。")


# ---------------------------------------------------------------------------
# Managers
# ---------------------------------------------------------------------------
@api_bp.post("/contracts/<int:contract_id>/managers")
@api_login_required
def add_manager(contract_id):
    db = get_db()
    user = resolve_user()
    contract = db.execute(
        "SELECT * FROM contract WHERE id = ?", (contract_id,)
    ).fetchone()
    if contract is None:
        return fail("合同不存在。", 404)
    if user["role"] not in ("admin", "legal") and contract["owner_id"] != user["id"]:
        return fail("你没有权限修改管理人。", 403)
    if contract["status"] in ("archived", "terminated"):
        return fail("合同已归档或终止，不能修改管理人。", 409)

    username = (body().get("username") or "").strip()
    target = db.execute(
        "SELECT * FROM user WHERE username = ? AND is_active = 1", (username,)
    ).fetchone()
    if target is None:
        return fail("未找到该用户，请检查用户名。", 404)
    if target["id"] == contract["owner_id"]:
        return fail("发起人本身已拥有管理权限，无需添加。", 409)

    db.execute(
        """INSERT OR IGNORE INTO contract_manager
             (contract_id, user_id, granted_by, granted_at)
           VALUES (?, ?, ?, ?)""",
        (contract_id, target["id"], user["id"], now_str()),
    )
    db.commit()
    log_action("contract", "grant_manager", object_id=contract_id,
               contract_id=contract_id,
               detail=f"授权 {target['display_name']} 管理该合同")
    return ok({"message": f"已授权 {target['display_name']} 管理该合同。"})


@api_bp.delete("/contracts/<int:contract_id>/managers/<int:user_id>")
@api_login_required
def remove_manager(contract_id, user_id):
    db = get_db()
    user = resolve_user()
    contract = db.execute(
        "SELECT * FROM contract WHERE id = ?", (contract_id,)
    ).fetchone()
    if contract is None:
        return fail("合同不存在。", 404)
    if user["role"] not in ("admin", "legal") and contract["owner_id"] != user["id"]:
        return fail("你没有权限修改管理人。", 403)
    if contract["status"] in ("archived", "terminated"):
        return fail("合同已归档或终止，不能修改管理人。", 409)

    row = db.execute(
        """SELECT cm.*, u.display_name FROM contract_manager cm
             JOIN user u ON u.id = cm.user_id
            WHERE cm.contract_id = ? AND cm.user_id = ?""",
        (contract_id, user_id),
    ).fetchone()
    if row is None:
        return fail("该用户不是合同管理人。", 404)
    db.execute(
        "DELETE FROM contract_manager WHERE contract_id = ? AND user_id = ?",
        (contract_id, user_id),
    )
    db.commit()
    log_action("contract", "revoke_manager", object_id=contract_id,
               contract_id=contract_id,
               detail=f"取消 {row['display_name']} 的合同管理权限")
    return ok({"message": "已取消该用户的管理权限。"})


# ---------------------------------------------------------------------------
# Group summary + export
# ---------------------------------------------------------------------------
@api_bp.get("/contracts/group-summary")
@api_login_required
def group_summary():
    from ..permissions import visible_contract_where

    db = get_db()
    user = resolve_user()
    scope_sql, scope_params = visible_contract_where(user)
    today = date.today().isoformat()
    soon = (date.today() + timedelta(days=30)).isoformat()
    agg = {
        row["group_label"]: row
        for row in db.execute(
            f"""SELECT COALESCE(NULLIF(c.group_name, ''), '未分组') AS group_label,
                       COUNT(*) AS total_count,
                       SUM(CASE WHEN c.status NOT IN ('archived', 'terminated')
                                THEN 1 ELSE 0 END) AS active_count,
                       SUM(CASE WHEN c.end_date >= ? AND c.end_date <= ?
                                     AND c.status NOT IN ('archived', 'terminated')
                                THEN 1 ELSE 0 END) AS due_count,
                       SUM(CASE WHEN c.source = 'external' THEN 1 ELSE 0 END) AS external_count,
                       SUM(COALESCE(c.amount, 0)) AS amount_sum
                  FROM contract c
                 WHERE {scope_sql}
                 GROUP BY group_label""",
            [today, soon] + scope_params,
        ).fetchall()
    }

    def summary(label, row=None):
        return {
            "group_label": label,
            "total_count": row["total_count"] if row else 0,
            "active_count": row["active_count"] if row else 0,
            "due_count": row["due_count"] if row else 0,
            "external_count": row["external_count"] if row else 0,
            "amount_sum": row["amount_sum"] if row else 0,
        }

    rows = []
    for group in db.execute(
        """SELECT id, name, description, is_active FROM contract_group
            ORDER BY sort_order, name"""
    ).fetchall():
        item = summary(group["name"], agg.get(group["name"]))
        item.update({
            "group_id": group["id"],
            "description": group["description"],
            "is_active": bool(group["is_active"]),
        })
        rows.append(item)
    rows.append(summary("未分组", agg.get("未分组")))
    return ok({"items": rows, "can_manage": user["role"] in ("admin", "legal")})


@api_bp.get("/contracts/export")
@api_login_required
def export_contracts():
    user = resolve_user()
    where, params, _filters = _build_filters(user, request.args)
    rows, _total, _pages = _query_contracts(where, params, 1, per_page=100000)

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "合同台账"
    sheet.append([
        "合同编号", "标题", "来源", "分组", "合同类型", "相对方", "金额", "币种",
        "开始日期", "签订日期", "结束日期", "负责人", "部门", "状态",
        "签署人", "原件位置", "备注", "创建时间",
    ])
    for row in rows:
        sheet.append([
            row["contract_no"], row["title"],
            "外部登记" if row["source"] == "external" else "系统内创建",
            row["group_name"], row["contract_type"], row["counterparty"],
            row["amount"], row["currency"], row["start_date"], row["signed_date"],
            row["end_date"], row["owner_name"], row["department"],
            STATUS_LABELS.get(row["status"], row["status"]),
            row["signer"], row["original_location"], row["remark"], row["created_at"],
        ])

    output = BytesIO()
    workbook.save(output)
    output.seek(0)
    log_action("contract", "export", detail=f"导出合同台账，共 {len(rows)} 条")
    return send_file(
        output,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        as_attachment=True,
        download_name=f"contracts_{date.today().strftime('%Y%m%d')}.xlsx",
    )
