"""E2E regression for tag renewal status in the tag summary view."""
import json
import os
import tempfile
from datetime import date, timedelta

TMP = tempfile.mkdtemp(prefix="cm-tag-renew-")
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
token = (jr(r).get("data") or {}).get("token")
H = {"Authorization": "Bearer " + token}
check("admin login", bool(token))

today = date.today()


def iso(days):
    return (today + timedelta(days=days)).isoformat()


def ensure_tag(name):
    r = client.post("/api/tags", headers=H, json={"name": name})
    if r.status_code not in (200, 422):
        raise AssertionError(f"cannot create tag {name}: {r.status_code} {jr(r)}")
    if r.status_code == 200:
        return (jr(r).get("data") or {}).get("id")
    listed = jr(client.get("/api/tags", headers=H)).get("data") or {}
    return next(item["id"] for item in listed.get("items", []) if item["name"] == name)


def make_contract(title, counterparty, tag, start_days, end_days, **extra):
    payload = {
        "title": title,
        "contract_type": "服务协议",
        "counterparty": counterparty,
        "amount": 1000,
        "currency": "CNY",
        "start_date": iso(start_days),
        "end_date": iso(end_days),
        "tags": [tag] if tag else [],
    }
    payload.update(extra)
    r = client.post("/api/contracts", headers=H, json=payload)
    assert r.status_code == 200, jr(r)
    return (jr(r).get("data") or {}).get("id")


def set_status(cid, status):
    with app.app_context():
        db = get_db()
        db.execute("UPDATE contract SET status = ? WHERE id = ?", (status, cid))
        db.commit()


def summary():
    data = jr(client.get("/api/contracts/tag-summary", headers=H)).get("data") or {}
    return {item["tag"]: item for item in data.get("items", [])}, data.get("totals") or {}


for name in ("到期测试", "即将到期测试", "有效测试", "已续签测试", "换公司测试", "办理中测试", "单次维修测试"):
    if name == "单次维修测试":
        one_off_tag_id = ensure_tag(name)
    else:
        ensure_tag(name)

# 1) expired -> needs renewal / switch company
c1 = make_contract("到期合同", "旧运维公司", "到期测试", -400, -30)
set_status(c1, "signed")

# 2) expiring within 30 days
c2 = make_contract("即将到期合同", "监测公司", "即将到期测试", -300, 10)
set_status(c2, "signed")

# 3) active in long term
c3 = make_contract("有效合同", "环保公司", "有效测试", -30, 200)
set_status(c3, "signed")

# 4) renewed: old expired + linked new contract
c4_old = make_contract("去年运维合同", "运维公司", "已续签测试", -400, -35)
set_status(c4_old, "signed")
c4_new = make_contract("今年续签合同", "运维公司", "已续签测试", -10, 330, renewed_from_id=c4_old)
set_status(c4_new, "signed")

# 5) switched company without renewal link: old expired + newer contract by another company
c5_old = make_contract("旧公司固废合同", "旧固废公司", "换公司测试", -400, -40)
c5_new = make_contract("新公司固废合同", "新固废公司", "换公司测试", -10, 340)
set_status(c5_old, "signed")
set_status(c5_new, "signed")

# 6) renewal draft in progress
c6_old = make_contract("待续签合同", "运维公司", "办理中测试", -400, -25)
set_status(c6_old, "signed")
c6_new = make_contract("续签办理中合同", "运维公司", "办理中测试", -5, 360, renewed_from_id=c6_old)
set_status(c6_new, "approving")

# 7) one-off tag: disabled renewal reminder -> expired contract must not alert
c7 = make_contract("单次设备维修合同", "维修公司", "单次维修测试", -10, -2)
set_status(c7, "signed")
r = client.post(f"/api/tags/{one_off_tag_id}/renewal", headers=H, json={"renewal_enabled": False})
check("disable renewal reminder for one-off tag",
      r.status_code == 200 and (jr(r).get("data") or {}).get("renewal_enabled") is False,
      str(jr(r)))
tag_detail = jr(client.get(f"/api/tags/{one_off_tag_id}", headers=H)).get("data", {}).get("tag", {})
check("tag detail stores renewal_enabled = 0", int(tag_detail.get("renewal_enabled", 1)) == 0,
      str(tag_detail))

