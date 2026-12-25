"""Contract ledger, detail, lifecycle actions and Excel export."""
import csv
import json
from datetime import date, datetime, timedelta
from io import BytesIO, StringIO
from flask import request, send_file
from openpyxl import Workbook, load_workbook
from ..contracts import STATUS_LABELS, _build_filters, _check_contract_enums, _check_group, _department_id, _query_contracts, auto_original_location, contract_tag_map, normalize_tags, save_contract_tags, tag_renewal_state
from ..approvals import create_approval_instance
from ..company import read_company
from ..contract_body import archive_contract_body, load_template_row
from ..table_fields import table_value_complete
from ..template_vars import apply_system_values, contract_context, resolve_pricing_label
from ..db import get_db
from ..dictionaries import dict_default, dict_label, dict_options
from ..files import MAGIC, attachment_limits, has_current_sealed_scan, save_contract_file, sealed_scan_extensions
from ..groups import active_group_names, group_choices
from ..system_config import contract_count_limit_error
from ..tags import tag_options
from ..templates import read_required_fields
from ..notifications import (
    cancel_contract_approvals,
    clear_todos_for_contract,
    purge_notifications_for_contract,
    read_recipient_selection,
    resolve_recipient_ids,
)
from ..permission_catalog import CONTRACT_READ_PERMS, has_permission, user_permission_keys
from ..permissions import can_delete_contract, can_grant_managers, can_operate_contract, can_view_contract, contract_capabilities, visible_contract_where
from ..authz import (
    normalize_position_scope, subject_type_of, subject_type_sql,
)
from ..access_scopes import (
    access_options_payload, actor_assign_context, actor_flag_ceiling,
    check_flags_allowed, flags_from_payload, flags_text as format_flags,
    insert_scope_rows, insert_scope_specs, parse_scope_items,
)
from ..utils import generate_contract_no, log_action, now_str, parse_amount, parse_form_date, validate_date_order
from ._helpers import api_bp, api_permission_required, arg_int, as_dict, as_list, body, fail, load_contract, ok, resolve_user
from ..uploads import bind_staged_uploads, resolve_staged_tokens

PER_PAGE = 20
FORM_FIELDS = (
    "title", "contract_type", "counterparty", "amount", "pricing_type",
    "currency",
    "start_date", "signed_date", "end_date", "department", "department_id",
    "template_id", "group_name", "remark", "signer",
)


def _form(payload):
    """Normalise a JSON body into the string form the validators expect."""
    return {
        key: "" if payload.get(key) is None else str(payload.get(key)).strip()
        for key in FORM_FIELDS
    }


def _parse_fee_items(raw_items, errors, db=None):
    """Normalise a list of processing-fee rows shared by every form.

    Each row is ``{item_name, pricing_basis, unit_price, price_unit,
    price_note}``. ``item_name`` comes from a tag (free text is tolerated for
    legacy rows); ``pricing_basis`` comes from the ``fee_pricing_basis``
    dictionary (default ``fixed``):

    * ``fixed`` 固定单价: ``unit_price`` required and a non-negative decimal
      (0 is allowed);
    * ``market`` 交易时市场行情价: ``unit_price`` is omitted/ignored (stored as 0)
      and ``price_note`` may describe the reference (e.g. 交易当日市场行情价).

    Returns a clean list of dicts. Invalid rows are skipped with an error.
    """
    if raw_items is None:
        raw_items = []
    if isinstance(raw_items, str):
        try:
            raw_items = json.loads(raw_items)
        except (ValueError, TypeError):
            errors.append("处理费用明细格式不正确。")
            return []
    if not isinstance(raw_items, list):
        errors.append("处理费用明细格式不正确。")
        return []

    allowed_basis = {"fixed", "market"}
    default_basis = "fixed"
    if db is not None:
        from ..dictionaries import active_dict_values, dict_default

        allowed_basis = active_dict_values(db, "fee_pricing_basis") or allowed_basis
        default_basis = dict_default(db, "fee_pricing_basis", "fixed")
        if default_basis not in allowed_basis:
            default_basis = "fixed" if "fixed" in allowed_basis else next(
                iter(sorted(allowed_basis)), "fixed"
            )

    clean = []
    for index, raw in enumerate(raw_items, start=1):
        if not isinstance(raw, dict):
            errors.append(f"处理费用第 {index} 行格式不正确。")
            continue
        item_name = str(raw.get("item_name") or "").strip()
        if not item_name:
            errors.append(f"处理费用第 {index} 行缺少处理项目。")
            continue
        if len(item_name) > 60:
            errors.append(f"处理费用第 {index} 行项目名称过长。")
            continue

        basis = str(raw.get("pricing_basis") or "").strip() or default_basis
        if basis not in allowed_basis:
            errors.append(
                f"处理费用第 {index} 行计价依据不在启用字典中，请从下拉框选择。"
            )
            basis = default_basis

        price_unit = str(raw.get("price_unit") or "").strip()
        if len(price_unit) > 20:
            errors.append(f"处理费用第 {index} 行计价单位不能超过 20 个字符。")
            price_unit = price_unit[:20]

        if basis == "market":
            price_note = str(raw.get("price_note") or "").strip()
            if len(price_note) > 200:
                errors.append(f"处理费用第 {index} 行行情说明不能超过 200 个字符。")
                price_note = price_note[:200]
            clean.append({
                "item_name": item_name,
                "pricing_basis": basis,
                "unit_price": 0.0,
                "price_unit": price_unit or None,
                "price_note": price_note or None,
                "sort_order": len(clean),
            })
            continue

        raw_price = raw.get("unit_price")
        raw_price_text = "" if raw_price is None else str(raw_price).strip()
        if not raw_price_text:
            errors.append(f"处理费用第 {index} 行单价必须填写。")
            continue
        row_errors = []
        unit_price = parse_amount(
            raw_price_text, row_errors, label=f"处理费用第 {index} 行单价",
        )
        if row_errors:
            errors.extend(row_errors)
            continue
        clean.append({
            "item_name": item_name,
            "pricing_basis": basis,
            "unit_price": unit_price,
            "price_unit": price_unit or None,
            "price_note": None,
            "sort_order": len(clean),
        })
    return clean


def _validate_pricing(db, form, errors, current=None, fee_items=None):
    """Validate pricing mode + processing-fee rows for every contract form.

    Modes (``pricing_type`` dictionary) are six: three payment modes
    (``fixed_total`` 付款 / ``unit_price`` 付款按量 / ``mixed`` 付款+付款按量)
    and three receivable modes (``receivable_fixed`` 收款 /
    ``receivable_unit`` 收款按量 / ``receivable_mixed`` 收款+收款按量).
    Each direction follows the same three shapes:
      * fixed: amount required (0 allowed); no fee rows needed;
      * unit-only: amount must be empty; fee rows required;
      * mixed: amount required (0 allowed); fee rows required.

    Only ``amount`` is ever counted in ledger/dashboard/approval totals; fee
    rows are informational unit prices and never enter any money aggregate.
    """
    from ..dictionaries import active_dict_values
    from ..pricing import direction_label, is_mixed, is_unit_only

    allowed = active_dict_values(db, "pricing_type")
    if current is not None:
        legacy = (current["pricing_type"] if "pricing_type" in current.keys()
                  else None)
        if legacy:
            allowed.add(legacy)
    default = dict_default(db, "pricing_type", "fixed_total")
    raw_type = (form.get("pricing_type", "") or "").strip() or default
    if raw_type not in allowed:
        errors.append("计价方式不在启用字典中，请从下拉框选择。")
        raw_type = default if default in allowed else "fixed_total"

    rows = _parse_fee_items(fee_items, errors, db=db)
    errors_before_amount = len(errors)
    amount = parse_amount(form.get("amount", ""), errors)
    amount_invalid = amount is None and len(errors) > errors_before_amount
    direction = direction_label(raw_type)

    if is_unit_only(raw_type):
        if amount not in (None, 0):
            errors.append(
                f"{direction}按量模式的合同金额应留空，实际收付款金额不计入统计。"
            )
            amount = None
        if not rows:
            errors.append(f"{direction}按量模式至少需要填写一项处理费用。")
    elif is_mixed(raw_type):
        if amount is None and not amount_invalid:
            errors.append(
                f"{direction}+{direction}按量模式必须填写{direction}金额（可为 0）。"
            )
        if not rows:
            errors.append(
                f"{direction}+{direction}按量模式至少需要填写一项处理费用。"
            )
    else:  # fixed_total / receivable_fixed
        if amount is None and not amount_invalid:
            errors.append(f"{direction}模式必须填写合同金额（可为 0）。")
        rows = []  # 固定金额模式忽略明细

    return raw_type, amount, rows


def _load_fee_items(db, contract_id):
    """Return the processing-fee rows for a contract as plain dicts."""
    rows = db.execute(
        "SELECT item_name, unit_price, price_unit, pricing_basis, price_note, "
        "sort_order "
        "FROM contract_fee_item WHERE contract_id = ? ORDER BY sort_order, id",
        (contract_id,),
    ).fetchall()
    items = []
    for row in rows:
        item = dict(row)
        item["pricing_basis"] = item.get("pricing_basis") or "fixed"
        items.append(item)
    return items


def _fee_items_summary(db, contract_ids):
    """Batch map contract_id -> readable fee-row summary for exports."""
    result = {}
    ids = [cid for cid in contract_ids if cid is not None]
    if not ids:
        return result
    placeholders = ",".join("?" for _ in ids)
    for row in db.execute(
        f"SELECT contract_id, item_name, unit_price, price_unit, "
        f"pricing_basis, price_note "
        f"FROM contract_fee_item WHERE contract_id IN ({placeholders}) "
        f"ORDER BY contract_id, sort_order, id",
        ids,
    ).fetchall():
        unit = row["price_unit"] or ""
        if (row["pricing_basis"] or "fixed") == "market":
            note = row["price_note"] or ""
            suffix = f"（{note}）" if note else ""
            label = f"{row['item_name']} 市场行情价{suffix}{('/' + unit) if unit else ''}".strip()
        else:
            price = row["unit_price"]
            price_text = f"{price:g}" if price is not None else ""
            label = f"{row['item_name']} {price_text}元{unit}".strip()
        result.setdefault(row["contract_id"], []).append(label)
    return {cid: "；".join(labels) for cid, labels in result.items()}


