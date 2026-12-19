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

contracts_bp = Blueprint("contracts", __name__)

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


@contracts_bp.route("/")
@login_required
def dashboard():
    db = get_db()
    user = current_user()
    scope_sql, scope_params = visible_contract_where(user)

    counts = {}
    for status in ("draft", "approving", "approved", "signed", "archived", "terminated"):
        row = db.execute(
            f"SELECT COUNT(*) AS c FROM contract c WHERE {scope_sql} AND c.status = ?",
            scope_params + [status],
        ).fetchone()
        counts[status] = row["c"]

    today = date.today()
    soon = (today + timedelta(days=30)).isoformat()
    due_soon = db.execute(
        f"""SELECT c.* FROM contract c
             WHERE {scope_sql}
               AND c.end_date IS NOT NULL
               AND c.end_date >= ?
               AND c.end_date <= ?
               AND c.status NOT IN ('archived', 'terminated')
             ORDER BY c.end_date ASC LIMIT 20""",
        scope_params + [today.isoformat(), soon],
    ).fetchall()

    my_todos = db.execute(
        """SELECT n.*, c.id AS contract_id, c.title, c.contract_no,
                  c.status AS contract_status
             FROM approval_node n
             JOIN approval_instance i ON n.instance_id = i.id
             JOIN contract c ON i.contract_id = c.id
            WHERE n.approver_id = ?
              AND n.result = 'pending'
              AND i.status = 'pending'
              AND n.node_order = i.current_node_order
            ORDER BY n.created_at LIMIT 20""",
        (user["id"],),
    ).fetchall()

    pending_sealed = db.execute(
        f"""SELECT c.* FROM contract c
             WHERE {scope_sql}
               AND c.status = 'approved'
               AND NOT EXISTS (
                   SELECT 1 FROM contract_file f
                    WHERE f.contract_id = c.id
                      AND f.file_category = 'sealed_scan'
                      AND f.is_current = 1
                      AND f.deleted_at IS NULL)
             ORDER BY c.updated_at DESC LIMIT 20""",
        scope_params,
    ).fetchall()

    return render_template(
        "dashboard.html",
        counts=counts,
        status_labels=STATUS_LABELS,
        due_soon=due_soon,
        my_todos=my_todos,
        pending_sealed=pending_sealed,
        today=today.isoformat(),
        soon=soon,
    )


@contracts_bp.route("/contracts")
@login_required
def list_contracts():
    user = current_user()
    page = max(1, request.args.get("page", 1, type=int) or 1)
    where, params, filters = _build_filters(user, request.args)
    rows, total, total_pages = _query_contracts(
        where, params, page, sort=filters["sort"]
    )

    db = get_db()
    types = dict_options(db, "contract_type", include_inactive=True)
    # Only non-empty filters are echoed back, so chip removal links stay clean.
    active_filters = {k: v for k, v in filters.items() if v}
    if active_filters.get("sort") == "updated_desc":
        active_filters.pop("sort")
    return render_template(
        "contracts/list.html",
        contracts=rows,
        total=total,
        page=page,
        total_pages=total_pages,
        filters=filters,
        active_filters=active_filters,
        types=types,
        group_options=group_choices(
            db, current=filters["group_name"], include_inactive=True
        ),
        sort_labels=SORT_LABELS,
        status_labels=STATUS_LABELS,
    )


