"""E2E: 工作台按当前功能汇总（计价模式 / 处理费 / 标签续签 / 最近更新）。"""
import json
import os
import tempfile
from datetime import date, timedelta

TMP = tempfile.mkdtemp(prefix="cm-e2e-dashboard-")
os.environ["DATABASE_PATH"] = os.path.join(TMP, "test.db")
os.environ["UPLOAD_FOLDER"] = os.path.join(TMP, "uploads")
os.environ["SCHEDULER_ENABLED"] = "0"
os.environ["SEED_AUTO"] = "1"
os.environ["ADMIN_PASSWORD"] = "Admin@123"
os.environ["PDF_CONVERTER"] = "builtin"

import sys  # noqa: E402
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))  # noqa: E402

from app import create_app  # noqa: E402
from app.db import get_db  # noqa: E402

app = create_app()
app.config["TESTING"] = True
client = app.test_client()
PASS, FAIL = [], []


def check(name, cond, detail=""):
    if cond:
        PASS.append(name)
        print(f"  [PASS] {name}")
    else:
        FAIL.append((name, detail))
        print(f"  [FAIL] {name} :: {detail}")


def jr(resp):
    try:
        return json.loads(resp.data)
    except Exception:
        return {}


r = client.post("/api/auth/login", json={"username": "admin", "password": "Admin@123"})
H = {"Authorization": "Bearer " + (jr(r).get("data") or {}).get("token", "")}
check("admin login", "Authorization" in H and len(H["Authorization"]) > 20)

today = date.today()


def iso(days):
    return (today + timedelta(days=days)).isoformat()


def ensure_tag(name, renewal_enabled=None):
    r = client.post("/api/tags", headers=H, json={"name": name})
    tid = (jr(r).get("data") or {}).get("id")
    if not tid:
        items = (jr(client.get("/api/tags", headers=H)).get("data") or {}).get("items", [])
        tid = next(i["id"] for i in items if i["name"] == name)
    if renewal_enabled is not None:
        client.post(f"/api/tags/{tid}/renewal", headers=H,
                    json={"renewal_enabled": renewal_enabled})
    return tid


def make_contract(title, tag, pricing_type, amount, fee_items=None,
                  start_days=-30, end_days=200, counterparty="测试相对方"):
    payload = {
        "title": title,
        "contract_type": "服务协议",
        "counterparty": counterparty,
        "pricing_type": pricing_type,
        "amount": amount,
        "currency": "CNY",
        "start_date": iso(start_days),
        "end_date": iso(end_days),
        "tags": [tag] if tag else [],
    }
    if fee_items is not None:
        payload["fee_items"] = fee_items
    r = client.post("/api/contracts", headers=H, json=payload)
    assert r.status_code == 200, jr(r)
    return (jr(r).get("data") or {}).get("id")


def set_status(cid, status):
    with app.app_context():
        db = get_db()
        db.execute("UPDATE contract SET status = ? WHERE id = ?", (status, cid))
        db.commit()


ensure_tag("续签到期")
ensure_tag("续签将到期")
ensure_tag("续签办理中")
one_off = ensure_tag("一次性维修", renewal_enabled=False)

# 1) 已到期需续签（付款模式）
c_expired = make_contract("到期服务合同", "续签到期", "fixed_total", 1200,
                          start_days=-400, end_days=-5)
set_status(c_expired, "signed")

# 2) 即将到期（按量计费，金额留空 + 两项处理费）
c_expiring = make_contract(
    "污泥处置合同", "续签将到期", "unit_price", "",
    fee_items=[
        {"item_name": "污泥", "unit_price": "800", "price_unit": "吨"},
        {"item_name": "废渣", "unit_price": "500", "price_unit": "吨"},
    ],
    start_days=-300, end_days=10, counterparty="环保处置公司",
)
set_status(c_expiring, "signed")

# 3) 续签办理中（旧合同到期 + 新合同审批中）
c_old = make_contract("旧运维合同", "续签办理中", "fixed_total", 700,
                      start_days=-400, end_days=-25)
set_status(c_old, "signed")
c_new = make_contract("续签办理中合同", "续签办理中", "fixed_total", 800,
                      start_days=-5, end_days=300, counterparty="运维公司")
set_status(c_new, "approving")

# 4) 一次性标签（关闭续签提醒）：到期也不提醒
c_oneoff = make_contract("单次维修合同", "一次性维修", "fixed_total", 300,
                         start_days=-20, end_days=-3)
set_status(c_oneoff, "signed")

