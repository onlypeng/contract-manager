"""Contract CRUD, ledger listing, detail, export and lifecycle actions."""
from datetime import date, timedelta
from io import BytesIO

from flask import (
    Blueprint, abort, current_app, flash, g, redirect, render_template,
    request, send_file, url_for,
)
from openpyxl import Workbook

from .approvals import create_approval_instance
from .db import get_db
from .dictionaries import active_dict_values, dict_default, dict_label, dict_options
from .tags import active_tag_names
from .files import has_current_sealed_scan, save_contract_file
from .groups import active_group_names, group_choices
from .permissions import (
    can_edit_contract, can_manage_contract, can_view_contract,
    contract_access_required, current_user, login_required, role_required,
    visible_contract_where,
)
from .utils import (
    generate_contract_no, log_action, now_str, parse_amount, parse_form_date,
    validate_date_order,
)


PER_PAGE = 20
SORT_OPTIONS = {
    "updated_desc": "c.updated_at DESC, c.id DESC",
    "end_asc": ("CASE WHEN c.end_date IS NULL THEN 1 ELSE 0 END, "
                "c.end_date ASC, c.id DESC"),
    "end_desc": ("CASE WHEN c.end_date IS NULL THEN 1 ELSE 0 END, "
                 "c.end_date DESC, c.id DESC"),
    "signed_desc": ("CASE WHEN c.signed_date IS NULL THEN 1 ELSE 0 END, "
                    "c.signed_date DESC, c.id DESC"),
    "amount_desc": "c.amount DESC, c.id DESC",
}
SORT_LABELS = {
    "updated_desc": "最近更新",
    "end_asc": "到期日（近→远）",
    "end_desc": "到期日（远→近）",
    "signed_desc": "签订日期（新→旧）",
    "amount_desc": "金额（高→低）",
}
STATUS_LABELS = {
    "draft": "草稿",
    "approving": "审批中",
    "approved": "已通过",
    "signed": "已签署",
    "archived": "已归档",
    "terminated": "已终止",
}


def _check_group(name, allowed, errors):
    """Reject free-text group names that are not in the master table."""
    if name and name not in allowed:
        errors.append(f"分组「{name}」不在有效分组中，请从下拉框选择或在分组管理中创建。")


def _split_tag_values(raw):
    """Normalise JSON arrays / form lists / comma-or-顿号 separated strings."""
    if raw is None:
        return []
    if isinstance(raw, str):
        raw_items = [raw]
    elif isinstance(raw, (list, tuple, set)):
        raw_items = list(raw)
    else:
        raw_items = [raw]
    values = []
    for item in raw_items:
        if item is None:
            continue
        text = str(item).strip()
        if not text:
            continue
        for part in text.replace("，", ",").replace("、", ",").split(","):
            part = part.strip()
            if part:
                values.append(part)
    return values


def normalize_tags(db, raw, errors, allowed_legacy=None):
    """Validate & de-duplicate contract tags against the tag master.

    Empty is valid. Values must be active tags, except values the contract
    already stores so historical rows stay editable after a tag is disabled.
    """
    values = _split_tag_values(raw)
    allowed = active_tag_names(db)
    if allowed_legacy:
        allowed |= set(allowed_legacy)
    cleaned = []
    seen = set()
    for value in values:
        if value not in allowed:
            errors.append(f"标签「{value}」不在启用的标签列表中，请从标签管理中添加或启用。")
            continue
        if value not in seen:
            seen.add(value)
            cleaned.append(value)
    return cleaned


def save_contract_tags(db, contract_id, values):
    """Replace a contract's tags while preserving existing row ids."""
    existing = {
        row["tag"] for row in db.execute(
            "SELECT tag FROM contract_tag WHERE contract_id = ?",
            (contract_id,),
        ).fetchall()
    }
    new_values = set(values or [])
    for value in existing - new_values:
        db.execute(
            "DELETE FROM contract_tag WHERE contract_id = ? AND tag = ?",
            (contract_id, value),
        )
    for value in values or []:
        if value not in existing:
            db.execute(
                "INSERT OR IGNORE INTO contract_tag "
                "(contract_id, tag, created_at) VALUES (?, ?, ?)",
                (contract_id, value, now_str()),
            )