def _save_fee_items(db, contract_id, items):
    """Replace all processing-fee rows for a contract (delete-then-insert)."""
    db.execute("DELETE FROM contract_fee_item WHERE contract_id = ?", (contract_id,))
    for item in items or []:
        db.execute(
            """INSERT INTO contract_fee_item
                 (contract_id, item_name, unit_price, price_unit, pricing_basis,
                  price_note, sort_order, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (contract_id, item["item_name"], item["unit_price"],
             item.get("price_unit"), item.get("pricing_basis") or "fixed",
             item.get("price_note"), item.get("sort_order", 0),
             now_str(), now_str()),
        )


def _validate_contract_fields(form, errors):
    """Apply the shared field rules to contract forms.

    ``amount`` is parsed by ``parse_amount`` (which also enforces the range),
    dates by ``parse_form_date``; both are excluded here so a bad value never
    produces two competing error messages.
    """
    from ..validators import validate_fields

    payload = {key: value for key, value in form.items() if key != "amount"}
    validate_fields(payload, errors=errors, labels={
        "title": "合同标题", "counterparty": "相对方",
        "signer": "签署人", "remark": "备注",
    })


def _int_or_none(value):
    try:
        return int(value) if value not in (None, "", "null") else None
    except (TypeError, ValueError):
        return None


def _validate_renewal_source(db, user, raw_id, errors):
    """Validate a ``renewed_from_id`` for any creation flow.

    Shared by the standard / external / signed create endpoints so a renewal
    keeps its chain no matter which entry mode the user picked. Returns the
    validated id (or None) and appends friendly errors.
    """
    renewed_from_id = _int_or_none(raw_id)
    if not renewed_from_id:
        return None
    row = db.execute(
        "SELECT * FROM contract WHERE id = ?", (renewed_from_id,)
    ).fetchone()
    if row is None:
        errors.append("续期来源合同不存在。")
        return None
    if not can_view_contract(user, row):
        errors.append("你没有权限基于该合同创建续期合同。")
        return None
    if "contract:renew" not in user_permission_keys(db, user):
        errors.append("你没有续期合同的权限。")
        return None
    if row["status"] not in ("approved", "signed", "archived"):
        errors.append("只有已通过、已签署或已归档的合同可以续期。")
        return None
    return renewed_from_id


def _resolve_template_values(db, result, raw_json, contract_no=None):
    """Merge typed values with fixed variables (company / counterparty / contract).

    Returns a plain dict; ``None`` inputs degrade to an empty mapping so a
    malformed payload cannot break contract creation.
    """
    try:
        raw = json.loads(raw_json) if raw_json else {}
    except (TypeError, ValueError):
        raw = {}
    if not isinstance(raw, dict):
        raw = {}
    context = resolve_pricing_label(
        db, contract_context(dict(result, contract_no=contract_no))
    )
    counterparty = None
    name = context.get("counterparty")
    if name:
        row = db.execute(
            "SELECT * FROM counterparty WHERE name = ? LIMIT 1", (name,)
        ).fetchone()
        counterparty = dict(row) if row else None
    values = apply_system_values(raw, read_company(db), counterparty, context)
    # 处理费明细作为表格变量注入正文，供 {{表格:处理费用}} 渲染。
    fee_rows = result.get("fee_items") or []
    if fee_rows:
        table_rows = []
        for row in fee_rows:
            basis = row.get("pricing_basis") or "fixed"
            is_market = basis == "market"
            table_rows.append({
                "项目": row["item_name"],
                "计价方式": dict_label(db, "fee_pricing_basis", basis, basis),
                "单价": "市场行情价" if is_market else row["unit_price"],
                "单位": row.get("price_unit") or "",
                "说明": row.get("price_note") or "",
            })
        values["处理费用"] = table_rows
    return values


def _required_field_errors(db, result, values):
    """Return errors for template fields the template marks as mandatory.

    An automatic variable (company / counterparty / contract source) is
    considered satisfied when its resolved value is non-empty.
    """
    template_id = result.get("template_id")
    if not template_id:
        return []
    template = db.execute(
        "SELECT * FROM contract_template WHERE id = ?", (template_id,)
    ).fetchone()
    required = read_required_fields(template)
    if not required:
        return []
    missing = []
    for name in required:
        value = (values or {}).get(name, "")
        # A table field is satisfied by at least one non-empty data row.
        filled = (table_value_complete(value) if isinstance(value, list)
                  else bool(str(value).strip()))
        if not filled:
            missing.append(name)
    return [f"模板必填字段「{name}」未填写。" for name in missing]


def _template_values_json(payload):
    """Serialise the template field map for storage; None when absent/empty."""
    values = payload.get("template_values")
    if isinstance(values, str):
        try:
            values = json.loads(values)
        except (ValueError, TypeError):
            return None
    if not isinstance(values, dict):
        return None
    clean = {}
    for key, value in values.items():
        name = str(key).strip()
        if not name or value is None:
            continue
        # Table fields are lists of row objects; stringifying them would make
        # archived values unusable for later preview/edit.
        clean[name] = value if isinstance(value, (list, dict)) else str(value)
    if not clean:
        return None
    try:
        return json.dumps(clean, ensure_ascii=False)
    except (ValueError, TypeError):
        return None


def _validate_department(
    db, raw_department, user, errors, current=None, raw_department_id=None
):
    """Validate a contract's owning department server-side.

    * ``department_id`` (when supplied) is authoritative and resolved against
      the active department rows, so a real id is always stored;
    * otherwise the legacy department name is matched against active rows;
    * empty means "use the operator's department" (handled by callers);
    * keeping the contract's existing department is always allowed;
    * users without ``data_scope_all`` may only pick their own department,
      so a forged value cannot place a contract into another department ledger.
    """
    allowed_dept_ids = (
        actor_assign_context(db, user)["allowed_ids"] if user is not None else set()
    )
    if raw_department_id not in (None, ""):
        try:
            dept_id = int(raw_department_id)
        except (TypeError, ValueError):
            errors.append("部门参数无效。")
            return None
        row = db.execute(
            "SELECT id, name FROM department WHERE id = ? AND is_active = 1",
            (dept_id,),
        ).fetchone()
        if row is None:
            errors.append("请选择有效的启用部门。")
            return None
        if current and row["name"] == current:
            return row["name"]
        if user is not None and row["id"] not in allowed_dept_ids:
            errors.append("只能选择本人可授权范围内的部门。")
            return None
        return row["name"]
    raw = (raw_department or "").strip()
    if not raw:
        return None
    if current and raw == current:
        return raw
    row = db.execute(
        "SELECT id, name FROM department WHERE name = ? AND is_active = 1",
        (raw,),
    ).fetchone()
    if row is None:
        errors.append("请选择有效的启用部门。")
        return None
    if user is not None and row["id"] not in allowed_dept_ids:
        errors.append("只能选择本人可授权范围内的部门。")
        return None
    return row["name"]


def _validated_department_id(db, name, raw_department_id=None):
    """Return the authoritative department id for a validated department name."""
    if raw_department_id not in (None, ""):
        try:
            return int(raw_department_id)
        except (TypeError, ValueError):
            pass
    return _department_id(db, name)


def _validate(db, form, contract=None, user=None, fee_items=None):
    errors = []
    _validate_contract_fields(form, errors)
    title = form["title"]
    counterparty = form["counterparty"]
    if not (title and counterparty):
        errors.append("标题和相对方均为必填项。")

    contract_type, currency = _check_contract_enums(db, form, errors, current=contract)
    pricing_type, amount, fee_rows = _validate_pricing(
        db, form, errors, current=contract, fee_items=fee_items
    )
    start_date = parse_form_date(form["start_date"], "开始日期", errors)
    signed_date = parse_form_date(form["signed_date"], "签订日期", errors)
    end_date = parse_form_date(form["end_date"], "结束日期", errors)
    validate_date_order(start_date, signed_date, end_date, errors)

    selected_group = form["group_name"]
    allowed = active_group_names(db)
    if contract is not None and contract["group_name"]:
        allowed.add(contract["group_name"])
    _check_group(selected_group, allowed, errors)

    department = _validate_department(
        db, form["department"], user, errors,
        current=(contract["department"] if contract is not None else None),
        raw_department_id=form["department_id"],
    )

    return {
        "errors": errors,
        "title": title,
        "counterparty": counterparty,
        "contract_type": contract_type,
        "currency": currency,
        "amount": amount,
        "pricing_type": pricing_type,
        "fee_items": fee_rows,
        "start_date": start_date,
        "signed_date": signed_date,
        "end_date": end_date,
        "group_name": selected_group or None,
        "department": department,
        "department_id": _validated_department_id(
            db, department, form["department_id"]
        ),
        "template_id": _int_or_none(form["template_id"]),
        "remark": form["remark"] or None,
    }


# ---------------------------------------------------------------------------
# List / detail
# ---------------------------------------------------------------------------
def _validate_filter_args():
    """Shared checks for the ledger's keyword / date-range query params."""
    from ..validators import validate_fields

    args = {
        key: (request.args.get(key) or "").strip()
        for key in ("keyword", "date_from", "date_to")
    }
    errors = validate_fields(args, labels={"keyword": "关键词"})
    if args["date_from"] and args["date_to"] and args["date_from"] > args["date_to"]:
        errors.append("开始日期不能晚于结束日期。")
    return errors


@api_bp.get("/contracts")
@api_permission_required(*CONTRACT_READ_PERMS)
def list_contracts():
    filter_errors = _validate_filter_args()
    if filter_errors:
        return fail("筛选条件有误，请检查。", 422, filter_errors)
    user = resolve_user()
    page = max(1, arg_int("page", 1) or 1)
    page_size = max(1, min(arg_int("page_size", PER_PAGE) or PER_PAGE, 200))
    where, params, filters = _build_filters(user, request.args)
    rows, total, total_pages = _query_contracts(
        where, params, page, per_page=page_size, sort=filters["sort"]
    )
    db = get_db()
    tag_map = contract_tag_map(db, [row["id"] for row in rows])
    items = []
    for row in rows:
        item = dict(row)
        entries = tag_map.get(row["id"], [])
        item["tags"] = [entry["value"] for entry in entries]
        item["tag_labels"] = [entry["label"] for entry in entries]
        items.append(item)
    return ok({
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages,
        "filters": filters,
        "active_filters": {
            key: value for key, value in filters.items()
            if value and not (key == "sort" and value == "updated_desc")
        },
        "types": dict_options(db, "contract_type", include_inactive=True),
        "tags": tag_options(db, include_inactive=True),
        "groups": [
            {"id": row["id"], "name": row["name"], "is_active": bool(row["is_active"])}
            for row in group_choices(db, current=filters["group_name"],
                                     include_inactive=True)
        ],
    })


@api_bp.get("/contracts/<int:contract_id>")
@api_permission_required(*CONTRACT_READ_PERMS)
def contract_detail(contract_id):
    contract, error = load_contract(contract_id)
    if error:
        return error

    db = get_db()
    user = resolve_user()
    # Linked counterparty master record (matched by exact name) — enrich the
    # detail view without touching the free-text value stored on the contract.
    counterparty = db.execute(
        "SELECT * FROM counterparty WHERE name = ? LIMIT 1",
        (contract["counterparty"],),
    ).fetchone()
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
        f"""SELECT cm.id,
                  {subject_type_sql("cm")} AS subject_type,
                  cm.user_id, cm.department_id,
                  cm.position_id,
                  cm.can_view, cm.can_edit, cm.can_manage_files, cm.can_delete,
                  cm.granted_at, cm.granted_by,
                  u.display_name, u.username,
                  COALESCE(ud.name, u.department) AS department,
                  d.name AS department_name,
                  p.name AS position_name,
                  gu.display_name AS granted_by_name
             FROM contract_manager cm
             LEFT JOIN user u ON u.id = cm.user_id
             LEFT JOIN department d ON d.id = cm.department_id
             LEFT JOIN department ud ON ud.id = u.department_id
             LEFT JOIN position p ON p.id = cm.position_id
             LEFT JOIN user gu ON gu.id = cm.granted_by
            WHERE cm.contract_id = ?
            ORDER BY cm.id""",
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

    notify_recipients = []
    if instance is not None:
        saved_ids, saved_emails, saved_message = read_recipient_selection(instance)
        notify_recipients = [
            {"id": row["id"], "display_name": row["display_name"]}
            for row in resolve_recipient_ids(db, saved_ids)
        ]

    template_values = {}
    if contract["template_values"]:
        try:
            loaded = json.loads(contract["template_values"])
            if isinstance(loaded, dict):
                template_values = loaded
        except (ValueError, TypeError):
            pass

    # Renewal chain: the source contract this one renews (if any) and every
    # renewal created from this contract.
    renewed_from = None
    if contract["renewed_from_id"]:
        row = db.execute(
            "SELECT * FROM contract WHERE id = ?",
            (contract["renewed_from_id"],),
        ).fetchone()
        if row is not None and can_view_contract(user, row):
            renewed_from = {
                "id": row["id"], "contract_no": row["contract_no"],
                "title": row["title"], "status": row["status"],
                "signed_date": row["signed_date"], "end_date": row["end_date"],
            }
    renewal_items = []
    for row in db.execute(
        "SELECT * FROM contract WHERE renewed_from_id = ? ORDER BY id DESC",
        (contract_id,),
    ).fetchall():
        if can_view_contract(user, row):
            renewal_items.append({
                "id": row["id"], "contract_no": row["contract_no"],
                "title": row["title"], "status": row["status"],
                "start_date": row["start_date"], "end_date": row["end_date"],
                "created_at": row["created_at"],
            })

    # Never expose internal storage coordinates / hashes to the browser.
    file_items = []
    for row in files:
        item = dict(row)
        item.pop("stored_path", None)
        item.pop("file_hash", None)
        file_items.append(item)

    tag_entries = contract_tag_map(db, [contract_id]).get(contract_id, [])
    scope_options = access_options_payload(db, user, contract=contract)

    return ok({
        "contract": dict(contract),
        "tags": [entry["value"] for entry in tag_entries],
        "tag_labels": [entry["label"] for entry in tag_entries],
        "template_values": template_values,
        "owner_name": owner["display_name"] if owner else None,
        "counterparty_profile": as_dict(counterparty),
        "notify_recipients": notify_recipients,
        "type_label": dict_label(db, "contract_type", contract["contract_type"]),
        "pricing_label": dict_label(db, "pricing_type", contract["pricing_type"]),
        "fee_items": _load_fee_items(db, contract_id),
        "days_left": days_left,
        "files": file_items,
        "instance": as_dict(instance),
        "nodes": as_list(nodes),
        "logs": as_list(logs),
        "managers": as_list(managers),
        "departments": scope_options["departments"],
        "positions": scope_options["positions"],
        "access_options": {
            "flag_ceiling": scope_options["flag_ceiling"],
            "assign_scope": scope_options["assign_scope"],
        },
        "renewed_from": renewed_from,
        "renewals": renewal_items,
        "users": scope_options["users"],
        "has_sealed": has_current_sealed_scan(contract_id),
        "permissions": contract_capabilities(user, contract),
    })


# ---------------------------------------------------------------------------
# Create / update
# ---------------------------------------------------------------------------
def _create_contract_record(db, user, payload):
    """Validate and persist one contract.

    Shared by the single create endpoint and batch import so both enforce the
    exact same validation and produce identical records.

    Returns ``(data, errors, fail_message)``; ``errors`` is empty on success.
    """
    form = _form(payload)
    result = _validate(
        db, form, user=user, fee_items=(payload or {}).get("fee_items")
    )
    errors = list(result["errors"])
    manager_specs = _parse_initial_managers(
        db, user, _scope_payload(payload), user["id"], errors
    )
    raw_tags = (payload or {}).get("tags")
    if raw_tags is None:
        raw_tags = (payload or {}).get("waste_types")
    tags = normalize_tags(db, raw_tags, errors)

    # Optional renewal link: the new contract copies from an existing effective
    # contract (approved / signed / archived) and then runs the normal flow.
    renewed_from_id = _validate_renewal_source(
        db, user, (payload or {}).get("renewed_from_id"), errors
    )

    if not errors:
        quota_error = contract_count_limit_error(db)
        if quota_error:
            errors.append(quota_error)

    if errors:
        return None, errors, "提交的信息有误，请检查。"

    now = now_str()
    contract_no = generate_contract_no(db)
    location = auto_original_location(user)

    resolved_values = _resolve_template_values(
        db, result, _template_values_json(payload), contract_no
    )
    template_values = (
        json.dumps(resolved_values, ensure_ascii=False) if resolved_values else None
    )
    seal_enabled = 1 if (payload or {}).get("seal", True) else 0
    required_errors = _required_field_errors(db, result, resolved_values)
    if required_errors:
        return None, required_errors, "模板必填字段未填写。"
    cursor = db.execute(
        """INSERT INTO contract
             (contract_no, title, contract_type, counterparty, amount, pricing_type,
              currency,
              start_date, signed_date, end_date, owner_id, department, department_id,
              template_id, template_values, seal_enabled, group_name, status,
              original_location, remark, renewed_from_id, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            contract_no, result["title"], result["contract_type"],
            result["counterparty"], result["amount"], result["pricing_type"],
            result["currency"],
            result["start_date"], result["signed_date"], result["end_date"],
            user["id"],
            result["department"] or user["department"],
            result["department_id"] or _department_id(
                db, result["department"] or user["department"]
            ),
            result["template_id"], template_values, seal_enabled,
            result["group_name"], "draft", location, result["remark"],
            renewed_from_id, now, now,
        ),
    )
    contract_id = cursor.lastrowid
    save_contract_tags(db, contract_id, tags)
    _save_fee_items(db, contract_id, result["fee_items"])
    manager_summary = _insert_initial_managers(db, manager_specs, user, contract_id)
    db.commit()
    if manager_summary:
        log_action("contract", "grant_manager", object_id=contract_id,
                   contract_id=contract_id,
                   detail=f"创建合同时授权管理该合同：{manager_summary}")
    if renewed_from_id:
        log_action("contract", "create", object_id=contract_id,
                   contract_id=contract_id,
                   detail=f"基于原合同 #{renewed_from_id} 创建续期合同 {contract_no}")
    else:
        log_action("contract", "create", object_id=contract_id,
                   contract_id=contract_id, detail=f"创建合同 {contract_no}")

    # Render the template into a body PDF so the contract carries its document.
    # Best-effort: a rendering problem must not undo a successful creation.
    body_file_id = None
    if result["template_id"]:
        template = load_template_row(result["template_id"])
        if template is not None:
            body_file_id = archive_contract_body(
                contract_id, user["id"], template, resolved_values,
                result["title"], seal=bool(seal_enabled),
            )
    return (
        {"id": contract_id, "contract_no": contract_no, "body_file_id": body_file_id},
        None,
        None,
    )


@api_bp.post("/contracts")
@api_permission_required("contract:create")
def create_contract():
    data, errors, fail_message = _create_contract_record(
        get_db(), resolve_user(), body()
    )
    if errors:
        return fail(fail_message, 422, errors)
    return ok(data, message="合同已创建。")


# ---------------------------------------------------------------------------
# Batch import
# ---------------------------------------------------------------------------
IMPORT_MAX_ROWS = 500
IMPORT_HEADERS = {
    "标题": "title", "title": "title",
    "合同类型": "contract_type", "contract_type": "contract_type",
    "相对方": "counterparty", "counterparty": "counterparty",
    "金额": "amount", "amount": "amount",
    "计价方式": "pricing_type", "pricing_type": "pricing_type",
    "币种": "currency", "currency": "currency",
    "开始日期": "start_date", "start_date": "start_date",
    "签订日期": "signed_date", "signed_date": "signed_date",
    "结束日期": "end_date", "end_date": "end_date",
    "分组": "group_name", "group_name": "group_name",
    "部门": "department", "department": "department",
    "签署人": "signer", "signer": "signer",
    "备注": "remark", "remark": "remark",
}
IMPORT_TEMPLATE_HEADERS = [
    "标题", "合同类型", "相对方", "金额", "计价方式", "币种",
    "开始日期", "签订日期", "结束日期", "分组", "部门", "签署人", "备注",
]


def _cell_text(value):
    """Normalise a spreadsheet cell into the string form validators expect."""
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _decode_csv(raw):
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return None


def _rows_from_matrix(matrix):
    """Map a header + data matrix into payload dicts; return (rows, error)."""
    matrix = [
        list(row) for row in matrix
        if row is not None and any(_cell_text(cell) for cell in row)
    ]
    if not matrix:
        return None, "导入内容为空。"
    columns = []
    for header in matrix[0]:
        text = _cell_text(header)
        columns.append(IMPORT_HEADERS.get(text) or IMPORT_HEADERS.get(text.lower()))
    if "title" not in columns or "counterparty" not in columns:
        return None, "表头需至少包含「标题」与「相对方」两列（可下载导入模板参考）。"
    rows = []
    for row in matrix[1:]:
        payload = {}
        for index, key in enumerate(columns):
            if key and index < len(row):
                payload[key] = _cell_text(row[index])
        rows.append(payload)
    if not rows:
        return None, "未找到可导入的数据行。"
    return rows, None


@api_bp.get("/contracts/import-template")
@api_permission_required("contract:import")
def import_contract_template():
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "合同导入"
    sheet.append(IMPORT_TEMPLATE_HEADERS)
    guide = workbook.create_sheet("填写说明")
    guide.append(["字段", "是否必填", "说明"])
    guide.append(["标题", "必填", "合同名称"])
    guide.append(["相对方", "必填", "合同相对方名称"])
    guide.append(["合同类型", "必填", "需与系统「合同类型」字典中的启用选项一致"])
    guide.append(["金额", "选填", "数字，可带小数"])
    guide.append(["币种", "选填", "需与系统「币种」字典一致，留空使用默认币种"])
    guide.append(["开始日期/签订日期/结束日期", "选填", "格式 YYYY-MM-DD"])
    guide.append(["分组", "选填", "需为系统中已有的启用分组名称"])
    guide.append(["部门", "选填", "留空则使用导入人所在部门"])
    guide.append(["签署人/备注", "选填", "文本"])
    guide.append([])
    guide.append(["提示", "", "支持 .xlsx 与 .csv（UTF-8 编码）；单次最多 500 条；每行独立校验，失败行不影响其他行。"])

    output = BytesIO()
    workbook.save(output)
    output.seek(0)
    return send_file(
        output,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        as_attachment=True,
        download_name="contract_import_template.xlsx",
    )


@api_bp.post("/contracts/batch-import")
@api_permission_required("contract:import")
def batch_import_contracts():
    db = get_db()
    user = resolve_user()
    upload = request.files.get("file")

    if upload is not None and upload.filename:
        filename = upload.filename.lower()
        try:
            if filename.endswith(".csv"):
                text = _decode_csv(upload.read())
                if text is None:
                    return fail("CSV 编码无法识别，请使用 UTF-8 保存后重试。", 422)
                matrix = list(csv.reader(StringIO(text)))
            elif filename.endswith((".xlsx", ".xlsm")):
                workbook = load_workbook(upload, data_only=True, read_only=True)
                try:
                    matrix = [list(row) for row in workbook.active.iter_rows(values_only=True)]
                finally:
                    workbook.close()
            else:
                return fail("仅支持 .xlsx 或 .csv 文件。", 422)
        except Exception:
            return fail("文件解析失败，请确认文件为有效的 Excel 或 CSV。", 422)
        rows, error = _rows_from_matrix(matrix)
    else:
        payload = body() or {}
        csv_text = payload.get("csv")
        raw_rows = payload.get("rows")
        if isinstance(csv_text, str) and csv_text.strip():
            rows, error = _rows_from_matrix(list(csv.reader(StringIO(csv_text))))
        elif isinstance(raw_rows, list):
            rows = [
                {str(k).strip(): _cell_text(v) for k, v in row.items()}
                for row in raw_rows if isinstance(row, dict)
            ]
            rows = [row for row in rows if any(row.values())]
            error = None if rows else "未找到可导入的数据行。"
        else:
            return fail("请上传导入文件或粘贴 CSV 数据。", 422)

    if error:
        return fail(error, 422)
    if len(rows) > IMPORT_MAX_ROWS:
        return fail(f"单次最多导入 {IMPORT_MAX_ROWS} 条，当前 {len(rows)} 条。", 422)

    items = []
    created = 0
    for index, row in enumerate(rows, start=1):
        try:
            data, errors, _message = _create_contract_record(db, user, row)
        except Exception:
            db.rollback()
            data, errors = None, ["导入该行时发生错误，请检查数据后重试。"]
        if errors:
            items.append({
                "row": index,
                "ok": False,
                "title": row.get("title", ""),
                "errors": errors if isinstance(errors, list) else [str(errors)],
            })
        else:
            created += 1
            items.append({
                "row": index,
                "ok": True,
                "id": data["id"],
                "contract_no": data["contract_no"],
                "title": row.get("title", ""),
            })

    failed = len(rows) - created
    log_action("contract", "import",
               detail=f"批量导入合同：共 {len(rows)} 条，成功 {created} 条，失败 {failed} 条")
    return ok(
        {"total": len(rows), "created": created, "failed": failed, "items": items},
        message=f"导入完成：成功 {created} 条，失败 {failed} 条。",
    )


@api_bp.put("/contracts/<int:contract_id>")
@api_permission_required(*CONTRACT_READ_PERMS)
def update_contract(contract_id):
    contract, error = load_contract(contract_id, action="edit")
    if error:
        return error

    db = get_db()
    user = resolve_user()
    payload = body() or {}
    form = _form(payload)
    result = _validate(
        db, form, contract=contract, user=user, fee_items=payload.get("fee_items")
    )
    existing_tags = [
        row["tag"] for row in db.execute(
            "SELECT tag FROM contract_tag WHERE contract_id = ?",
            (contract_id,),
        ).fetchall()
    ]
    tag_errors = []
    if "tags" in payload or "waste_types" in payload:
        raw_tags = payload.get("tags")
        if raw_tags is None:
            raw_tags = payload.get("waste_types")
        tags = normalize_tags(
            db, raw_tags, tag_errors, allowed_legacy=existing_tags
        )
    else:
        tags = existing_tags
    all_errors = result["errors"] + tag_errors
    if all_errors:
        return fail("提交的信息有误，请检查。", 422, all_errors)

    location = contract["original_location"]
    if not location:
        owner = db.execute(
            "SELECT * FROM user WHERE id = ?", (contract["owner_id"],)
        ).fetchone()
        location = auto_original_location(owner) if owner else None

    resolved_values = _resolve_template_values(
        db, result, _template_values_json(body()), contract["contract_no"]
    )
    template_values = (
        json.dumps(resolved_values, ensure_ascii=False) if resolved_values else None
    )
    seal_enabled = 1 if (body() or {}).get("seal", True) else 0
    required_errors = _required_field_errors(db, result, resolved_values)
    if required_errors:
        return fail("模板必填字段未填写。", 422, required_errors)

    previous_values = contract["template_values"] or None
    previous_seal = (
        contract["seal_enabled"] if "seal_enabled" in contract.keys() else 1
    )
    db.execute(
        """UPDATE contract SET
             title = ?, contract_type = ?, counterparty = ?, amount = ?,
             pricing_type = ?, currency = ?,
             start_date = ?, signed_date = ?, end_date = ?,
             department = ?, department_id = ?, template_id = ?, template_values = ?,
             seal_enabled = ?, group_name = ?, original_location = ?, remark = ?,
             signer = ?, updated_at = ?
           WHERE id = ?""",
        (
            result["title"], result["contract_type"], result["counterparty"],
            result["amount"], result["pricing_type"], result["currency"],
            result["start_date"],
            result["signed_date"], result["end_date"], result["department"],
            result["department_id"] or _department_id(db, result["department"]),
            result["template_id"],
            template_values, seal_enabled, result["group_name"], location,
            result["remark"], form["signer"] or contract["signer"], now_str(),
            contract_id,
        ),
    )
    save_contract_tags(db, contract_id, tags)
    _save_fee_items(db, contract_id, result["fee_items"])
    db.commit()
    log_action("contract", "update", object_id=contract_id,
               contract_id=contract_id, detail="编辑合同基本信息")

    # Regenerate the body only when the template, its values or the seal option
    # actually changed, so a plain metadata edit does not create a new version.
    body_file_id = None
    changed = (
        (template_values or None) != previous_values
        or seal_enabled != previous_seal
    )
    if result["template_id"] and changed:
        template = load_template_row(result["template_id"])
        if template is not None:
            body_file_id = archive_contract_body(
                contract_id, resolve_user()["id"], template, resolved_values,
                result["title"], seal=bool(seal_enabled),
            )
    return ok({"id": contract_id, "body_file_id": body_file_id}, message="合同已更新。")


def _validate_sealed_uploads(db, files, label, required=True):
    """Validate uploaded scan files (extension + magic number) for any endpoint.

    Allowed formats come from 数据字典「合同文件上传类型」(sealed_scan_ext).
    ``required=False`` is used when staged uploads already satisfy the scan
    requirement, so only direct multipart files need validation here.
    """
    errors = []
    allowed_exts = sealed_scan_extensions(db)
    allowed_text = " / ".join(sorted(ext.upper() for ext in allowed_exts))
    if required and not files:
        errors.append(f"请上传{label}（{allowed_text}）。")
    if len(files) > 9:
        errors.append("盖章件最多上传 9 个文件，请合并或分批上传。")
    for item in files:
        filename = item.filename or ""
        ext = filename.rsplit(".", 1)[1].lower() if "." in filename else ""
        if ext not in allowed_exts:
            errors.append(
                f"「{filename}」格式不受支持，盖章合同文件仅允许 {allowed_text}"
                "（可在数据字典「合同文件上传类型」中调整）。"
            )
            continue
        head = item.stream.read(16)
        item.stream.seek(0)
        checker = MAGIC.get(ext)
        if checker and not checker(head):
            errors.append(f"「{filename}」内容与扩展名不符，请上传有效的文件。")
    return errors


def _save_scan_pages(contract_id, files, remark_prefix, warnings):
    """Persist multi-page scans: page 1 as main, others as page2/page3...

    Each page type owns its own version chain, so multiple photos coexist as
    current pages instead of superseding one another.
    """
    for index, item in enumerate(files, start=1):
        file_type = "main" if index == 1 else f"page{index}"
        remark = remark_prefix if index == 1 else f"{remark_prefix}第 {index} 页"
        _fid, upload_error = save_contract_file(
            contract_id, item, "sealed_scan", file_type, remark
        )
        if upload_error:
            warnings.append(f"第 {index} 页上传失败：{upload_error}")


def _save_direct_attachments(db, contract_id, warnings):
    """Save legacy multipart attachments with the shared limit/warning rule."""
    attachments = [
        item for item in request.files.getlist("attachment")
        if item is not None and item.filename
    ]
    att_limits = attachment_limits(db)
    if len(attachments) > att_limits["max_count"]:
        warnings.append(f"其他附件最多 {att_limits['max_count']} 个，超出部分未保存。")
        attachments = attachments[:att_limits["max_count"]]
    for attachment in attachments:
        _fid, upload_error = save_contract_file(
            contract_id, attachment, "attachment", None, None
        )
        if upload_error:
            warnings.append(f"附件「{attachment.filename}」上传失败：{upload_error}")
    return len(attachments)


def _collect_submission_uploads(db, user, errors, sealed_label):
    """Collect direct multipart files and/or staged upload tokens.

    Both paths are supported so existing API clients keep working while the
    UI uploads files independently of form submission.
    """
    sealed_files = [
        item for item in request.files.getlist("sealed_scan")
        if item is not None and item.filename
    ]
    staged_rows = resolve_staged_tokens(db, body().get("upload_tokens"), user, errors)
    staged_sealed = [row for row in staged_rows if row["file_category"] == "sealed_scan"]
    errors.extend(_validate_sealed_uploads(
        db, sealed_files, sealed_label, required=not staged_sealed
    ))
    return sealed_files, staged_rows, len(staged_sealed)


@api_bp.post("/contracts/external")
@api_permission_required("contract:external")
def create_external_contract():
    """Register a counterparty-stamped contract and route it into approval.

    The counterparty's stamped scan/photo is mandatory (one or several pages).
    A fresh registration starts as ``draft``; with ``submit=1`` it immediately
    enters the dedicated external approval flow (``approval_flow.source =
    'external'``). Passing approval marks it ``signed`` because the stamped
    document already exists.
    """
    db = get_db()
    user = resolve_user()
    payload = body()
    form = _form(payload)
    errors = []
    _validate_contract_fields(form, errors)
    raw_signed = form["signed_date"]
    raw_end = form["end_date"]
    if not (form["title"] and form["counterparty"] and raw_signed and raw_end):
        errors.append("标题、相对方、签订日期和到期日期均为必填项。")
    contract_type, currency = _check_contract_enums(db, form, errors)
    signed_date = parse_form_date(raw_signed, "签订日期", errors)
    end_date = parse_form_date(raw_end, "到期日期", errors)
    pricing_type, amount, fee_rows = _validate_pricing(
        db, form, errors, fee_items=payload.get("fee_items")
    )
    validate_date_order(None, signed_date, end_date, errors)
    _check_group(form["group_name"], active_group_names(db), errors)
    validated_dept = _validate_department(
        db, form["department"], user, errors,
        raw_department_id=form["department_id"],
    )
    manager_specs = _parse_initial_managers(
        db, user, _scope_payload(payload), user["id"], errors
    )
    raw_tags = (request.form.getlist("tags") or request.form.getlist("waste_types")
                 or payload.get("tags") or [])
    tags = normalize_tags(db, raw_tags, errors)
    renewed_from_id = _validate_renewal_source(
        db, user, payload.get("renewed_from_id"), errors
    )

    sealed_files, staged_rows, staged_sealed_count = _collect_submission_uploads(
        db, user, errors, "对方盖章的合同扫描件或照片"
    )
    quota_error = contract_count_limit_error(db)
    if quota_error:
        errors.append(quota_error)
    if errors:
        return fail("提交的信息有误，请检查。", 422, errors)

    now = now_str()
    contract_no = generate_contract_no(db)
    location = auto_original_location(user)
    cursor = db.execute(
        """INSERT INTO contract
             (contract_no, title, contract_type, counterparty, amount, pricing_type,
              currency,
              start_date, end_date, owner_id, department, department_id, template_id,
              source, group_name, status, signed_date, signer,
              original_location, remark, renewed_from_id, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            contract_no, form["title"], contract_type, form["counterparty"],
            amount, pricing_type,
            currency, form["start_date"] or None, end_date,
            user["id"], validated_dept or user["department"],
            _validated_department_id(
                db, validated_dept or user["department"], form["department_id"]
            ),
            None, "external", form["group_name"] or None, "draft", signed_date,
            form["signer"] or user["display_name"], location,
            form["remark"] or None, renewed_from_id, now, now,
        ),
    )
    contract_id = cursor.lastrowid
    save_contract_tags(db, contract_id, tags)
    _save_fee_items(db, contract_id, fee_rows)
    warnings = []
    _save_scan_pages(contract_id, sealed_files, "外部合同盖章件", warnings)
    direct_att_count = _save_direct_attachments(db, contract_id, warnings)
    _, staged_att_count = bind_staged_uploads(
        db, staged_rows, contract_id, warnings, "外部合同盖章件"
    )
    manager_summary = _insert_initial_managers(db, manager_specs, user, contract_id)

    db.commit()
    status = "draft"
    want_submit = (str(payload.get("submit") or "")).strip().lower() in (
        "1", "true", "yes", "on"
    )
    if want_submit:
        _instance_id, submit_error = _start_approval(db, contract_id)
        if submit_error:
            warnings.append(f"合同已保存为草稿，但提交审批失败：{submit_error}")
        else:
            status = "approving"

    log_action("contract", "register_external", object_id=contract_id,
               contract_id=contract_id,
               detail=f"登记外部合同 {contract_no}（{form['counterparty']}），"
                      f"盖章件 {len(sealed_files) + staged_sealed_count} 页"
                      f"，其他附件 {direct_att_count + staged_att_count} 个，状态 {status}"
                      + (f"（基于原合同 #{renewed_from_id} 续期）" if renewed_from_id else ""))
    if manager_summary:
        log_action("contract", "grant_manager", object_id=contract_id,
                   contract_id=contract_id,
                   detail=f"登记合同时授权管理该合同：{manager_summary}")
    message = (
        "外部合同已登记并提交审批。" if status == "approving" else "外部合同已登记为草稿。"
    )
    return ok({
        "id": contract_id,
        "contract_no": contract_no,
        "status": status,
        "warnings": warnings,
    }, message=message)


# ---------------------------------------------------------------------------
# Already-signed contract entry & management
# ---------------------------------------------------------------------------
@api_bp.post("/contracts/signed")
@api_permission_required("contract:signed_entry")
def create_signed_contract():
    """Record a contract that was already signed offline by both parties.

    Unlike external registration (counterparty-stamped document awaiting our
    approval), these contracts are fully executed, so they skip approval and
    are stored directly as ``signed`` with source ``signed`` for later
    management (edit metadata, attach files, archive or terminate).
    """
    db = get_db()
    user = resolve_user()
    payload = body()
    form = _form(payload)
    errors = []
    _validate_contract_fields(form, errors)
    raw_signed = form["signed_date"]
    raw_end = form["end_date"]
    if not (form["title"] and form["counterparty"] and raw_signed and raw_end):
        errors.append("标题、相对方、签订日期和到期日期均为必填项。")
    contract_type, currency = _check_contract_enums(db, form, errors)
    signed_date = parse_form_date(raw_signed, "签订日期", errors)
    end_date = parse_form_date(raw_end, "到期日期", errors)
    start_date = parse_form_date(form["start_date"], "开始日期", errors)
    pricing_type, amount, fee_rows = _validate_pricing(
        db, form, errors, fee_items=payload.get("fee_items")
    )
    validate_date_order(start_date, signed_date, end_date, errors)
    _check_group(form["group_name"], active_group_names(db), errors)
    validated_dept = _validate_department(
        db, form["department"], user, errors,
        raw_department_id=form["department_id"],
    )
    manager_specs = _parse_initial_managers(
        db, user, _scope_payload(payload), user["id"], errors
    )
    raw_tags = (request.form.getlist("tags") or request.form.getlist("waste_types")
                 or payload.get("tags") or [])
    tags = normalize_tags(db, raw_tags, errors)
    renewed_from_id = _validate_renewal_source(
        db, user, payload.get("renewed_from_id"), errors
    )

    sealed_files, staged_rows, staged_sealed_count = _collect_submission_uploads(
        db, user, errors, "已签署的合同扫描件或照片（双方签字盖章）"
    )
    quota_error = contract_count_limit_error(db)
    if quota_error:
        errors.append(quota_error)
    if errors:
        return fail("提交的信息有误，请检查。", 422, errors)

    now = now_str()
    contract_no = generate_contract_no(db)
    location = auto_original_location(user)
    cursor = db.execute(
        """INSERT INTO contract
             (contract_no, title, contract_type, counterparty, amount, pricing_type,
              currency,
              start_date, signed_date, end_date, owner_id, department, department_id,
              template_id, source, group_name, status, signer,
              original_location, remark, renewed_from_id, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            contract_no, form["title"], contract_type, form["counterparty"],
            amount, pricing_type,
            currency, start_date, signed_date, end_date,
            user["id"], validated_dept or user["department"],
            _validated_department_id(
                db, validated_dept or user["department"], form["department_id"]
            ),
            None, "signed", form["group_name"] or None, "signed",
            form["signer"] or user["display_name"], location,
            form["remark"] or None, renewed_from_id, now, now,
        ),
    )
    contract_id = cursor.lastrowid
    save_contract_tags(db, contract_id, tags)
    _save_fee_items(db, contract_id, fee_rows)
    warnings = []
    _save_scan_pages(contract_id, sealed_files, "已签合同扫描件", warnings)
    direct_att_count = _save_direct_attachments(db, contract_id, warnings)
    _, staged_att_count = bind_staged_uploads(
        db, staged_rows, contract_id, warnings, "已签合同扫描件"
    )
    manager_summary = _insert_initial_managers(db, manager_specs, user, contract_id)
    db.commit()
    log_action("contract", "register_signed", object_id=contract_id,
               contract_id=contract_id,
               detail=f"录入已签合同 {contract_no}（{form['counterparty']}），"
                      f"签署件 {len(sealed_files) + staged_sealed_count} 页"
                      f"，其他附件 {direct_att_count + staged_att_count} 个"
                      + (f"（基于原合同 #{renewed_from_id} 续期）" if renewed_from_id else ""))
    if manager_summary:
        log_action("contract", "grant_manager", object_id=contract_id,
                   contract_id=contract_id,
                   detail=f"录入合同时授权管理该合同：{manager_summary}")
    return ok({
        "id": contract_id,
        "contract_no": contract_no,
        "status": "signed",
        "warnings": warnings,
    }, message="已签订合同已录入。")


@api_bp.get("/contracts/signed/summary")
@api_permission_required("contract:read", "contract:read",
                         "contract:signed_entry")
def signed_contracts_summary():
    """Headline numbers for the signed-contract management page."""
    user = resolve_user()
    db = get_db()
    scope_sql, scope_params = visible_contract_where(user)
    today = date.today()
    soon = (today + timedelta(days=30)).isoformat()
    row = db.execute(
        f"""SELECT COUNT(*) AS total,
                   SUM(CASE WHEN c.status = 'signed' THEN 1 ELSE 0 END) AS active,
                   SUM(CASE WHEN c.status = 'archived' THEN 1 ELSE 0 END) AS archived,
                   SUM(CASE WHEN c.status = 'signed' AND c.end_date IS NOT NULL
                             AND c.end_date >= ? AND c.end_date <= ? THEN 1 ELSE 0 END) AS expiring,
                   COALESCE(SUM(CASE WHEN c.status IN ('signed', 'archived')
                                     THEN c.amount ELSE 0 END), 0) AS amount_total
              FROM contract c
             WHERE {scope_sql} AND c.source = 'signed'""",
        [today.isoformat(), soon] + list(scope_params),
    ).fetchone()
    return ok({
        "total": row["total"] or 0,
        "active": row["active"] or 0,
        "archived": row["archived"] or 0,
        "expiring": row["expiring"] or 0,
        "amount_total": row["amount_total"] or 0,
    })


# ---------------------------------------------------------------------------
# Lifecycle
# ---------------------------------------------------------------------------
def _start_approval(db, contract_id):
    """Atomically move a draft contract into approval.

    Returns ``(instance_id, error_message)``. On failure the draft status is
    restored so the caller sees no half-submitted contract.
    """
    claimed = db.execute(
        "UPDATE contract SET status = 'approving', updated_at = ? "
        "WHERE id = ? AND status = 'draft'",
        (now_str(), contract_id),
    )
    if claimed.rowcount == 0:
        return None, "合同状态已变化，请刷新后重试。"
    db.commit()

    instance_id = create_approval_instance(contract_id)
    if not instance_id:
        # No valid approver: restore the draft so the user can retry later.
        db.execute(
            "UPDATE contract SET status = 'draft', updated_at = ? WHERE id = ?",
            (now_str(), contract_id),
        )
        db.commit()
        return None, "审批链未配置有效审批人，请联系管理员。"
    return instance_id, None


@api_bp.post("/contracts/<int:contract_id>/submit")
@api_permission_required("contract:submit")
def submit_contract(contract_id):
    contract, error = load_contract(contract_id)
    if error:
        return error
    user = resolve_user()
    db = get_db()
    perm_keys = user_permission_keys(db, user)
    if ("contract:submit" not in perm_keys
            or not can_operate_contract(user, contract)):
        return fail("你没有权限提交这份合同。", 403)
    if contract["status"] != "draft":
        return fail("只有草稿状态的合同可以提交审批。", 409)
    if (contract["source"] == "external"
            and not has_current_sealed_scan(contract_id)):
        return fail("请先上传对方盖章的合同扫描件或照片，再提交审批。", 409)

    _instance_id, submit_error = _start_approval(db, contract_id)
    if submit_error:
        return fail(submit_error, 409)

    log_action("contract", "submit", object_id=contract_id,
               contract_id=contract_id, detail="提交审批")
    return ok({"status": "approving"}, message="已提交审批。")


@api_bp.post("/contracts/<int:contract_id>/sign")
@api_permission_required("contract:sign")
def sign_contract(contract_id):
    contract, error = load_contract(contract_id)
    if error:
        return error
    user = resolve_user()
    db = get_db()
    if ("contract:sign" not in user_permission_keys(db, user)
            or not can_operate_contract(user, contract)):
        return fail("你没有权限操作这份合同。", 403)
    if contract["status"] != "approved":
        return fail("只有已通过的合同可以标记为已签署。", 409)
    if not has_current_sealed_scan(contract_id):
        return fail("请先上传当前有效的已盖章扫描件。", 409)

    payload = body()
    errors = []
    from ..validators import validate_fields
    validate_fields(payload, errors=errors, labels={"signer": "签署人"})
    signed_date = parse_form_date(
        payload.get("signed_date"), "签署日期", errors
    ) or date.today().isoformat()
    # A signature date outside the contract term is almost always a typo.
    validate_date_order(
        contract["start_date"], signed_date, contract["end_date"], errors
    )
    if errors:
        return fail("签署信息有误，请检查。", 422, errors)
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
@api_permission_required("contract:archive")
def archive_contract(contract_id):
    contract, error = load_contract(contract_id)
    if error:
        return error
    user = resolve_user()
    if not can_operate_contract(user, contract):
        return fail("你没有权限归档这份合同。", 403)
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
@api_permission_required("contract:terminate")
def terminate_contract(contract_id):
    contract, error = load_contract(contract_id)
    if error:
        return error
    user = resolve_user()
    if not can_operate_contract(user, contract):
        return fail("你没有权限终止这份合同。", 403)
    if contract["status"] in ("archived", "terminated"):
        return fail("该合同已归档或已终止，不能重复操作。", 409)
    payload = body()
    from ..validators import validate_fields
    errors = validate_fields(payload, labels={"reason": "终止原因"})
    if errors:
        return fail("提交的信息有误，请检查。", 422, errors)
    reason = (payload.get("reason") or "").strip() or "无"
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


@api_bp.delete("/contracts/<int:contract_id>")
@api_permission_required(*CONTRACT_READ_PERMS)
def delete_contract(contract_id):
    """Soft-delete a contract (admin or a manager granted delete); keep files/logs."""
    user = resolve_user()
    contract = get_db().execute(
        "SELECT * FROM contract WHERE id = ?", (contract_id,)
    ).fetchone()
    if contract is None:
        return fail("合同不存在。", 404)
    if not can_delete_contract(user, contract):
        return fail("你没有权限删除这份合同。", 403)
    if contract["deleted_at"]:
        return fail("合同已被删除。", 409)
    payload = body() or {}
    from ..validators import validate_fields
    errors = validate_fields(payload, labels={"reason": "删除原因"})
    if errors:
        return fail("提交的信息有误，请检查。", 422, errors)
    reason = (payload.get("reason") or "").strip() or "未填写"
    db = get_db()
    now = now_str()
    db.execute(
        "UPDATE contract SET deleted_at = ?, updated_at = ? WHERE id = ?",
        (now, now, contract_id),
    )
    # Cancel pending approvals and drop all notifications tied to this contract
    # (both todo and approval_completed) so no ghost reminders survive deletion.
    cancel_contract_approvals(db, contract_id)
    purge_notifications_for_contract(db, contract_id)
    db.commit()
    log_action(
        "contract", "delete", object_id=contract_id, contract_id=contract_id,
        detail=(f"删除合同 {contract['contract_no']} · {contract['title']}；"
                f"金额 {contract['amount'] or 0} {contract['currency'] or 'CNY'}；"
                f"原因：{reason}"),
    )
    return ok({"id": contract_id}, message="合同已删除，操作已记入日志。")


# ---------------------------------------------------------------------------
# Managers (user or department grants with view/edit/files/delete flags)
# ---------------------------------------------------------------------------


def _scope_payload(payload):
    if not isinstance(payload, dict):
        return None
    if "access_scopes" in payload:
        return payload.get("access_scopes")
    return payload.get("managers")


def _parse_initial_managers(db, user, raw_managers, owner_id, errors):
    """Validate unified scope entries supplied at create / entry time.

    Accepts the new ``access_scopes`` entries as well as legacy ``managers``
    rows (user / department / position) and returns atomic insert specs.
    """
    return parse_scope_items(
        db, user, raw_managers, errors, owner_id=owner_id, defaults=(1, 0, 0, 0)
    )


def _insert_initial_managers(db, specs, user, contract_id):
    """Persist validated creation-time scope entries in one batch."""
    return insert_scope_specs(db, specs, user, contract_id)


def _validated_scope_item(db, user, item, errors, contract=None):
    specs = parse_scope_items(
        db, user, [item], errors, defaults=(1, 1, 1, 0), contract=contract
    )
    return specs[0] if specs else None


def _manager_access_error(db, user, contract):
    """Shared permission/status guard for manager grant mutations."""
    if contract is None:
        return fail("合同不存在。", 404)
    if not can_view_contract(user, contract):
        return fail("你没有权限访问这份合同。", 403)
    # Only the owner or a privileged role may grant rights; managers cannot
    # delegate their contract-level capabilities to others.
    if not can_grant_managers(user, contract):
        return fail("你没有权限修改管理人。", 403)
    if contract["status"] in ("archived", "terminated"):
        return fail("合同已归档或终止，不能修改管理人。", 409)
    return None


def _manager_row_label(db, row):
    stype = subject_type_of(row)
    if stype == "user" and row["user_id"]:
        target = db.execute(
            "SELECT display_name FROM user WHERE id = ?", (row["user_id"],)
        ).fetchone()
        return target["display_name"] if target else f"用户 {row['user_id']}"
    if stype == "position" and row["position_id"]:
        pos = db.execute(
            "SELECT name FROM position WHERE id = ?", (row["position_id"],)
        ).fetchone()
        name = pos["name"] if pos else f"职位 {row['position_id']}"
        if row["department_id"]:
            dept = db.execute(
                "SELECT name FROM department WHERE id = ?", (row["department_id"],)
            ).fetchone()
            if dept:
                return f"部门「{dept['name']}」/ 职位「{name}」"
        return f"职位「{name}」"
    if row["department_id"]:
        dept = db.execute(
            "SELECT name FROM department WHERE id = ?", (row["department_id"],)
        ).fetchone()
        return f"部门「{dept['name']}」" if dept else f"部门 {row['department_id']}"
    return "管理人"


def _options_response():
    db = get_db()
    user = resolve_user()
    contract = None
    raw_contract_id = request.args.get("contract_id")
    if raw_contract_id not in (None, ""):
        try:
            contract_id = int(raw_contract_id)
        except (TypeError, ValueError):
            return fail("合同参数无效。", 422)
        contract = db.execute(
            "SELECT * FROM contract WHERE id = ?", (contract_id,)
        ).fetchone()
        if contract is None:
            return fail("合同不存在。", 404)
        if not can_view_contract(user, contract):
            return fail("你没有权限访问这份合同。", 403)
    assume_owner = request.args.get("intent") == "create"
    return ok(access_options_payload(
        db, user, contract=contract, assume_owner=assume_owner
    ))


@api_bp.get("/contracts/manager-options")
@api_permission_required("contract:grant")
def manager_options():
    """Choice lists for picking contract scope targets (legacy path)."""
    return _options_response()


@api_bp.get("/contracts/access-options")
@api_permission_required("contract:grant")
def access_options():
    """Choice lists filtered by the caller's assignable scope + flag ceiling."""
    return _options_response()


@api_bp.post("/contracts/<int:contract_id>/managers")
@api_permission_required("contract:grant")
def add_manager(contract_id):
    db = get_db()
    user = resolve_user()
    contract = db.execute(
        "SELECT * FROM contract WHERE id = ?", (contract_id,)
    ).fetchone()
    error = _manager_access_error(db, user, contract)
    if error:
        return error

    payload = body()
    from ..validators import validate_fields
    errors = validate_fields(payload, labels={"username": "管理人名"})
    if errors:
        return fail("提交的信息有误，请检查。", 422, errors)
    view, edit, files, delete = flags_from_payload(payload, defaults=(1, 1, 1, 0))
    if not (view or edit or files or delete):
        return fail("请至少为管理人勾选一项权限。", 422)
    flags_label = format_flags(view, edit, files, delete)

    raw_dept = payload.get("department_id")
    try:
        department_id = (
            int(raw_dept) if raw_dept not in (None, "", "null") else None
        )
    except (TypeError, ValueError):
        return fail("部门参数无效。", 422)

    if department_id and payload.get("position_id") in (None, "", "null"):
        dept = db.execute(
            "SELECT * FROM department WHERE id = ? AND is_active = 1",
            (department_id,),
        ).fetchone()
        if dept is None:
            return fail("未找到该部门，请检查部门列表。", 404)
        existing = db.execute(
            "SELECT id FROM contract_manager WHERE contract_id = ? "
            f"AND {subject_type_sql('contract_manager')} = 'department' "
            "AND department_id = ?",
            (contract_id, department_id),
        ).fetchone()
        if existing:
            return fail("该部门已在合同管理人中，可直接修改其权限。", 409)
        scope_errors = []
        spec = _validated_scope_item(db, user, {
            "subject_type": "department", "department_id": department_id,
            "permissions": {"view": view, "edit": edit,
                            "files": files, "delete": delete},
        }, scope_errors, contract=contract)
        if spec is None:
            return fail("授权范围校验未通过。", 422, scope_errors)
        new_id = insert_scope_rows(db, [spec], user, contract_id)[0]
        db.commit()
        label = f"部门「{dept['name']}」"
        log_action("contract", "grant_manager", object_id=contract_id,
                   contract_id=contract_id,
                   detail=f"授权{label}（含下级部门）管理该合同（{flags_label}）")
        return ok(
            {"id": new_id, "department_id": department_id},
            message=f"已授权{label}（含下级部门）管理该合同（{flags_label}）。",
        )

    raw_position = payload.get("position_id")
    try:
        position_id = (
            int(raw_position)
            if raw_position not in (None, "", "null") else None
        )
    except (TypeError, ValueError):
        return fail("职位参数无效。", 422)

    if position_id:
        position = db.execute(
            "SELECT * FROM position WHERE id = ? AND is_active = 1",
            (position_id,),
        ).fetchone()
        if position is None:
            return fail("未找到该职位，请检查职位列表。", 404)
        existing = db.execute(
            "SELECT id FROM contract_manager WHERE contract_id = ? "
            f"AND {subject_type_sql('contract_manager')} = 'position' "
            "AND position_id = ?",
            (contract_id, position_id),
        ).fetchone()
        if existing:
            return fail("该职位已在合同管理人中，可直接修改其权限。", 409)
        item = {
            "subject_type": "position", "position_id": position_id,
            "permissions": {"view": view, "edit": edit,
                            "files": files, "delete": delete},
        }
        anchor_raw = payload.get("anchor_department_id")
        if anchor_raw in (None, "") and department_id is not None:
            anchor_raw = department_id
        if anchor_raw in (None, "") and normalize_position_scope(position) != "department":
            ctx = actor_assign_context(db, user)
            if ctx["scope"] != "all":
                candidate = contract["department_id"]
                if candidate not in ctx["allowed_ids"]:
                    candidate = ctx["own_id"]
                if candidate in ctx["allowed_ids"]:
                    anchor_raw = candidate
        if anchor_raw not in (None, ""):
            item["department_id"] = anchor_raw
        scope_errors = []
        spec = _validated_scope_item(db, user, item, scope_errors, contract=contract)
        if spec is None:
            return fail("授权范围校验未通过。", 422, scope_errors)
        new_id = insert_scope_rows(db, [spec], user, contract_id)[0]
        db.commit()
        label = f"职位「{position['name']}」"
        log_action("contract", "grant_manager", object_id=contract_id,
                   contract_id=contract_id,
                   detail=f"授权{label}（全体任职者）管理该合同（{flags_label}）")
        return ok(
            {"id": new_id, "position_id": position_id},
            message=f"已授权{label}（全体任职者）管理该合同（{flags_label}）。",
        )

    username = (payload.get("username") or "").strip()
    target = None
    if username:
        target = db.execute(
            "SELECT * FROM user WHERE username = ? AND is_active = 1",
            (username,),
        ).fetchone()
    elif payload.get("user_id") not in (None, ""):
        try:
            target_id = int(payload.get("user_id"))
        except (TypeError, ValueError):
            return fail("用户参数无效。", 422)
        target = db.execute(
            "SELECT * FROM user WHERE id = ? AND is_active = 1", (target_id,)
        ).fetchone()
    if target is None:
        return fail("未找到该用户，请检查用户名。", 404)
    if target["id"] == contract["owner_id"]:
        return fail("发起人本身已拥有管理权限，无需添加。", 409)
    existing = db.execute(
        "SELECT id FROM contract_manager WHERE contract_id = ? AND user_id = ?",
        (contract_id, target["id"]),
    ).fetchone()
    if existing:
        return fail("该用户已在合同管理人中，可直接修改其权限。", 409)
    scope_errors = []
    spec = _validated_scope_item(db, user, {
        "subject_type": "user", "user_id": target["id"],
        "permissions": {"view": view, "edit": edit,
                        "files": files, "delete": delete},
    }, scope_errors, contract=contract)
    if spec is None:
        return fail("授权范围校验未通过。", 422, scope_errors)

    new_id = insert_scope_rows(db, [spec], user, contract_id)[0]
    db.commit()
    log_action("contract", "grant_manager", object_id=contract_id,
               contract_id=contract_id,
               detail=f"授权 {target['display_name']} 管理该合同（{flags_label}）")
    return ok(
        {"id": new_id, "user_id": target["id"]},
        message=f"已授权 {target['display_name']} 管理该合同（{flags_label}）。",
    )


@api_bp.put("/contracts/<int:contract_id>/managers/<int:manager_id>")
@api_permission_required("contract:grant")
def update_manager(contract_id, manager_id):
    db = get_db()
    user = resolve_user()
    contract = db.execute(
        "SELECT * FROM contract WHERE id = ?", (contract_id,)
    ).fetchone()
    error = _manager_access_error(db, user, contract)
    if error:
        return error
    row = db.execute(
        "SELECT * FROM contract_manager WHERE id = ? AND contract_id = ?",
        (manager_id, contract_id),
    ).fetchone()
    if row is None:
        return fail("该管理人记录不存在。", 404)
    payload = body() or {}
    view, edit, files, delete = flags_from_payload(
        payload,
        defaults=(row["can_view"], row["can_edit"],
                  row["can_manage_files"], row["can_delete"]),
    )
    if not (view or edit or files or delete):
        return fail("请至少为管理人勾选一项权限。", 422)
    scope_errors = []
    if not check_flags_allowed(
        actor_flag_ceiling(db, user, contract=contract),
        (view, edit, files, delete), scope_errors, "管理人权限",
    ):
        return fail("授权范围校验未通过。", 422, scope_errors)
    db.execute(
        """UPDATE contract_manager
              SET can_view = ?, can_edit = ?, can_manage_files = ?,
                  can_delete = ?
            WHERE id = ? AND contract_id = ?""",
        (view, edit, files, delete, manager_id, contract_id),
    )
    db.commit()
    label = _manager_row_label(db, row)
    flags_label = format_flags(view, edit, files, delete)
    log_action("contract", "update_manager", object_id=contract_id,
               contract_id=contract_id,
               detail=f"调整 {label} 的合同管理权限为（{flags_label}）")
    return ok(
        {"id": manager_id, "can_view": view, "can_edit": edit,
         "can_manage_files": files, "can_delete": delete},
        message=f"已更新 {label} 的管理权限（{flags_label}）。",
    )


@api_bp.delete("/contracts/<int:contract_id>/managers/row/<int:manager_id>")
@api_permission_required("contract:grant")
def remove_manager_row(contract_id, manager_id):
    db = get_db()
    user = resolve_user()
    contract = db.execute(
        "SELECT * FROM contract WHERE id = ?", (contract_id,)
    ).fetchone()
    error = _manager_access_error(db, user, contract)
    if error:
        return error
    row = db.execute(
        "SELECT * FROM contract_manager WHERE id = ? AND contract_id = ?",
        (manager_id, contract_id),
    ).fetchone()
    if row is None:
        return fail("该管理人记录不存在。", 404)
    label = _manager_row_label(db, row)
    db.execute("DELETE FROM contract_manager WHERE id = ?", (manager_id,))
    db.commit()
    log_action("contract", "revoke_manager", object_id=contract_id,
               contract_id=contract_id,
               detail=f"取消 {label} 的合同管理权限")
    return ok({"id": manager_id}, message="已取消该管理人权限。")


@api_bp.delete("/contracts/<int:contract_id>/managers/<int:user_id>")
@api_permission_required("contract:grant")
def remove_manager(contract_id, user_id):
    db = get_db()
    user = resolve_user()
    contract = db.execute(
        "SELECT * FROM contract WHERE id = ?", (contract_id,)
    ).fetchone()
    error = _manager_access_error(db, user, contract)
    if error:
        return error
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


@api_bp.put("/contracts/<int:contract_id>/access-scopes")
@api_permission_required("contract:grant")
def sync_access_scopes(contract_id):
    """Replace all non-owner scope entries with a validated unified list."""
    db = get_db()
    user = resolve_user()
    contract = db.execute(
        "SELECT * FROM contract WHERE id = ?", (contract_id,)
    ).fetchone()
    error = _manager_access_error(db, user, contract)
    if error:
        return error
    payload = body() or {}
    raw = payload.get("access_scopes") if "access_scopes" in payload else payload.get("managers")
    errors = []
    specs = parse_scope_items(
        db, user, raw if raw is not None else [], errors,
        owner_id=contract["owner_id"], defaults=(1, 0, 0, 0),
        contract=contract,
    )
    if errors:
        return fail("提交的信息有误。", 422, errors)
    db.execute("DELETE FROM contract_manager WHERE contract_id = ?", (contract_id,))
    summary = insert_scope_specs(db, specs, user, contract_id)
    db.commit()
    log_action("contract", "sync_access_scopes", object_id=contract_id,
               contract_id=contract_id,
               detail=f"更新归属与授权范围：{summary or '无附加授权'}")
    return ok({"count": len(specs), "summary": summary},
              message="归属与授权范围已更新。")


BULK_ACTIONS = {
    "archive": "归档",
    "delete": "删除",
    "set_group": "设置分组",
    "add_tags": "添加标签",
    "remove_tags": "移除标签",
}
BULK_LIMIT = 200


@api_bp.post("/contracts/bulk")
@api_permission_required(*CONTRACT_READ_PERMS)
def bulk_operate_contracts():
    """Apply one common action to many selected ledger rows.

    Each contract is checked individually with the same permission rules as
    the single-contract endpoint; rows that fail are reported in ``failed``
    instead of aborting the whole batch.
    """
    user = resolve_user()
    db = get_db()
    payload = body() or {}
    action = (payload.get("action") or "").strip()
    if action not in BULK_ACTIONS:
        return fail("不支持的批量操作。", 422)
    raw_ids = payload.get("ids")
    if not isinstance(raw_ids, list):
        return fail("请选择要操作的合同。", 422)
    ids = []
    for value in raw_ids:
        try:
            contract_id = int(value)
        except (TypeError, ValueError):
            continue
        if contract_id not in ids:
            ids.append(contract_id)
    if not ids:
        return fail("请选择要操作的合同。", 422)
    if len(ids) > BULK_LIMIT:
        return fail(f"一次最多批量操作 {BULK_LIMIT} 份合同。", 422)

    perm_keys = user_permission_keys(db, user)
    from ..validators import validate_fields

    # ---- action-specific payload validation (fail fast before touching rows)
    group_name = None
    tags = None
    reason = ""
    if action == "archive":
        if "contract:archive" not in perm_keys:
            return fail("你没有归档合同的权限。", 403)
    elif action == "delete":
        reason_errors = validate_fields(
            {"reason": payload.get("reason") or ""}, labels={"reason": "删除原因"}
        )
        if reason_errors:
            return fail("提交的信息有误，请检查。", 422, reason_errors)
        reason = (payload.get("reason") or "").strip() or "批量删除"
    elif action == "set_group":
        raw_group = (payload.get("group_name") or "").strip()
        group_name = "" if raw_group in ("", "__none__") else raw_group
        group_errors = []
        _check_group(group_name, active_group_names(db), group_errors)
        if group_errors:
            return fail("提交的信息有误，请检查。", 422, group_errors)
    elif action in ("add_tags", "remove_tags"):
        tag_errors = []
        tags = normalize_tags(db, payload.get("tags") or [], tag_errors)
        if tag_errors:
            return fail("提交的信息有误，请检查。", 422, tag_errors)
        if not tags:
            return fail("请选择要操作的标签。", 422)

    placeholders = ",".join("?" for _ in ids)
    rows = db.execute(
        f"SELECT * FROM contract WHERE id IN ({placeholders}) "
        "AND deleted_at IS NULL",
        ids,
    ).fetchall()
    by_id = {row["id"]: row for row in rows}

    succeeded = 0
    failed = []
    now = now_str()

    def fail_row(contract, message):
        failed.append({
            "id": contract["id"] if contract is not None else None,
            "contract_no": contract["contract_no"] if contract is not None else "",
            "title": contract["title"] if contract is not None else "",
            "message": message,
        })

    for contract_id in ids:
        contract = by_id.get(contract_id)
        if contract is None:
            fail_row(None, "合同不存在或已被删除。")
            continue
        locked = contract["status"] in ("archived", "terminated")

        if action == "archive":
            if not can_operate_contract(user, contract):
                fail_row(contract, "你没有权限归档这份合同。")
                continue
            if contract["status"] != "signed":
                fail_row(contract, "只有已签署的合同可以归档。")
                continue
            db.execute(
                "UPDATE contract SET status = 'archived', updated_at = ? "
                "WHERE id = ?",
                (now, contract_id),
            )
            log_action("contract", "archive", object_id=contract_id,
                       contract_id=contract_id, detail="批量归档合同")
        elif action == "delete":
            if not can_delete_contract(user, contract):
                fail_row(contract, "你没有权限删除这份合同。")
                continue
            db.execute(
                "UPDATE contract SET deleted_at = ?, updated_at = ? WHERE id = ?",
                (now, now, contract_id),
            )
            cancel_contract_approvals(db, contract_id)
            purge_notifications_for_contract(db, contract_id)
            log_action(
                "contract", "delete", object_id=contract_id,
                contract_id=contract_id,
                detail=(f"批量删除合同 {contract['contract_no']} · "
                        f"{contract['title']}；原因：{reason}"),
            )
        elif action == "set_group":
            if locked:
                fail_row(contract, "已归档或终止的合同不可修改。")
                continue
            if not can_operate_contract(user, contract):
                fail_row(contract, "你没有权限修改这份合同。")
                continue
            db.execute(
                "UPDATE contract SET group_name = ?, updated_at = ? WHERE id = ?",
                (group_name or None, now, contract_id),
            )
            log_action(
                "contract", "update", object_id=contract_id,
                contract_id=contract_id,
                detail=f"批量设置分组 → {group_name or '未分组'}",
            )
        elif action in ("add_tags", "remove_tags"):
            if locked:
                fail_row(contract, "已归档或终止的合同不可修改。")
                continue
            if not can_operate_contract(user, contract):
                fail_row(contract, "你没有权限修改这份合同。")
                continue
            existing = [
                row["tag"] for row in db.execute(
                    "SELECT tag FROM contract_tag WHERE contract_id = ? "
                    "ORDER BY id",
                    (contract_id,),
                ).fetchall()
            ]
            if action == "add_tags":
                merged = existing + [tag for tag in tags if tag not in existing]
            else:
                merged = [tag for tag in existing if tag not in tags]
            save_contract_tags(db, contract_id, merged)
            db.execute(
                "UPDATE contract SET updated_at = ? WHERE id = ?",
                (now, contract_id),
            )
            log_action(
                "contract", "update", object_id=contract_id,
                contract_id=contract_id,
                detail=(f"批量{'添加' if action == 'add_tags' else '移除'}标签："
                        f"{'、'.join(tags)}"),
            )
        succeeded += 1

    db.commit()
    action_label = BULK_ACTIONS[action]
    if succeeded:
        log_action("contract", f"bulk_{action}",
                   detail=(f"批量{action_label}：成功 {succeeded} 份，"
                           f"失败 {len(failed)} 份"))
    return ok({
        "action": action,
        "total": len(ids),
        "succeeded": succeeded,
        "failed": failed,
    }, message=(
        f"批量{action_label}完成：成功 {succeeded} 份"
        + (f"，{len(failed)} 份未处理" if failed else "")
        + "。"
    ))


# ---------------------------------------------------------------------------
# Group summary + export
# ---------------------------------------------------------------------------
@api_bp.get("/contracts/group-summary")
@api_permission_required("group:read", "group:manage",
                         "contract:read", "dashboard:read")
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
    return ok({"items": rows, "can_manage": has_permission(db, user, "group:manage")})


@api_bp.get("/contracts/tag-summary")
@api_permission_required("tag:read", "tag:manage",
                         "contract:read", "dashboard:read")
def tag_summary():
    """Per-tag summary of visible contracts (mirrors group_summary).

    A contract may carry several tags, so it is counted under each of its
    tags; the top-level ``totals`` use DISTINCT contracts so they stay exact.
    "未打标签" covers contracts without any tag row.
    """
    from ..permissions import visible_contract_where

    db = get_db()
    user = resolve_user()
    scope_sql, scope_params = visible_contract_where(user)
    today = date.today().isoformat()
    soon = (date.today() + timedelta(days=30)).isoformat()

    agg = {
        row["tag"]: row
        for row in db.execute(
            f"""SELECT TRIM(ct.tag) AS tag,
                       COUNT(DISTINCT c.id) AS total_count,
                       COUNT(DISTINCT CASE WHEN c.status NOT IN ('archived', 'terminated')
                                           THEN c.id END) AS active_count,
                       COUNT(DISTINCT CASE WHEN c.end_date >= ? AND c.end_date <= ?
                                                 AND c.status NOT IN ('archived', 'terminated')
                                           THEN c.id END) AS due_count,
                       COUNT(DISTINCT CASE WHEN c.source = 'external'
                                           THEN c.id END) AS external_count,
                       COALESCE(SUM(COALESCE(c.amount, 0)), 0) AS amount_sum
                  FROM contract c
                  JOIN contract_tag ct ON ct.contract_id = c.id
                 WHERE ({scope_sql}) AND TRIM(ct.tag) != ''
                 GROUP BY TRIM(ct.tag)""",
            [today, soon] + scope_params,
        ).fetchall()
    }

    untagged = db.execute(
        f"""SELECT COUNT(*) AS total_count,
                   SUM(CASE WHEN c.status NOT IN ('archived', 'terminated')
                            THEN 1 ELSE 0 END) AS active_count,
                   SUM(CASE WHEN c.end_date >= ? AND c.end_date <= ?
                                 AND c.status NOT IN ('archived', 'terminated')
                            THEN 1 ELSE 0 END) AS due_count,
                   SUM(CASE WHEN c.source = 'external' THEN 1 ELSE 0 END) AS external_count,
                   COALESCE(SUM(COALESCE(c.amount, 0)), 0) AS amount_sum
              FROM contract c
             WHERE ({scope_sql})
               AND NOT EXISTS (SELECT 1 FROM contract_tag ct WHERE ct.contract_id = c.id)""",
        [today, soon] + scope_params,
    ).fetchone()

    totals_row = db.execute(
        f"""SELECT COUNT(*) AS total_count,
                   SUM(CASE WHEN EXISTS (SELECT 1 FROM contract_tag ct
                                          WHERE ct.contract_id = c.id)
                            THEN 1 ELSE 0 END) AS tagged_count,
                   SUM(CASE WHEN c.status NOT IN ('archived', 'terminated')
                            THEN 1 ELSE 0 END) AS active_count,
                   SUM(CASE WHEN c.end_date >= ? AND c.end_date <= ?
                                 AND c.status NOT IN ('archived', 'terminated')
                            THEN 1 ELSE 0 END) AS due_count,
                   COALESCE(SUM(COALESCE(c.amount, 0)), 0) AS amount_sum
              FROM contract c
             WHERE ({scope_sql})""",
        [today, soon] + scope_params,
    ).fetchone()

    # ---- 续签状态：按标签下「最近到期」的未终止合同判断是否需要续签/换公司签订 ----
    renewal = tag_renewal_state(db, scope_sql, scope_params)

    def summary(label, row=None, **extra):
        def val(key):
            return (row[key] if row is not None and row[key] is not None else 0)

        item = {
            "tag": label,
            "tag_label": label or "未打标签",
            "total_count": val("total_count"),
            "active_count": val("active_count"),
            "due_count": val("due_count"),
            "external_count": val("external_count"),
            "amount_sum": val("amount_sum"),
            "renewal_status": "none",
            "renewal_label": "—",
            "renewal_hint": "",
            "latest_contract_id": None,
            "latest_contract_no": "",
            "latest_contract_title": "",
            "latest_counterparty": "",
            "latest_end_date": "",
            "latest_status": "",
            "latest_renewed": False,
            "latest_switched": False,
            "days_left": None,
            "renewal_enabled": True,
        }
        item.update(extra)
        if not item.get("untagged"):
            info = renewal.get(item["tag"])
            if info:
                item.update(info)
            if not item.get("renewal_enabled", True):
                # 单次/一次性合同标签（如单次设备维修、单次技术支持）：不做续签提醒。
                item.update({
                    "renewal_status": "not_required",
                    "renewal_label": "无需续签",
                    "renewal_hint": "一次性/单次合同，不参与续签提醒",
                })
            elif not info and item["active_count"] > 0:
                item.update({
                    "renewal_status": "no_end_date",
                    "renewal_label": "未设到期日",
                    "renewal_hint": "标签下合同均未设置到期日期",
                })
        else:
            item["renewal_hint"] = "未打标签，不参与续签提醒"
        return item

    master_rows = db.execute(
        """SELECT id, name, group_name, description, is_active, renewal_enabled
             FROM contract_tag_master
            ORDER BY CASE WHEN group_name IS NULL OR group_name = '' THEN 1 ELSE 0 END,
                     group_name, sort_order, name"""
    ).fetchall()

    rows = []
    seen = set()
    active_tags = 0
    for tag in master_rows:
        name = tag["name"]
        seen.add(name)
        if tag["is_active"]:
            active_tags += 1
        rows.append(summary(
            name,
            agg.get(name),
            tag_id=tag["id"],
            group_name=tag["group_name"] or "",
            description=tag["description"] or "",
            is_active=bool(tag["is_active"]),
            renewal_enabled=bool(tag["renewal_enabled"]),
            untagged=False,
        ))
    # Legacy associations (not in the master list) still surface so nothing
    # counted in contracts is silently dropped from the view.
    for name in sorted(set(agg) - seen):
        rows.append(summary(name, agg[name], group_name="", description="", is_active=True, untagged=False))
    rows.append(summary("", untagged, group_name="", description="", is_active=True, untagged=True))

    renewal_expired_count = sum(
        1 for item in rows if not item["untagged"] and item["renewal_status"] == "expired"
    )
    renewal_expiring_count = sum(
        1 for item in rows if not item["untagged"] and item["renewal_status"] == "expiring"
    )

    totals = {
        "tag_count": active_tags,
        "total_count": totals_row["total_count"] or 0,
        "tagged_count": totals_row["tagged_count"] or 0,
        "untagged_count": untagged["total_count"] or 0,
        "active_count": totals_row["active_count"] or 0,
        "due_count": totals_row["due_count"] or 0,
        "renewal_expired_count": renewal_expired_count,
        "renewal_expiring_count": renewal_expiring_count,
        "renewal_alert_count": renewal_expired_count + renewal_expiring_count,
        "amount_sum": totals_row["amount_sum"] or 0,
    }
    return ok({
        "items": rows,
        "totals": totals,
        "can_manage": has_permission(db, user, "tag:manage"),
    })


@api_bp.get("/contracts/export")
@api_permission_required("contract:export")
def export_contracts():
    filter_errors = _validate_filter_args()
    if filter_errors:
        return fail("筛选条件有误，请检查。", 422, filter_errors)
    user = resolve_user()
    db = get_db()
    where, params, _filters = _build_filters(user, request.args)
    # Selected rows export: ``ids=1,2,3`` narrows the filtered list further
    # while keeping the visibility scope enforced by _build_filters.
    raw_ids = (request.args.get("ids") or "").strip()
    if raw_ids:
        selected_ids = []
        for token in raw_ids.split(","):
            token = token.strip()
            if token.isdigit() and int(token) not in selected_ids:
                selected_ids.append(int(token))
        if not selected_ids:
            return fail("所选合同参数无效。", 422)
        placeholders = ",".join("?" for _ in selected_ids)
        where += f" AND c.id IN ({placeholders})"
        params = list(params) + selected_ids
    rows, _total, _pages = _query_contracts(where, params, 1, per_page=100000)

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "合同台账"
    sheet.append([
        "合同编号", "标题", "来源", "分组", "合同类型", "相对方", "金额",
        "计价方式", "处理费用明细", "币种",
        "开始日期", "签订日期", "结束日期", "负责人", "部门", "状态",
        "签署人", "原件位置", "备注", "创建时间",
    ])
    fee_map = _fee_items_summary(db, [row["id"] for row in rows])
    for row in rows:
        sheet.append([
            row["contract_no"], row["title"],
            {"external": "外部登记", "signed": "已签录入"}.get(
                row["source"], "系统内创建"
            ),
            row["group_name"], row["contract_type"], row["counterparty"],
            row["amount"], dict_label(db, "pricing_type", row["pricing_type"]),
            fee_map.get(row["id"], ""), row["currency"],
            row["start_date"], row["signed_date"],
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