# 5) 付款+按量（金额 2000 + 一项处理费 900/吨）
c_mixed = make_contract(
    "混合计费合同", None, "mixed", 2000,
    fee_items=[{"item_name": "污泥", "unit_price": "900", "price_unit": "吨"}],
    start_days=-10, end_days=150,
)
set_status(c_mixed, "signed")

# 6) 未打标签的普通付款合同
c_plain = make_contract("年度服务合同", None, "fixed_total", 3000,
                        start_days=-30, end_days=200, counterparty="年度服务商")
set_status(c_plain, "signed")

# ---- /api/dashboard ----
dash = jr(client.get("/api/dashboard", headers=H)).get("data") or {}
for key in ("counts", "due_soon", "tag_expiring", "tag_renewals",
            "renewal_counts", "recent", "todos", "pending_sealed"):
    check(f"dashboard payload has {key}", key in dash, str(list(dash.keys())))

renewals = {item["value"]: item for item in dash.get("tag_renewals", [])}
check("renewal alert: expired tag present with status",
      renewals.get("续签到期", {}).get("renewal_status") == "expired"
      and renewals.get("续签到期", {}).get("latest_contract_id") == c_expired
      and "已到期" in renewals.get("续签到期", {}).get("renewal_label", ""),
      str(renewals.get("续签到期")))
check("renewal alert: expiring tag present with status",
      renewals.get("续签将到期", {}).get("renewal_status") == "expiring"
      and renewals.get("续签将到期", {}).get("days_left") == 10,
      str(renewals.get("续签将到期")))
check("renewal alert: pending tag present with status",
      renewals.get("续签办理中", {}).get("renewal_status") == "pending"
      and renewals.get("续签办理中", {}).get("latest_contract_id") == c_new,
      str(renewals.get("续签办理中")))
check("renewal alert: disabled one-off tag excluded",
      "一次性维修" not in renewals, str(list(renewals.keys())))
counts = dash.get("renewal_counts") or {}
check("renewal_counts aggregate",
      counts.get("expired") == 1 and counts.get("expiring") == 1
      and counts.get("pending") == 1 and counts.get("total") == 3,
      str(counts))

recent = dash.get("recent") or []
recent_by_id = {item["id"]: item for item in recent}
check("recent includes created contracts",
      c_expired in recent_by_id and c_mixed in recent_by_id and len(recent) >= 6,
      str(list(recent_by_id.keys())))
check("recent carries pricing label",
      recent_by_id.get(c_mixed, {}).get("pricing_label") == "付款+付款按量"
      and recent_by_id.get(c_expiring, {}).get("pricing_label") == "付款按量",
      str(recent_by_id.get(c_mixed)))
check("recent carries tag labels",
      recent_by_id.get(c_expired, {}).get("tag_labels") == ["续签到期"],
      str(recent_by_id.get(c_expired)))

# ---- /api/dashboard/stats ----
stats = jr(client.get("/api/dashboard/stats", headers=H)).get("data") or {}
for key in ("by_pricing", "fee_stats", "fee_projects", "by_status",
            "by_month", "expiry", "top_counterparties", "payments"):
    check(f"stats payload has {key}", key in stats, str(list(stats.keys())))

check("total_amount counts only payment amounts (8000)",
      round(stats.get("total_amount", 0), 2) == 8000,
      str(stats.get("total_amount")))

pricing = {item["key"]: item for item in stats.get("by_pricing", [])}
check("by_pricing counts three modes",
      pricing.get("fixed_total", {}).get("count") == 5
      and pricing.get("unit_price", {}).get("count") == 1
      and pricing.get("mixed", {}).get("count") == 1,
      str(pricing))
check("by_pricing resolved dictionary labels",
      pricing.get("fixed_total", {}).get("label") == "付款"
      and pricing.get("unit_price", {}).get("label") == "付款按量"
      and pricing.get("mixed", {}).get("label") == "付款+付款按量",
      str([(k, v.get("label")) for k, v in pricing.items()]))
check("unit_price mode contributes no amount",
      round(pricing.get("unit_price", {}).get("amount", 0), 2) == 0
      and round(pricing.get("mixed", {}).get("amount", 0), 2) == 2000,
      str(pricing))

fee_stats = stats.get("fee_stats") or {}
check("fee_stats totals",
      fee_stats.get("item_count") == 3 and fee_stats.get("contract_count") == 2,
      str(fee_stats))