def contract_tag_map(db, contract_ids):
    """Map contract id -> [{value, label}] ordered as entered."""
    ids = sorted({int(cid) for cid in contract_ids if cid is not None})
    result = {cid: [] for cid in ids}
    if not ids:
        return result
    placeholders = ",".join("?" for _ in ids)
    rows = db.execute(
        f"""SELECT contract_id, tag
              FROM contract_tag
             WHERE contract_id IN ({placeholders})
             ORDER BY id""",
        ids,
    ).fetchall()
    for row in rows:
        result[row["contract_id"]].append(
            {"value": row["tag"], "label": row["tag"]}
        )
    return result


def tag_renewal_state(db, scope_sql, scope_params, today=None):
    """Per-tag renewal state derived from each tag's latest active contract.

    Shared by the tag summary view and the workbench renewal reminders so both
    surfaces apply identical rules: expired / expiring (≤30 days) / pending
    (draft or approving renewal) / active, including renewed-from and
    counterparty-switch detection.
    """
    today_date = today or date.today()
    rows = db.execute(
        f"""SELECT TRIM(ct.tag) AS tag, c.id, c.contract_no, c.title,
                   c.counterparty, c.start_date, c.end_date, c.status,
                   c.source, c.renewed_from_id
              FROM contract c
              JOIN contract_tag ct ON ct.contract_id = c.id
             WHERE ({scope_sql}) AND TRIM(ct.tag) != ''
               AND c.status NOT IN ('archived', 'terminated')
               AND c.end_date IS NOT NULL AND TRIM(c.end_date) != ''
             ORDER BY c.end_date ASC, c.id ASC""",
        scope_params,
    ).fetchall()
    contracts_by_tag = {}
    for row in rows:
        contracts_by_tag.setdefault(row["tag"], []).append(row)

    pending_labels = {"draft": "草稿", "approving": "审批中"}
    renewal = {}
    for tag_name, tag_rows in contracts_by_tag.items():
        latest = tag_rows[-1]
        previous = tag_rows[-2] if len(tag_rows) > 1 else None
        raw_end = str(latest["end_date"] or "").strip()[:10]
        try:
            end_day = date.fromisoformat(raw_end)
        except ValueError:
            end_day = None
        linked = bool(latest["renewed_from_id"])
        switched = bool(
            not linked and previous is not None
            and (previous["counterparty"] or "").strip() != (latest["counterparty"] or "").strip()
        )
        days_left = None
        if end_day is None:
            state, label, hint = "no_end_date", "未设到期日", "合同到期日期格式无效"
        else:
            days_left = (end_day - today_date).days
            if latest["status"] in ("draft", "approving"):
                state = "pending"
                label = "续签办理中" if linked else "办理中"
                hint = f"{pending_labels.get(latest['status'], latest['status'])} · 有效期至 {raw_end}"
            elif days_left < 0:
                state = "expired"
                label = "已到期需续签"
                hint = f"已到期 {-days_left} 天 · 需续签或更换公司签订"
            elif days_left <= 30:
                state = "expiring"
                label = "即将到期"
                hint = f"{days_left} 天后到期 · 需续签或更换公司签订"
            else:
                state = "active"
                label = "已续签" if linked else ("已换公司签订" if switched else "有效")
                hint = f"有效至 {raw_end}"
        renewal[tag_name] = {
            "renewal_status": state,
            "renewal_label": label,
            "renewal_hint": hint,
            "latest_contract_id": latest["id"],
            "latest_contract_no": latest["contract_no"],
            "latest_contract_title": latest["title"],
            "latest_counterparty": latest["counterparty"],
            "latest_end_date": latest["end_date"],
            "latest_status": latest["status"],
            "latest_renewed": linked,
            "latest_switched": switched,
            "days_left": days_left,
        }
    return renewal


def _department_options(db):
    """Active department names for the contract form's autocomplete list."""
    return [
        row["name"] for row in db.execute(
            "SELECT name FROM department WHERE is_active = 1 "
            "ORDER BY sort_order, name"
        ).fetchall()
    ]


def _department_id(db, name):
    """Link the (text) department value to its master row when one exists."""
    if not name:
        return None
    row = db.execute(
        "SELECT id FROM department WHERE name = ?", (name.strip(),)
    ).fetchone()
    return row["id"] if row else None


DEFAULT_ARCHIVE_LOCATION = "合同档案（纸质原件）"


def unified_archive_location():
    """Company-wide paper-original archive directory (same for every contract).

    Configurable via ``CONTRACT_ARCHIVE_LOCATION``; never derived from the
    creator, department or a per-user default anymore.
    """
    try:
        configured = current_app.config.get("CONTRACT_ARCHIVE_LOCATION")
    except RuntimeError:
        configured = None
    if not configured:
        import os

        configured = os.environ.get("CONTRACT_ARCHIVE_LOCATION")
    return (configured or "").strip() or DEFAULT_ARCHIVE_LOCATION