# untagged already exists from seed? add one untagged contract
make_contract("未打标签合同", "散客", "", -30, 100)

items, totals = summary()
item = items.get("到期测试", {})
check("expired tag flagged as expired",
      item.get("renewal_status") == "expired"
      and item.get("renewal_label") == "已到期需续签"
      and "需续签或更换公司签订" in (item.get("renewal_hint") or "")
      and item.get("latest_contract_id") == c1
      and item.get("latest_end_date") == iso(-30)
      and item.get("days_left") == -30,
      str(item))

item = items.get("即将到期测试", {})
check("expiring tag flagged as expiring",
      item.get("renewal_status") == "expiring"
      and item.get("renewal_label") == "即将到期"
      and "需续签或更换公司签订" in (item.get("renewal_hint") or "")
      and item.get("days_left") == 10,
      str(item))

item = items.get("有效测试", {})
check("active tag is valid",
      item.get("renewal_status") == "active"
      and item.get("renewal_label") == "有效"
      and item.get("latest_renewed") is False
      and item.get("latest_switched") is False
      and item.get("days_left") == 200,
      str(item))

item = items.get("已续签测试", {})
check("renewed tag picks newest contract and shows renewed",
      item.get("renewal_status") == "active"
      and item.get("renewal_label") == "已续签"
      and item.get("latest_contract_id") == c4_new
      and item.get("latest_renewed") is True
      and item.get("latest_end_date") == iso(330),
      str(item))

item = items.get("换公司测试", {})
check("switched-company tag detected from newer contract",
      item.get("renewal_status") == "active"
      and item.get("renewal_label") == "已换公司签订"
      and item.get("latest_contract_id") == c5_new
      and item.get("latest_counterparty") == "新固废公司"
      and item.get("latest_switched") is True
      and item.get("latest_renewed") is False,
      str(item))

item = items.get("办理中测试", {})
check("draft/approving renewal shows pending",
      item.get("renewal_status") == "pending"
      and item.get("renewal_label") == "续签办理中"
      and item.get("latest_contract_id") == c6_new
      and item.get("latest_status") == "approving",
      str(item))

item = items.get("单次维修测试", {})
check("one-off tag is marked no renewal required",
      item.get("renewal_status") == "not_required"
      and item.get("renewal_label") == "无需续签"
      and item.get("renewal_enabled") is False
      and "不参与续签提醒" in (item.get("renewal_hint") or ""),
      str(item))

dash = jr(client.get("/api/dashboard", headers=H)).get("data") or {}
check("dashboard tag expiry ignores disabled one-off tag",
      "单次维修测试" not in {w["label"] for w in dash.get("tag_expiring", [])},
      str(dash.get("tag_expiring")))

# re-enable via general tag update + quick toggle endpoint
r = client.put(f"/api/tags/{one_off_tag_id}", headers=H, json={
    "name": "单次维修测试", "renewal_enabled": True, "is_active": True,
})
check("update tag accepts renewal_enabled", r.status_code == 200, str(jr(r)))
item = summary()[0].get("单次维修测试", {})
check("re-enabled one-off tag alerts again",
      item.get("renewal_status") == "expired" and item.get("renewal_enabled") is True,
      str(item))
r = client.post(f"/api/tags/{one_off_tag_id}/renewal", headers=H, json={"renewal_enabled": False})
check("quick toggle endpoint disables renewal again",
      r.status_code == 200 and (jr(r).get("data") or {}).get("renewal_enabled") is False)

untagged = next((row for row in items.values() if row.get("untagged")), {})
check("untagged row does not participate in renewal alerts",
      untagged.get("renewal_status") == "none" and untagged.get("latest_contract_id") is None,
      str(untagged))

check("totals expose renewal alert counts",
      totals.get("renewal_expired_count", 0) >= 1
      and totals.get("renewal_expiring_count", 0) >= 1
      and totals.get("renewal_alert_count", 0) == (totals.get("renewal_expired_count", 0) + totals.get("renewal_expiring_count", 0)),
      str(totals))

print("=" * 72)
print(f"RESULT: {len(PASS)} passed, {len(FAIL)} failed")
print("=" * 72)
if FAIL:
    for name, detail in FAIL:
        print("FAIL:", name, detail)
    raise SystemExit(1)
