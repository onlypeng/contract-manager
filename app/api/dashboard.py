"""Workbench aggregates for the home screen."""
from datetime import date, timedelta

from ..contracts import STATUS_LABELS, contract_waste_map
from ..db import get_db
from ..permissions import visible_contract_where
from ._helpers import api_bp, api_login_required, as_list, ok, resolve_user


@api_bp.get("/dashboard")
@api_login_required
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

    waste_map = contract_waste_map(db, [row["id"] for row in due_soon])
    due_items = []
    for row in due_soon:
        item = dict(row)
        entries = waste_map.get(row["id"], [])
        item["waste_types"] = [entry["value"] for entry in entries]
        item["waste_labels"] = [entry["label"] for entry in entries]
        due_items.append(item)

    waste_expiring = [
        dict(row) for row in db.execute(
            f"""SELECT cw.waste_type AS value,
                      COALESCE(e.label, cw.waste_type) AS label,
                      COUNT(DISTINCT c.id) AS count,
                      MIN(c.end_date) AS nearest_end_date
                 FROM contract c
                 JOIN contract_waste cw ON cw.contract_id = c.id
                 LEFT JOIN dict_entry e
                   ON e.type_code = 'waste_type' AND e.value = cw.waste_type
                WHERE ({scope_sql})
                  AND c.end_date IS NOT NULL
                  AND c.end_date >= ? AND c.end_date <= ?
                  AND c.status NOT IN ('archived', 'terminated')
                GROUP BY cw.waste_type
                ORDER BY nearest_end_date ASC""",
            scope_params + [today.isoformat(), soon.isoformat()],
        ).fetchall()
    ]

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
        "waste_expiring": waste_expiring,
        "todos": as_list(my_todos),
        "pending_sealed": as_list(pending_sealed),
        "today": today.isoformat(),
        "soon": soon.isoformat(),
        "scope_label": "全部合同" if user["role"] in ("admin", "legal")
        else "本人 / 本部门 / 待我审批 / 授权管理",
    })


@api_bp.get("/dashboard/stats")
@api_login_required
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
    buckets = [
        ("已过期", None, today.isoformat()),
        ("30 天内", today.isoformat(), (today + timedelta(days=30)).isoformat()),
        ("31-90 天", (today + timedelta(days=30)).isoformat(),
         (today + timedelta(days=90)).isoformat()),
        ("90 天以上", (today + timedelta(days=90)).isoformat(), "9999-12-31"),
    ]
    expiry = []
    for label, start, end in buckets:
        if label == "已过期":
            clause = "c.end_date < ? AND c.end_date IS NOT NULL"
            params = [end]
        else:
            clause = "c.end_date >= ? AND c.end_date <= ?"
            params = [start, end]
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
        "total_amount": total_amount,
        "total_count": total_count,
    })