def auto_original_location(user=None):
    """Return the unified archive directory for a contract.

    Kept with the old signature (``user`` ignored) so existing call sites and
    legacy routes keep working while all contracts share one directory.
    """
    return unified_archive_location()


def _dict_form_options(db, contract_type=None, currency=None):
    """Build dictionary-backed select options for contract forms."""
    return {
        "type_options": dict_options(db, "contract_type", current=contract_type),
        "currency_options": dict_options(db, "currency", current=currency),
    }


def _check_contract_enums(db, form, errors, current=None):
    """Validate contract type / currency against active dictionary values.

    On edit the previously stored value is always accepted so historical rows
    remain editable even if their option was later removed from the dictionary.
    """
    contract_type_raw = (form.get("contract_type", "") or "").strip()
    legacy_type = current["contract_type"] if current else None
    allowed_types = active_dict_values(db, "contract_type")
    if legacy_type:
        allowed_types.add(legacy_type)
    contract_type = contract_type_raw
    if not contract_type:
        errors.append("合同类型不能为空，请在字典维护中添加选项。")
    elif contract_type not in allowed_types:
        errors.append(f"合同类型「{contract_type}」不在启用字典中，请从下拉框选择。")

    currency_raw = (form.get("currency", "") or "").strip() or dict_default(db, "currency", "CNY")
    legacy_currency = current["currency"] if current else None
    allowed_currencies = active_dict_values(db, "currency")
    if legacy_currency:
        allowed_currencies.add(legacy_currency)
    currency = currency_raw
    if currency not in allowed_currencies:
        errors.append(f"币种「{currency}」不在启用字典中，请从下拉框选择。")
    return contract_type, currency