fee_projects = {(p["item_name"], p["price_unit"]): p for p in stats.get("fee_projects", [])}
sludge = fee_projects.get(("污泥", "吨"), {})
check("fee_projects aggregates by item + unit",
      sludge.get("contract_count") == 2 and sludge.get("item_count") == 2
      and round(sludge.get("min_price", 0), 2) == 800
      and round(sludge.get("max_price", 0), 2) == 900,
      str(sludge))
slag = fee_projects.get(("废渣", "吨"), {})
check("fee_projects includes single-price item",
      slag.get("contract_count") == 1 and round(slag.get("min_price", 0), 2) == 500,
      str(slag))

# ---- 台账筛选：工作台携带的查询条件 ----
def list_ids(**params):
    r = client.get("/api/contracts", headers=H, query_string={**params, "page_size": 200})
    data = jr(r).get("data") or {}
    return {item["id"] for item in data.get("items", [])}


check("filter pricing_type=unit_price",
      list_ids(pricing_type="unit_price") == {c_expiring},
      str(list_ids(pricing_type="unit_price")))
check("filter pricing_type=fixed_total",
      list_ids(pricing_type="fixed_total") == {c_expired, c_old, c_new, c_oneoff, c_plain},
      str(list_ids(pricing_type="fixed_total")))
check("multi-select pricing_type=unit_price,mixed",
      list_ids(pricing_type="unit_price,mixed") == {c_expiring, c_mixed},
      str(list_ids(pricing_type="unit_price,mixed")))
check("multi-select pricing_type=fixed_total,mixed",
      list_ids(pricing_type="fixed_total,mixed") == {
          c_expired, c_old, c_new, c_oneoff, c_mixed, c_plain},
      str(list_ids(pricing_type="fixed_total,mixed")))
check("multi-select all three modes",
      list_ids(pricing_type="fixed_total,unit_price,mixed") == {
          c_expired, c_old, c_new, c_oneoff, c_mixed, c_plain, c_expiring},
      str(list_ids(pricing_type="fixed_total,unit_price,mixed")))
check("legacy composite tokens still expand (payment/variable)",
      list_ids(pricing_type="payment") == {
          c_expired, c_old, c_new, c_oneoff, c_mixed, c_plain}
      and list_ids(pricing_type="variable") == {c_expiring, c_mixed},
      str(list_ids(pricing_type="payment")))
check("filter counterparty exact",
      list_ids(counterparty="环保处置公司") == {c_expiring}
      and list_ids(counterparty="运维公司") == {c_new},
      str(list_ids(counterparty="环保处置公司")))
check("filter fee_item without unit",
      list_ids(fee_item="污泥") == {c_expiring, c_mixed},
      str(list_ids(fee_item="污泥")))
check("filter fee_item + fee_unit",
      list_ids(fee_item="污泥", fee_unit="吨") == {c_expiring, c_mixed}
      and list_ids(fee_item="废渣", fee_unit="吨") == {c_expiring}
      and not list_ids(fee_item="污泥", fee_unit="千克"),
      str(list_ids(fee_item="废渣", fee_unit="吨")))
check("filter expiry=overdue",
      list_ids(expiry="overdue") == {c_expired, c_old, c_oneoff},
      str(list_ids(expiry="overdue")))
check("filter expiry=within30",
      list_ids(expiry="within30") == {c_expiring},
      str(list_ids(expiry="within30")))
check("filter expiry=31_90 empty",
      not list_ids(expiry="31_90"), str(list_ids(expiry="31_90")))
check("filter expiry=90plus",
      list_ids(expiry="90plus") == {c_new, c_mixed, c_plain},
      str(list_ids(expiry="90plus")))
check("filter combinations compose",
      list_ids(status="signed", pricing_type="unit_price") == {c_expiring}
      and not list_ids(status="approving", pricing_type="variable"),
      str(list_ids(status="signed", pricing_type="unit_price")))
# Expiry buckets in stats match the ledger filter counts.
expiry_counts = {row["key"]: row["count"] for row in stats.get("expiry", [])}
check("stats expiry buckets match ledger filter",
      expiry_counts.get("已过期") == len(list_ids(expiry="overdue"))
      and expiry_counts.get("30 天内") == len(list_ids(expiry="within30"))
      and expiry_counts.get("31-90 天") == len(list_ids(expiry="31_90"))
      and expiry_counts.get("90 天以上") == len(list_ids(expiry="90plus")),
      f"{expiry_counts}")

print("=" * 70)
print(f"RESULT: {len(PASS)} passed, {len(FAIL)} failed")
if FAIL:
    for name, detail in FAIL:
        print(f"  FAILED: {name} :: {detail}")
    sys.exit(1)
