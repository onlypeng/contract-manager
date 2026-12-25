"""Workbench aggregates for the home screen."""
from datetime import date, timedelta

from ..contracts import STATUS_LABELS, contract_tag_map, tag_renewal_state
from ..db import get_db
from ..dictionaries import dict_label
from ..permissions import contract_data_scope, visible_contract_where
from ._helpers import (
    api_bp, api_login_required, api_permission_required, as_list, ok,
    resolve_user,
)


@api_bp.get("/dashboard")
@api_permission_required("dashboard:read")
def dashboard():
    db = get_db()
    user = resolve_user()
    scope_sql, scope_params = visible_contract_where(user)

    counts = {}
    for status in STATUS_LABELS:
        counts[status] = db.execute(
            f"SELECT COUNT(*) AS c FROM contract c WHERE {scope_sql} AND c.status = ?",
            scope_params + [status],
        ).fetchone()["c"]

    today = date.today()
    soon = today + timedelta(days=30)
    due_soon = db.execute(
        f"""SELECT c.id, c.contract_no, c.title, c.counterparty, c.end_date,
                   c.status, c.amount, c.currency
              FROM contract c
             WHERE {scope_sql}
               AND c.end_date IS NOT NULL
               AND c.end_date >= ? AND c.end_date <= ?
               AND c.status NOT IN ('archived', 'terminated')
             ORDER BY c.end_date ASC LIMIT 12""",
        scope_params + [today.isoformat(), soon.isoformat()],
    ).fetchall()

    tag_map = contract_tag_map(db, [row["id"] for row in due_soon])
    due_items = []
    for row in due_soon:
        item = dict(row)
        entries = tag_map.get(row["id"], [])
        item["tags"] = [entry["value"] for entry in entries]
        item["tag_labels"] = [entry["label"] for entry in entries]
        due_items.append(item)

    tag_expiring = [
        dict(row) for row in db.execute(
            f"""SELECT ct.tag AS value,
                      ct.tag AS label,
                      COUNT(DISTINCT c.id) AS count,
                      MIN(c.end_date) AS nearest_end_date
                 FROM contract c
                 JOIN contract_tag ct ON ct.contract_id = c.id
                 LEFT JOIN contract_tag_master m ON m.name = TRIM(ct.tag)
                WHERE ({scope_sql})
                  AND COALESCE(m.renewal_enabled, 1) = 1
                  AND c.end_date IS NOT NULL
                  AND c.end_date >= ? AND c.end_date <= ?
                  AND c.status NOT IN ('archived', 'terminated')
                GROUP BY ct.tag
                ORDER BY nearest_end_date ASC""",
            scope_params + [today.isoformat(), soon.isoformat()],
        ).fetchall()
    ]

    # ---- 标签续签提醒：与「标签视图」共用同一套状态口径 -------------------
    master_rows = db.execute(
        """SELECT name, group_name, renewal_enabled
             FROM contract_tag_master"""
    ).fetchall()
    master_map = {row["name"]: row for row in master_rows}
    renewal_map = tag_renewal_state(db, scope_sql, scope_params, today)
    alert_order = {"expired": 0, "expiring": 1, "pending": 2}
    tag_renewals = []
    for tag, info in renewal_map.items():
        master = master_map.get(tag)
        if master is not None and not master["renewal_enabled"]:
            continue
        if info["renewal_status"] not in alert_order:
            continue
        tag_renewals.append({
            "value": tag,
            "label": tag,
            "group_name": (master["group_name"] if master else "") or "",
            **info,
        })
    tag_renewals.sort(
        key=lambda item: (
            alert_order[item["renewal_status"]],
            item["days_left"] if item["days_left"] is not None else 999999,
            item["value"],
        )
    )
    renewal_counts = {
        "expired": sum(1 for item in tag_renewals if item["renewal_status"] == "expired"),
        "expiring": sum(1 for item in tag_renewals if item["renewal_status"] == "expiring"),
        "pending": sum(1 for item in tag_renewals if item["renewal_status"] == "pending"),
        "total": len(tag_renewals),
    }

    # ---- 最近更新合同 -----------------------------------------------------
    recent_rows = db.execute(
        f"""SELECT c.id, c.contract_no, c.title, c.counterparty, c.status,
                   c.amount, c.currency, c.pricing_type, c.source, c.updated_at
              FROM contract c
             WHERE {scope_sql}
             ORDER BY c.updated_at DESC, c.id DESC LIMIT 8""",
        scope_params,
    ).fetchall()
    recent_tags = contract_tag_map(db, [row["id"] for row in recent_rows])
    recent = []
    for row in recent_rows:
        item = dict(row)
        item["pricing_label"] = dict_label(db, "pricing_type", item["pricing_type"])
        entries = recent_tags.get(row["id"], [])
        item["tags"] = [entry["value"] for entry in entries]
        item["tag_labels"] = [entry["label"] for entry in entries]
        recent.append(item)

    my_todos = db.execute(
        """SELECT n.id AS node_id, n.node_name, n.node_order, n.created_at,
                  c.id AS contract_id, c.title, c.contract_no, c.counterparty,
                  c.status AS contract_status
             FROM approval_node n
             JOIN approval_instance i ON n.instance_id = i.id
             JOIN contract c ON i.contract_id = c.id
            WHERE n.approver_id = ?
              AND n.result = 'pending'
              AND i.status = 'pending'
              AND n.node_order = i.current_node_order
              AND c.deleted_at IS NULL
            ORDER BY n.created_at LIMIT 12""",
        (user["id"],),
    ).fetchall()

    pending_sealed = db.execute(
        f"""SELECT c.id, c.contract_no, c.title, c.counterparty, c.updated_at
              FROM contract c
             WHERE {scope_sql}
               AND c.status = 'approved'
               AND NOT EXISTS (
                   SELECT 1 FROM contract_file f
                    WHERE f.contract_id = c.id
                      AND f.file_category = 'sealed_scan'
                      AND f.is_current = 1
                      AND f.deleted_at IS NULL)
             ORDER BY c.updated_at DESC LIMIT 12""",
        scope_params,
    ).fetchall()

    return ok({
        "counts": counts,
        "total": sum(counts.values()),
        "due_soon": due_items,
        "tag_expiring": tag_expiring,
        "tag_renewals": tag_renewals,
        "renewal_counts": renewal_counts,
        "recent": recent,
        "todos": as_list(my_todos),
        "pending_sealed": as_list(pending_sealed),
        "today": today.isoformat(),
        "soon": soon.isoformat(),
        "scope_label": "全部合同" if contract_data_scope(user) == "all"
        else "本人 / 本部门 / 待我审批 / 授权管理",
    })


