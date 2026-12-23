"""合同补充协议的共用规则与汇总逻辑。

补充协议记录对已签合同的变更：金额增减（amount_delta）与到期日调整
（new_end_date）可"应用"回主合同，applied_at 作为幂等标记，避免重复累加。
盖章扫描件复用 contract_file 表（file_category='supplement'）。
"""
from .authz import is_privileged
from .permissions import can_operate_contract
from .permission_catalog import has_permission
from .db import get_db

SUPP_TYPES = ("amount", "term", "scope", "other")
TYPE_LABELS = {
    "amount": "金额变更",
    "term": "期限变更",
    "scope": "内容变更",
    "other": "其他约定",
}
STATUSES = ("effective", "draft")
STATUS_LABELS = {
    "effective": "已生效",
    "draft": "草拟中",
}


def can_manage_supplements(user, contract):
    """签后维护权限，与收付款一致：未归档/终止 + 负责人或管理员。"""
    if user is None or contract is None:
        return False
    if contract["status"] in ("archived", "terminated"):
        return False
    if not has_permission(get_db(), user, "supplement_manage"):
        return False
    return is_privileged(user) or can_operate_contract(user, contract)


def _num(value):
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def decorate_supplement(row, attachment=None):
    """给原始行附加展示字段。"""
    item = dict(row)
    delta = round(_num(item.get("amount_delta")), 2)
    item["amount_delta"] = delta
    item["type_label"] = TYPE_LABELS.get(item.get("supp_type"), item.get("supp_type"))
    item["status_label"] = STATUS_LABELS.get(item.get("status"), item.get("status"))
    item["is_applied"] = bool(item.get("applied_at"))
    item["delta_text"] = (
        f"{'+' if delta > 0 else ''}{delta:,.2f}" if delta else "—"
    )
    item["attachment"] = attachment or None
    return item


def summarize(supplements, contract):
    """汇总金额变动/到期日与计数，供详情页顶部展示。

    应用补充协议会把金额/到期日写回主合同，所以 contract.amount 已经包含
    已应用的变更。这里只把"未应用的已生效变更"叠加到当前合同金额上得到
    预计调整后金额，避免把已应用的部分重复计算。
    """
    current_amount = round(_num(contract["amount"]), 2)
    effective = [s for s in supplements if s.get("status") == "effective"]
    pending = [s for s in effective if not s.get("is_applied")]
    pending_delta = round(sum(_num(s.get("amount_delta")) for s in pending), 2)
    applied_delta = round(
        sum(_num(s.get("amount_delta")) for s in effective if s.get("is_applied")), 2
    )

    # 最新变更后的到期日（已生效且填写了新日期）。
    dated = [s for s in effective if (s.get("new_end_date") or "").strip()]
    latest_end = max((s["new_end_date"] for s in dated), default=None)

    return {
        "current_amount": current_amount,
        "pending_delta": pending_delta,
        "adjusted_amount": round(current_amount + pending_delta, 2),
        "applied_delta": applied_delta,
        "latest_end_date": latest_end,
        "current_end_date": contract["end_date"],
        "count": len(supplements),
        "effective_count": len(effective),
        "applied_count": sum(1 for s in supplements if s.get("is_applied")),
    }
