"""Workbench aggregates for the home screen."""
from datetime import date, timedelta

from ..contracts import STATUS_LABELS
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
        "due_soon": as_list(due_soon),
        "todos": as_list(my_todos),
        "pending_sealed": as_list(pending_sealed),
        "today": today.isoformat(),
        "soon": soon.isoformat(),
        "scope_label": "全部合同" if user["role"] in ("admin", "legal")
        else "本人 / 本部门 / 待我审批 / 授权管理",
    })