@api_bp.get("/dashboard/stats")
@api_permission_required("dashboard:read")
def dashboard_stats():
    """Aggregates for the workbench charts, scoped to the caller's contracts."""
    db = get_db()
    user = resolve_user()
    scope_sql, scope_params = visible_contract_where(user)

    def rows(sql, params=()):
        return [dict(r) for r in db.execute(sql, list(scope_params) + list(params)).fetchall()]

    # Amount and count grouped by lifecycle status.
    by_status = rows(
        f"""SELECT c.status AS key, COUNT(*) AS count,
                   SUM(COALESCE(c.amount, 0)) AS amount
              FROM contract c WHERE {scope_sql}
             GROUP BY c.status"""
    )

    # Amount grouped by contract type (dictionary value, displayed via label).
    by_type = rows(
        f"""SELECT c.contract_type AS key, COUNT(*) AS count,
                   SUM(COALESCE(c.amount, 0)) AS amount
              FROM contract c WHERE {scope_sql}
             GROUP BY c.contract_type ORDER BY amount DESC"""
    )

    # Amount grouped by group, ungrouped folded into a single bucket.
    by_group = rows(
        f"""SELECT COALESCE(NULLIF(c.group_name, ''), '未分组') AS key,
                   COUNT(*) AS count, SUM(COALESCE(c.amount, 0)) AS amount
              FROM contract c WHERE {scope_sql}
             GROUP BY key ORDER BY amount DESC LIMIT 8"""
    )

    # Newly created contracts per month over the last 12 months.
    by_month = rows(
        f"""SELECT substr(c.created_at, 1, 7) AS key, COUNT(*) AS count,
                   SUM(COALESCE(c.amount, 0)) AS amount
              FROM contract c WHERE {scope_sql}
                AND c.created_at >= date('now', '-12 months')
             GROUP BY key ORDER BY key"""
    )

    # Expiry buckets for active contracts.
    today = date.today()
    today_iso = today.isoformat()
    d30_iso = (today + timedelta(days=30)).isoformat()
    d90_iso = (today + timedelta(days=90)).isoformat()
    # Buckets match the ledger's `expiry` filter exactly (no overlap on day 30/90).
    buckets = [
        ("已过期", "c.end_date IS NOT NULL AND c.end_date < ?", [today_iso]),
        ("30 天内", "c.end_date >= ? AND c.end_date <= ?", [today_iso, d30_iso]),
        ("31-90 天", "c.end_date > ? AND c.end_date <= ?", [d30_iso, d90_iso]),
        ("90 天以上", "c.end_date > ?", [d90_iso]),
    ]
    expiry = []
    for label, clause, params in buckets:
        row = db.execute(
            f"""SELECT COUNT(*) AS count FROM contract c
                 WHERE ({scope_sql}) AND {clause}
                   AND c.status NOT IN ('archived', 'terminated')""",
            list(scope_params) + params,
        ).fetchone()
        expiry.append({"key": label, "count": row["count"]})

    # Top counterparties by contract amount.
    top_counterparties = rows(
        f"""SELECT c.counterparty AS key, COUNT(*) AS count,
                   SUM(COALESCE(c.amount, 0)) AS amount
              FROM contract c WHERE {scope_sql}
             GROUP BY c.counterparty ORDER BY amount DESC LIMIT 6"""
    )

    total_amount = sum(r["amount"] for r in by_status)
    total_count = sum(r["count"] for r in by_status)

    # 计价方式分布（付款 / 按量计费 / 付款+按量）。
    # 金额只来自付款与付款+按量模式，按量模式的单价不进任何统计。
    by_pricing = rows(
        f"""SELECT COALESCE(NULLIF(c.pricing_type, ''), 'fixed_total') AS key,
                   COUNT(*) AS count,
                   SUM(COALESCE(c.amount, 0)) AS amount
              FROM contract c WHERE {scope_sql}
             GROUP BY key ORDER BY count DESC"""
    )
    for item in by_pricing:
        item["label"] = dict_label(db, "pricing_type", item["key"], item["key"])

    fee_stats_row = db.execute(
        f"""SELECT COUNT(*) AS item_count,
                   COUNT(DISTINCT f.contract_id) AS contract_count
              FROM contract_fee_item f
              JOIN contract c ON c.id = f.contract_id
             WHERE ({scope_sql})
               AND c.status NOT IN ('archived', 'terminated')""",
        scope_params,
    ).fetchone()
    fee_statistics = {
        "item_count": fee_stats_row["item_count"] or 0,
        "contract_count": fee_stats_row["contract_count"] or 0,
    }
    fee_projects = rows(
        f"""SELECT TRIM(f.item_name) AS item_name,
                   COALESCE(TRIM(f.price_unit), '') AS price_unit,
                   COUNT(DISTINCT f.contract_id) AS contract_count,
                   COUNT(*) AS item_count,
                   SUM(CASE WHEN COALESCE(f.pricing_basis, 'fixed') = 'fixed'
                            THEN 1 ELSE 0 END) AS fixed_count,
                   SUM(CASE WHEN COALESCE(f.pricing_basis, 'fixed') = 'market'
                            THEN 1 ELSE 0 END) AS market_count,
                   MIN(CASE WHEN COALESCE(f.pricing_basis, 'fixed') = 'fixed'
                            THEN f.unit_price END) AS min_price,
                   MAX(CASE WHEN COALESCE(f.pricing_basis, 'fixed') = 'fixed'
                            THEN f.unit_price END) AS max_price
              FROM contract_fee_item f
              JOIN contract c ON c.id = f.contract_id
             WHERE ({scope_sql})
               AND c.status NOT IN ('archived', 'terminated')
             GROUP BY TRIM(f.item_name), COALESCE(TRIM(f.price_unit), '')
             ORDER BY contract_count DESC, item_name
             LIMIT 6""",
        scope_params,
    )

    # Payment plans are aggregated in SQL so the workbench shows the same
    # scope-filtered money view as the contract list. The date placeholder sits
    # inside the SELECT clause, so today comes before the scope parameters.
    payment_rows = [
        dict(row)
        for row in db.execute(
            f"""SELECT p.direction AS key, COUNT(*) AS count,
                       SUM(COALESCE(p.amount, 0)) AS plan,
                       SUM(COALESCE(p.paid_amount, 0)) AS paid,
                       SUM(CASE WHEN p.paid_amount < p.amount - 0.005
                                 AND p.due_date IS NOT NULL AND p.due_date < ?
                                THEN p.amount - p.paid_amount ELSE 0 END) AS overdue,
                       SUM(CASE WHEN p.paid_amount >= p.amount - 0.005
                                THEN 1 ELSE 0 END) AS settled_count
                  FROM contract_payment p
                  JOIN contract c ON c.id = p.contract_id
                 WHERE ({scope_sql})
                   AND c.status NOT IN ('archived', 'terminated')
                 GROUP BY p.direction""",
            [today.isoformat()] + list(scope_params),
        ).fetchall()
    ]
    payments = []
    for row in payment_rows:
        plan = round(row["plan"] or 0, 2)
        paid = round(row["paid"] or 0, 2)
        payments.append({
            "key": row["key"],
            "label": "应收" if row["key"] == "receivable" else "应付",
            "count": row["count"],
            "settled_count": row["settled_count"] or 0,
            "plan": plan,
            "paid": paid,
            "outstanding": round(max(0.0, plan - paid), 2),
            "overdue": round(row["overdue"] or 0, 2),
        })

    return ok({
        "by_status": by_status,
        "by_type": by_type,
        "by_group": by_group,
        "by_month": by_month,
        "expiry": expiry,
        "top_counterparties": top_counterparties,
        "payments": payments,
        "by_pricing": by_pricing,
        "fee_stats": fee_statistics,
        "fee_projects": fee_projects,
        "total_amount": total_amount,
        "total_count": total_count,
    })