@contracts_bp.route("/contracts/new", methods=["GET", "POST"])
@role_required("business", "legal")
def new_contract():
    db = get_db()
    templates = db.execute(
        "SELECT * FROM contract_template WHERE is_active = 1 ORDER BY id DESC"
    ).fetchall()

    if request.method == "POST":
        form = request.form
        title = form.get("title", "").strip()
        counterparty = form.get("counterparty", "").strip()
        errors = []
        if not (title and counterparty):
            errors.append("标题和相对方均为必填项。")
        contract_type, currency = _check_contract_enums(db, form, errors)
        amount = parse_amount(form.get("amount", ""), errors)
        start_date = parse_form_date(form.get("start_date", ""), "开始日期", errors)
        signed_date = parse_form_date(form.get("signed_date", ""), "签订日期", errors)
        end_date = parse_form_date(form.get("end_date", ""), "结束日期", errors)
        validate_date_order(start_date, signed_date, end_date, errors)
        _check_group(form.get("group_name", "").strip(),
                     active_group_names(db), errors)
        if errors:
            for error in errors:
                flash(error, "danger")
            return render_template(
                "contracts/form.html", contract=None, templates=templates,
                department_options=_department_options(db),
                form=form, status_labels=STATUS_LABELS,
                group_options=group_choices(
                    db, current=form.get("group_name", "").strip(),
                    include_inactive=False,
                ),
                **_dict_form_options(db, contract_type, currency),
            )

        template_id = form.get("template_id", type=int) or None
        now = now_str()
        contract_no = generate_contract_no(db)
        # The paper-original location is assigned from the logged-in user's
        # profile, never from a form field.
        location = auto_original_location(current_user())
        cursor = db.execute(
            """INSERT INTO contract
                 (contract_no, title, contract_type, counterparty, amount, currency,
                  start_date, signed_date, end_date, owner_id, department, department_id,
                  template_id, group_name, status, original_location, remark,
                  created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'draft', ?, ?, ?, ?)""",
            (
                contract_no, title, contract_type, counterparty, amount, currency,
                start_date, signed_date, end_date,
                current_user()["id"],
                form.get("department", "").strip() or current_user()["department"],
                _department_id(db, form.get("department", "").strip() or current_user()["department"]),
                template_id,
                form.get("group_name", "").strip() or None,
                location,
                form.get("remark", "").strip() or None,
                now, now,
            ),
        )
        contract_id = cursor.lastrowid
        db.commit()
        log_action("contract", "create", object_id=contract_id,
                   contract_id=contract_id, detail=f"创建合同 {contract_no}")
        flash(f"合同 {contract_no} 已创建。", "success")
        return redirect(url_for("contracts.detail", contract_id=contract_id))

    return render_template(
        "contracts/form.html", contract=None, templates=templates,
        department_options=_department_options(db),
        form={
            "currency": dict_default(db, "currency", "CNY"),
            "original_location": auto_original_location(current_user()),
        },
        status_labels=STATUS_LABELS,
        group_options=group_choices(db, include_inactive=False),
        **_dict_form_options(db),
    )


@contracts_bp.route("/contracts/groups")
@login_required
def groups():
    """Aggregate contracts by the user-defined group label."""
    db = get_db()
    user = current_user()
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
            "is_active": group["is_active"],
        })
        rows.append(item)
    rows.append(summary("未分组", agg.get("未分组")))
    return render_template(
        "contracts/groups.html",
        groups=rows,
        can_manage=user["role"] in ("admin", "legal"),
    )


