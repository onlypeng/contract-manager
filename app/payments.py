"""合同收付款计划的共用逻辑。

状态不落库：金额、已收付和计划日期随时变化，实时推导比维护一列更可靠，
也避免定时任务忘了刷新导致展示不一致。
"""
from datetime import date

from .authz import is_privileged
from .permissions import can_operate_contract
from .permission_catalog import has_permission
from .db import get_db

DIRECTIONS = ("receivable", "payable")

DIRECTION_LABELS = {
    "receivable": "应收",
    "payable": "应付",
}

STATUS_LABELS = {
    "planned": "待收付",
    "partial": "部分收付",
    "overdue": "逾期",
    "paid": "已结清",
}

# 金额按两位小数存储，比较时留一点浮点容差。
EPSILON = 0.005


def _num(value):
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def can_manage_payments(user, contract):
    """Who may add or settle payment plans.

    ``can_edit_contract`` only opens draft (plus external signed) contracts,
    but payments are recorded *after* signing — so the rule here is: the
    contract is not archived/terminated and the caller owns or manages it
    (admins/legal always pass).
    """
    if user is None or contract is None:
        return False
    if contract["status"] in ("archived", "terminated"):
        return False
    if not has_permission(get_db(), user, "payment_manage"):
        return False
    return is_privileged(user) or can_operate_contract(user, contract)


def payment_status(row, today=None):
    """Derive one of planned / partial / overdue / paid for a payment row."""
    today = today or date.today().isoformat()
    amount = _num(row["amount"])
    paid = _num(row["paid_amount"])
    outstanding = amount - paid

    if amount > 0 and outstanding <= EPSILON:
        return "paid"
    due_date = (row["due_date"] or "").strip()
    if due_date and due_date < today:
        return "overdue"
    if paid > EPSILON:
        return "partial"
    return "planned"


def payment_outstanding(row):
    return round(max(0.0, _num(row["amount"]) - _num(row["paid_amount"])), 2)


def payment_days_left(row, today=None):
    """Days until the planned date (negative when overdue), or ``None``."""
    due_date = (row["due_date"] or "").strip()
    if not due_date:
        return None
    today = today or date.today().isoformat()
    try:
        return (date.fromisoformat(due_date) - date.fromisoformat(today)).days
    except (ValueError, TypeError):
        return None


def decorate_payment(row, today=None):
    """Add the derived fields the UI needs to a raw payment row."""
    item = dict(row)
    item["amount"] = round(_num(item.get("amount")), 2)
    item["paid_amount"] = round(_num(item.get("paid_amount")), 2)
    item["outstanding"] = payment_outstanding(item)
    item["status"] = payment_status(item, today)
    item["status_label"] = STATUS_LABELS[item["status"]]
    item["days_left"] = payment_days_left(item, today)
    return item


def summarize(items, today=None):
    """Aggregate plan / paid / outstanding / overdue per direction."""
    today = today or date.today().isoformat()
    buckets = {
        direction: {
            "direction": direction,
            "label": DIRECTION_LABELS[direction],
            "plan": 0.0,
            "paid": 0.0,
            "outstanding": 0.0,
            "overdue": 0.0,
            "count": 0,
            "settled_count": 0,
            "overdue_count": 0,
        }
        for direction in DIRECTIONS
    }

    for item in items:
        bucket = buckets.get(item.get("direction"))
        if bucket is None:
            continue
        status = item.get("status") or payment_status(item, today)
        bucket["count"] += 1
        bucket["plan"] += _num(item.get("amount"))
        bucket["paid"] += _num(item.get("paid_amount"))
        bucket["outstanding"] += _num(item.get("outstanding"))
        if status == "paid":
            bucket["settled_count"] += 1
        if status == "overdue":
            bucket["overdue"] += _num(item.get("outstanding"))
            bucket["overdue_count"] += 1

    for bucket in buckets.values():
        for key in ("plan", "paid", "outstanding", "overdue"):
            bucket[key] = round(bucket[key], 2)

    return {
        "receivable": buckets["receivable"],
        "payable": buckets["payable"],
        "overdue_total": round(
            buckets["receivable"]["overdue"] + buckets["payable"]["overdue"], 2
        ),
    }