def _build_filters(user, args):
    """Translate query-string filters into a safe WHERE clause."""
    scope_sql, scope_params = visible_contract_where(user)
    conditions = [f"({scope_sql})"]
    params = list(scope_params)

    status = args.get("status", "").strip()
    contract_type = args.get("contract_type", "").strip()
    keyword = args.get("keyword", "").strip()
    source = args.get("source", "").strip()
    group_name = args.get("group_name", "").strip()
    tag = (args.get("tag") or args.get("waste_type") or "").strip()
    tag_group = (args.get("tag_group") or "").strip()
    raw_pricing = (
        args.getlist("pricing_type") if hasattr(args, "getlist")
        else [args.get("pricing_type", "")]
    )
    pricing_values = []
    legacy_pricing_groups = {
        "payment": ("fixed_total", "mixed"),
        "variable": ("unit_price", "mixed"),
    }
    for raw in raw_pricing:
        for token in str(raw or "").split(","):
            token = token.strip()
            if not token:
                continue
            expanded = legacy_pricing_groups.get(token, (token,))
            for value in expanded:
                if value not in pricing_values:
                    pricing_values.append(value)
    expiry = (args.get("expiry") or "").strip()
    fee_item = (args.get("fee_item") or "").strip()
    fee_unit = (args.get("fee_unit") or "").strip()
    counterparty = (args.get("counterparty") or "").strip()
    date_from = args.get("date_from", "").strip()
    date_to = args.get("date_to", "").strip()
    sort = args.get("sort", "updated_desc").strip()
    if sort not in SORT_OPTIONS:
        sort = "updated_desc"

    if status:
        conditions.append("c.status = ?")
        params.append(status)
    if source:
        conditions.append("c.source = ?")
        params.append(source)
    if pricing_values:
        # Multi-select: any combination of the three mutually exclusive modes
        # (e.g. fixed_total,mixed = contracts carrying a payment amount).
        placeholders = ",".join("?" for _ in pricing_values)
        conditions.append(f"c.pricing_type IN ({placeholders})")
        params.extend(pricing_values)
    if expiry in ("overdue", "within30", "31_90", "90plus"):
        today = date.today()
        d30 = (today + timedelta(days=30)).isoformat()
        d90 = (today + timedelta(days=90)).isoformat()
        conditions.append(
            "c.end_date IS NOT NULL AND c.status NOT IN ('archived', 'terminated')"
        )
        if expiry == "overdue":
            conditions.append("c.end_date < ?")
            params.append(today.isoformat())
        elif expiry == "within30":
            conditions.append("c.end_date >= ? AND c.end_date <= ?")
            params.extend([today.isoformat(), d30])
        elif expiry == "31_90":
            conditions.append("c.end_date > ? AND c.end_date <= ?")
            params.extend([d30, d90])
        else:
            conditions.append("c.end_date > ?")
            params.append(d90)
    if counterparty:
        conditions.append("TRIM(c.counterparty) = ?")
        params.append(counterparty)
    if fee_item or fee_unit:
        # Contracts carrying a processing-fee row for this item (and unit).
        sub = "EXISTS (SELECT 1 FROM contract_fee_item fi WHERE fi.contract_id = c.id"
        sub_params = []
        if fee_item:
            sub += " AND TRIM(fi.item_name) = ?"
            sub_params.append(fee_item)
        if fee_unit:
            sub += " AND COALESCE(TRIM(fi.price_unit), '') = ?"
            sub_params.append(fee_unit)
        conditions.append(sub + ")")
        params.extend(sub_params)
    if group_name == "__none__":
        conditions.append("(c.group_name IS NULL OR c.group_name = '')")
    elif group_name:
        conditions.append("c.group_name = ?")
        params.append(group_name)
    if contract_type:
        conditions.append("c.contract_type = ?")
        params.append(contract_type)
    if tag == "__none__":
        conditions.append(
            "NOT EXISTS (SELECT 1 FROM contract_tag ct WHERE ct.contract_id = c.id)"
        )
    elif tag:
        conditions.append(
            "EXISTS (SELECT 1 FROM contract_tag ct "
            "WHERE ct.contract_id = c.id AND ct.tag = ?)"
        )
        params.append(tag)
    if tag_group:
        conditions.append(
            "EXISTS (SELECT 1 FROM contract_tag ct "
            "JOIN contract_tag_master tm ON tm.name = ct.tag "
            "WHERE ct.contract_id = c.id AND tm.group_name = ?)"
        )
        params.append(tag_group)
    if keyword:
        # LIKE always works and also covers short keywords (<3 chars) that the
        # trigram FTS index cannot match. It now spans remark and the filled
        # template body (template_values) as well as the basic columns.
        like_sql = (
            "(c.title LIKE ? OR c.contract_no LIKE ? OR c.counterparty LIKE ? "
            "OR COALESCE(c.remark, '') LIKE ? OR COALESCE(c.template_values, '') LIKE ?)"
        )
        like = f"%{keyword}%"
        like_params = [like, like, like, like, like]
        db = get_db()
        fts_present = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='contract_fts'"
        ).fetchone()
        from .search import fts_condition
        fts_sql, fts_params = fts_condition(keyword)
        if fts_present and fts_sql:
            conditions.append(f"(({like_sql}) OR {fts_sql})")
            params.extend(like_params + fts_params)
        else:
            conditions.append(like_sql)
            params.extend(like_params)
    if date_from:
        conditions.append("c.end_date >= ?")
        params.append(date_from)
    if date_to:
        conditions.append("c.end_date <= ?")
        params.append(date_to)

    return " AND ".join(conditions), params, {
        "status": status,
        "contract_type": contract_type,
        "keyword": keyword,
        "source": source,
        "group_name": group_name,
        "tag": tag,
        "tag_group": tag_group,
        "pricing_type": ",".join(pricing_values),
        "expiry": expiry,
        "fee_item": fee_item,
        "fee_unit": fee_unit,
        "counterparty": counterparty,
        "date_from": date_from,
        "date_to": date_to,
        "sort": sort,
    }


def _query_contracts(where, params, page, per_page=PER_PAGE, sort="updated_desc"):
    db = get_db()
    sort_sql = SORT_OPTIONS.get(sort, SORT_OPTIONS["updated_desc"])
    total = db.execute(
        f"SELECT COUNT(*) AS c FROM contract c WHERE {where}", params
    ).fetchone()["c"]
    rows = db.execute(
        f"""SELECT c.*, u.display_name AS owner_name,
                   (SELECT COUNT(*) FROM contract_file f
                     WHERE f.contract_id = c.id
                       AND f.file_category = 'sealed_scan'
                       AND f.is_current = 1
                       AND f.deleted_at IS NULL) AS sealed_count
              FROM contract c
              JOIN user u ON u.id = c.owner_id
             WHERE {where}
             ORDER BY {sort_sql}
             LIMIT ? OFFSET ?""",
        params + [per_page, (page - 1) * per_page],
    ).fetchall()
    total_pages = max(1, (total + per_page - 1) // per_page)
    return rows, total, total_pages