@contracts_bp.route("/contracts/external/new", methods=["GET", "POST"])
@role_required("business", "legal")
def new_external_contract():
    """Register a contract that was drafted and sealed outside this system.

    No internal approval chain is needed: a contract with an uploaded sealed
    scan is registered directly as ``signed``; without one it lands in
    ``approved`` and shows up in the "pending sealed scan" list.
    """
    db = get_db()
    group_options = group_choices(db, include_inactive=False)
    if request.method == "POST":
        form = request.form
        title = form.get("title", "").strip()
        counterparty = form.get("counterparty", "").strip()
        raw_signed = form.get("signed_date", "").strip()
        raw_end = form.get("end_date", "").strip()
        errors = []
        if not (title and counterparty and raw_signed and raw_end):
            errors.append("标题、相对方、签订日期和到期日期均为必填项。")
        contract_type, currency = _check_contract_enums(db, form, errors)
        signed_date = parse_form_date(raw_signed, "签订日期", errors)
        end_date = parse_form_date(raw_end, "到期日期", errors)
        amount = parse_amount(form.get("amount", ""), errors)
        validate_date_order(None, signed_date, end_date, errors)
        _check_group(form.get("group_name", "").strip(),
                     active_group_names(db), errors)
        if errors:
            for error in errors:
                flash(error, "danger")
            return render_template(
                "contracts/external_form.html", form=form,
                department_options=_department_options(db),
                group_options=group_choices(
                    db, current=form.get("group_name", "").strip(),
                    include_inactive=False,
                ),
                status_labels=STATUS_LABELS,
                **_dict_form_options(db, contract_type, currency),
            )

        sealed = request.files.get("sealed_scan")
        has_sealed = bool(sealed and sealed.filename)
        status = "signed" if has_sealed else "approved"
        now = now_str()
        contract_no = generate_contract_no(db)
        location = auto_original_location(current_user())
        cursor = db.execute(
            """INSERT INTO contract
                 (contract_no, title, contract_type, counterparty, amount, currency,
                  start_date, end_date, owner_id, department, department_id, template_id,
                  source, group_name, status, signed_date, signer,
                  original_location, remark, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL,
                       'external', ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                contract_no, title, contract_type, counterparty, amount, currency,
                form.get("start_date", "").strip() or None,
                end_date,
                current_user()["id"],
                form.get("department", "").strip() or current_user()["department"],
                _department_id(db, form.get("department", "").strip() or current_user()["department"]),
                form.get("group_name", "").strip() or None,
                status,
                signed_date,
                form.get("signer", "").strip() or current_user()["display_name"],
                location,
                form.get("remark", "").strip() or None,
                now, now,
            ),
        )
        contract_id = cursor.lastrowid

        if has_sealed:
            _file_id, error = save_contract_file(
                contract_id, sealed, "sealed_scan", "main", "外部合同盖章件"
            )
            if error:
                flash(f"合同已登记，但盖章件上传失败：{error}", "warning")
        attachment = request.files.get("attachment")
        if attachment and attachment.filename:
            _file_id, error = save_contract_file(
                contract_id, attachment, "attachment", None, None
            )
            if error:
                flash(f"附件上传失败：{error}", "warning")

        db.commit()
        log_action("contract", "register_external", object_id=contract_id,
                   contract_id=contract_id,
                   detail=f"登记外部合同 {contract_no}（{counterparty}），状态 {status}")
        label = "已签署" if has_sealed else "已通过（待上传盖章件）"
        flash(f"外部合同 {contract_no} 已登记，状态：{label}。", "success")
        if not has_sealed:
            flash("请补传已盖章扫描件后再标记为已签署。", "warning")
        return redirect(url_for("contracts.detail", contract_id=contract_id))

    return render_template(
        "contracts/external_form.html", form={
            "currency": dict_default(db, "currency", "CNY"),
            "signer": current_user()["display_name"],
            "original_location": auto_original_location(current_user()),
        },
        group_options=group_options,
        department_options=_department_options(db),
        status_labels=STATUS_LABELS,
        **_dict_form_options(db),
    )


@contracts_bp.route("/contracts/<int:contract_id>/edit", methods=["GET", "POST"])
@contract_access_required(action="edit")
def edit_contract(contract_id):
    contract = g.contract
    db = get_db()
    templates = db.execute(
        "SELECT * FROM contract_template WHERE is_active = 1 ORDER BY id DESC"
    ).fetchall()

    if request.method == "POST":
        form = request.form
        title = form.get("title", "").strip()
        counterparty = form.get("counterparty", "").strip()
        errors = []
        if not (title and counterparty):
            errors.append("标题和相对方均为必填项。")
        contract_type, currency = _check_contract_enums(db, form, errors, current=contract)
        amount = parse_amount(form.get("amount", ""), errors)
        start_date = parse_form_date(form.get("start_date", ""), "开始日期", errors)
        signed_date = parse_form_date(form.get("signed_date", ""), "签订日期", errors)
        end_date = parse_form_date(form.get("end_date", ""), "结束日期", errors)
        validate_date_order(start_date, signed_date, end_date, errors)
        selected_group = form.get("group_name", "").strip()
        allowed = active_group_names(db)
        if contract["group_name"]:
            allowed.add(contract["group_name"])
        _check_group(selected_group, allowed, errors)
        if errors:
            for error in errors:
                flash(error, "danger")
            return render_template(
                "contracts/form.html", contract=contract, templates=templates,
                department_options=_department_options(db),
                form=form, status_labels=STATUS_LABELS,
                group_options=group_choices(
                    db, current=selected_group or contract["group_name"],
                    include_inactive=False,
                ),
                **_dict_form_options(db, contract_type, currency),
            )

        # Keep the stored location stable on edit; it was assigned from the
        # creator and is never user-editable. Backfill legacy empty values.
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
                title, contract_type, counterparty, amount,
                currency,
                start_date, signed_date, end_date,
                form.get("department", "").strip() or None,
                _department_id(db, form.get("department", "").strip() or None),
                form.get("template_id", type=int) or None,
                form.get("group_name", "").strip() or None,
                location,
                form.get("remark", "").strip() or None,
                now_str(), contract_id,
            ),
        )
        db.commit()
        log_action("contract", "update", object_id=contract_id,
                   contract_id=contract_id, detail="编辑合同基本信息")
        flash("合同已更新。", "success")
        return redirect(url_for("contracts.detail", contract_id=contract_id))

    return render_template(
        "contracts/form.html", contract=contract, templates=templates,
        department_options=_department_options(db),
        form=dict(contract), status_labels=STATUS_LABELS,
        group_options=group_choices(
            db, current=contract["group_name"], include_inactive=False
        ),
        **_dict_form_options(db, contract["contract_type"], contract["currency"]),
    )


@contracts_bp.route("/contracts/<int:contract_id>")
@contract_access_required()
def detail(contract_id):
    contract = g.contract
    db = get_db()
    user = current_user()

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
    all_users = db.execute(
        "SELECT id, username, display_name, department FROM user "
        "WHERE is_active = 1 ORDER BY display_name"
    ).fetchall()

    days_left = None
    if contract["end_date"] and contract["status"] not in ("archived", "terminated"):
        try:
            days_left = (date.fromisoformat(contract["end_date"]) - date.today()).days
        except ValueError:
            pass

    owner = db.execute(
        "SELECT display_name FROM user WHERE id = ?", (contract["owner_id"],)
    ).fetchone()
    owner_name = owner["display_name"] if owner else None

    has_sealed = has_current_sealed_scan(contract_id)
    privileged = user["role"] in ("admin", "legal")
    is_owner = contract["owner_id"] == user["id"]
    can_manage = can_manage_contract(user, contract)

    return render_template(
        "contracts/detail.html",
        contract=contract,
        files=files,
        instance=instance,
        nodes=nodes,
        logs=logs,
        managers=managers,
        all_users=all_users,
        owner_name=owner_name,
        has_sealed=has_sealed,
        days_left=days_left,
        privileged=privileged,
        is_owner=is_owner,
        can_manage=can_manage,
        can_grant=privileged or is_owner,
        can_edit=can_edit_contract(user, contract),
        status_labels=STATUS_LABELS,
    )


@contracts_bp.route("/contracts/<int:contract_id>/managers", methods=["POST"])
@login_required
def add_manager(contract_id):
    """Grant another user management rights over this contract."""
    db = get_db()
    user = current_user()
    contract = db.execute(
        "SELECT * FROM contract WHERE id = ?", (contract_id,)
    ).fetchone()
    if contract is None:
        abort(404)
    if user["role"] not in ("admin", "legal") and contract["owner_id"] != user["id"]:
        abort(403)
    if contract["status"] in ("archived", "terminated"):
        flash("合同已归档或终止，不能修改管理人。", "warning")
        return redirect(url_for("contracts.detail", contract_id=contract_id))

    username = request.form.get("username", "").strip()
    target = db.execute(
        "SELECT * FROM user WHERE username = ? AND is_active = 1", (username,)
    ).fetchone()
    if target is None:
        flash("未找到该用户，请检查用户名。", "danger")
    elif target["id"] == contract["owner_id"]:
        flash("发起人本身已拥有管理权限，无需添加。", "warning")
    else:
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
        flash(f"已授权 {target['display_name']} 管理该合同。", "success")
    return redirect(url_for("contracts.detail", contract_id=contract_id))


@contracts_bp.route(
    "/contracts/<int:contract_id>/managers/<int:user_id>/remove", methods=["POST"]
)
@login_required
def remove_manager(contract_id, user_id):
    """Revoke a previously granted management right."""
    db = get_db()
    user = current_user()
    contract = db.execute(
        "SELECT * FROM contract WHERE id = ?", (contract_id,)
    ).fetchone()
    if contract is None:
        abort(404)
    if user["role"] not in ("admin", "legal") and contract["owner_id"] != user["id"]:
        abort(403)
    if contract["status"] in ("archived", "terminated"):
        flash("合同已归档或终止，不能修改管理人。", "warning")
        return redirect(url_for("contracts.detail", contract_id=contract_id))
    row = db.execute(
        """SELECT cm.*, u.display_name FROM contract_manager cm
             JOIN user u ON u.id = cm.user_id
            WHERE cm.contract_id = ? AND cm.user_id = ?""",
        (contract_id, user_id),
    ).fetchone()
    if row is None:
        abort(404)
    db.execute(
        "DELETE FROM contract_manager WHERE contract_id = ? AND user_id = ?",
        (contract_id, user_id),
    )
    db.commit()
    log_action("contract", "revoke_manager", object_id=contract_id,
               contract_id=contract_id,
               detail=f"取消 {row['display_name']} 的合同管理权限")
    flash("已取消该用户的管理权限。", "success")
    return redirect(url_for("contracts.detail", contract_id=contract_id))


@contracts_bp.route("/contracts/<int:contract_id>/submit", methods=["POST"])
@login_required
def submit_contract(contract_id):
    db = get_db()
    user = current_user()
    contract = db.execute(
        "SELECT * FROM contract WHERE id = ?", (contract_id,)
    ).fetchone()
    if contract is None:
        abort(404)
    if not can_view_contract(user, contract):
        abort(403)
    if not (can_manage_contract(user, contract)
            or user["role"] in ("admin", "legal")):
        abort(403)
    if contract["status"] != "draft":
        flash("只有草稿状态的合同可以提交审批。", "warning")
        return redirect(url_for("contracts.detail", contract_id=contract_id))

    instance_id = create_approval_instance(contract_id)
    if not instance_id:
        flash("审批链未配置有效审批人，请联系管理员。", "danger")
        return redirect(url_for("contracts.detail", contract_id=contract_id))

    db.execute(
        "UPDATE contract SET status = 'approving', updated_at = ? WHERE id = ?",
        (now_str(), contract_id),
    )
    db.commit()
    log_action("contract", "submit", object_id=contract_id,
               contract_id=contract_id, detail="提交审批")
    flash("已提交审批。", "success")
    return redirect(url_for("contracts.detail", contract_id=contract_id))


@contracts_bp.route("/contracts/<int:contract_id>/sign", methods=["POST"])
@login_required
def sign_contract(contract_id):
    db = get_db()
    user = current_user()
    contract = db.execute(
        "SELECT * FROM contract WHERE id = ?", (contract_id,)
    ).fetchone()
    if contract is None:
        abort(404)
    if not can_view_contract(user, contract):
        abort(403)
    if user["role"] not in ("admin", "legal") and not can_manage_contract(user, contract):
        abort(403)
    if contract["status"] != "approved":
        flash("只有已通过的合同可以标记为已签署。", "warning")
        return redirect(url_for("contracts.detail", contract_id=contract_id))
    if not has_current_sealed_scan(contract_id):
        flash("请先上传当前有效的已盖章扫描件。", "danger")
        return redirect(url_for("contracts.detail", contract_id=contract_id))

    signed_date = request.form.get("signed_date", "").strip() or date.today().isoformat()
    signer = request.form.get("signer", "").strip() or user["display_name"]
    db.execute(
        """UPDATE contract SET status = 'signed', signed_date = ?, signer = ?,
                updated_at = ? WHERE id = ?""",
        (signed_date, signer, now_str(), contract_id),
    )
    db.commit()
    log_action("contract", "sign", object_id=contract_id,
               contract_id=contract_id, detail=f"标记已签署，签署人 {signer}")
    flash("合同已标记为已签署。", "success")
    return redirect(url_for("contracts.detail", contract_id=contract_id))


@contracts_bp.route("/contracts/<int:contract_id>/archive", methods=["POST"])
@role_required("legal")
def archive_contract(contract_id):
    db = get_db()
    contract = db.execute(
        "SELECT * FROM contract WHERE id = ?", (contract_id,)
    ).fetchone()
    if contract is None:
        abort(404)
    if contract["status"] != "signed":
        flash("只有已签署的合同可以归档。", "warning")
        return redirect(url_for("contracts.detail", contract_id=contract_id))
    db.execute(
        "UPDATE contract SET status = 'archived', updated_at = ? WHERE id = ?",
        (now_str(), contract_id),
    )
    db.commit()
    log_action("contract", "archive", object_id=contract_id,
               contract_id=contract_id, detail="归档合同")
    flash("合同已归档，之后为只读。", "success")
    return redirect(url_for("contracts.detail", contract_id=contract_id))


@contracts_bp.route("/contracts/<int:contract_id>/terminate", methods=["POST"])
@role_required("legal")
def terminate_contract(contract_id):
    db = get_db()
    contract = db.execute(
        "SELECT * FROM contract WHERE id = ?", (contract_id,)
    ).fetchone()
    if contract is None:
        abort(404)
    if contract["status"] in ("archived", "terminated"):
        flash("该合同已归档或已终止，不能重复操作。", "warning")
        return redirect(url_for("contracts.detail", contract_id=contract_id))
    reason = request.form.get("reason", "").strip() or "无"
    db.execute(
        "UPDATE contract SET status = 'terminated', updated_at = ? WHERE id = ?",
        (now_str(), contract_id),
    )
    db.commit()
    # Drop stale todo reminders if the flow is still pending at termination.
    from .notifications import clear_todos_for_contract
    clear_todos_for_contract(db, contract_id)
    log_action("contract", "terminate", object_id=contract_id,
               contract_id=contract_id, detail=f"终止合同，原因：{reason}")
    flash("合同已终止。", "success")
    return redirect(url_for("contracts.detail", contract_id=contract_id))


@contracts_bp.route("/contracts/export")
@login_required
def export_contracts():
    user = current_user()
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
            row["end_date"], row["owner_name"],
            row["department"], STATUS_LABELS.get(row["status"], row["status"]),
            row["signer"], row["original_location"], row["remark"], row["created_at"],
        ])

    output = BytesIO()
    workbook.save(output)
    output.seek(0)
    log_action("contract", "export", detail=f"导出合同台账，共 {len(rows)} 条")
    filename = f"contracts_{date.today().strftime('%Y%m%d')}.xlsx"
    return send_file(
        output,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        as_attachment=True,
        download_name=filename,
    )
