"""E2E regression for the shared input-validation rules (server side).

Uses an isolated temporary database, so it never touches data/app.db. Mirrors
the browser-side rules in web/src/validators.js; test_validator_parity.py
checks that both implementations agree on the same sample payloads.
"""
import json
import os
import tempfile

TMP = tempfile.mkdtemp(prefix="cm-input-")
os.environ["DATABASE_PATH"] = os.path.join(TMP, "test.db")
os.environ["UPLOAD_FOLDER"] = os.path.join(TMP, "uploads")
os.environ["SCHEDULER_ENABLED"] = "0"
os.environ["SEED_AUTO"] = "1"
os.environ["ADMIN_PASSWORD"] = "Admin@123"
os.environ["PDF_CONVERTER"] = "builtin"

import sys  # noqa: E402
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))  # noqa: E402

from app import create_app  # noqa: E402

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


def rejected(response, name, hint=""):
    body = jr(response)
    check(name, response.status_code == 422 and bool(body.get("errors")),
          f"status={response.status_code} body={str(body)[:200]} hint={hint}")


login = client.post("/api/auth/login", json={"username": "admin", "password": "Admin@123"})
token = (jr(login).get("data") or {}).get("token")
H = {"Authorization": "Bearer " + token}
check("admin login", bool(token))

# --- counterparty: phone / email / credit code / bank account / name length ---
bad_counterparty_cases = [
    ("counterparty bad phone rejected", {"contact_phone": "12345"}),
    ("counterparty bad email rejected", {"email": "bad@@x.com"}),
    ("counterparty bad tax no rejected", {"tax_no": "12345"}),
    ("counterparty bad bank account rejected", {"bank_account": "abc123"}),
    ("counterparty overlong name rejected", {"name": "x" * 101}),
]
for label, extra in bad_counterparty_cases:
    payload = {"name": "校验相对方"}
    payload.update(extra)
    rejected(client.post("/api/counterparties", headers=H, json=payload), label)

good = client.post("/api/counterparties", headers=H, json={
    "name": "合规相对方", "contact_phone": "13800138000", "email": "a@b.com",
    "tax_no": "123456789012345678", "bank_account": "6222 0212 3456 7890 123",
    "address": "上海市某路 1 号",
})
check("valid counterparty accepted", good.status_code == 200, str(jr(good)))
# Exactly one message per bad format field (no duplicated regex checks).
dup = client.post("/api/counterparties", headers=H,
                  json={"name": "重复校验", "email": "bad@@x.com"})
errs = jr(dup).get("errors") or []
check("single email error (no duplicate)", len(errs) == 1, str(errs))

# --- company profile ---
rejected(client.put("/api/settings/company", headers=H,
                    json={"company_name": "某公司", "company_phone": "abc"}),
         "company bad phone rejected")
rejected(client.put("/api/settings/company", headers=H,
                    json={"company_name": "某公司", "company_email": "nope"}),
         "company bad email rejected")

# --- email settings: host / port / from / recipient list ---
email_base = {"smtp_enabled": False, "smtp_host": "smtp.example.com",
              "smtp_port": 25, "smtp_from": "no-reply@example.com",
              "reminder_recipients": "a@b.com;c@d.com", "use_tls": False}
check("valid email settings accepted",
      client.put("/api/admin/email-settings", headers=H, json=email_base).status_code == 200)
for label, extra in [
    ("bad smtp port rejected", {"smtp_port": 99999}),
    ("bad smtp host rejected", {"smtp_host": "bad host!"}),
    ("bad sender rejected", {"smtp_from": "not-an-email"}),
    ("bad recipient list rejected", {"reminder_recipients": "a@b.com;oops"}),
]:
    payload = dict(email_base)
    payload.update(extra)
    rejected(client.put("/api/admin/email-settings", headers=H, json=payload), label)
rejected(client.post("/api/admin/email-settings/test", headers=H,
                     json={**email_base, "test_recipient": "oops"}),
         "bad test recipient rejected")

# --- master data: code / name length / sort order ---
for label, path, payload in [
    ("bad department code rejected", "/api/departments", {"name": "校验部", "code": "bad code!"}),
    ("overlong department name rejected", "/api/departments", {"name": "x" * 51}),
    ("bad position code rejected", "/api/positions", {"name": "校验岗", "code": "bad code!"}),
    ("bad group sort order rejected", "/api/groups", {"name": "校验分组", "sort_order": "abc"}),
    ("bad tag sort order rejected", "/api/tags", {"name": "校验标签", "sort_order": -1}),
    ("bad dict type code rejected", "/api/dictionaries/types",
     {"code": "bad code!", "name": "类型"}),
    ("overlong flow name rejected", "/api/flows",
     {"name": "x" * 101, "contract_type": "default"}),
]:
    rejected(client.post(path, headers=H, json=payload), label)

# --- contracts: strict amount + text length + date range filters ---
contract_base = {
    "title": "校验合同", "contract_type": "服务协议", "counterparty": "合规相对方",
    "amount": 1000, "currency": "CNY", "start_date": "2026-01-01",
    "end_date": "2026-12-31",
}
for label, value in [
    ("scientific amount rejected", "1e3"),
    ("nan amount rejected", "nan"),
    ("three decimals rejected", "0.001"),
    ("negative amount rejected", "-1"),
]:
    rejected(client.post("/api/contracts", headers=H,
                         json={**contract_base, "amount": value}), label)
check("plain decimal amount accepted",
      client.post("/api/contracts", headers=H,
                  json={**contract_base, "title": "金额合同", "amount": "1234.50"}).status_code == 200)
rejected(client.post("/api/contracts", headers=H,
                     json={**contract_base, "title": "x" * 201}),
         "overlong contract title rejected")
rejected(client.get("/api/contracts?date_from=2026-13-99", headers=H),
         "invalid filter date rejected")
rejected(client.get("/api/contracts?date_from=2026-12-01&date_to=2026-01-01", headers=H),
         "reversed filter range rejected")

cid = (jr(client.post("/api/contracts", headers=H,
                      json={**contract_base, "title": "明细合同"})).get("data") or {}).get("id")
check("contract for detail checks", bool(cid))

# --- payments / supplements use the same strict money rules ---
for label, amount in [("bad payment amount rejected", "1e3"),
                      ("three-decimal payment rejected", "10.123")]:
    rejected(client.post(f"/api/contracts/{cid}/payments", headers=H,
                         json={"direction": "receivable", "amount": amount,
                               "due_date": "2026-06-01"}), label)
payment = client.post(f"/api/contracts/{cid}/payments", headers=H,
                      json={"direction": "receivable", "amount": "500.25",
                            "due_date": "2026-06-01", "stage": "首期"})
check("valid payment accepted", payment.status_code == 200, str(jr(payment)))
pid = (jr(payment).get("data") or {}).get("payment", {}).get("id")
if pid:
    rejected(client.post(f"/api/payments/{pid}/settle", headers=H,
                         json={"amount": "1e2", "paid_date": "2026-06-02"}),
             "bad settle amount rejected")

rejected(client.post(f"/api/contracts/{cid}/supplements", headers=H,
                     json={"supplement_no": "SUP-1", "title": "变更",
                           "amount_delta": "1e3"}),
         "bad supplement delta rejected")
rejected(client.post(f"/api/contracts/{cid}/supplements", headers=H,
                     json={"supplement_no": "SUP-2", "title": "变更",
                           "effective_date": "2026-08-01",
                           "new_end_date": "2026-07-01"}),
         "new end date before effective date rejected")
check("valid supplement accepted",
      client.post(f"/api/contracts/{cid}/supplements", headers=H,
                  json={"supplement_no": "SUP-3", "title": "金额变更",
                        "amount_delta": "-100.50"}).status_code == 200)

# --- upgrade network settings ---
proxy_resp = client.put("/api/system/upgrade/settings", headers=H,
                        json={"proxy": "ftp://127.0.0.1:8080"})
check("non-http proxy rejected", proxy_resp.status_code == 422
      and "代理地址格式不正确" in str(jr(proxy_resp)), str(jr(proxy_resp)))
check("valid proxy accepted",
      client.put("/api/system/upgrade/settings", headers=H,
                 json={"proxy": "http://127.0.0.1:8080", "github_proxy": ""}).status_code == 200)

# --- approval comments / notification e-mail arrays ---
rejected(client.post("/api/approvals/batch-approve", headers=H,
                     json={"node_ids": [1], "comment": "x" * 501}),
         "overlong approval comment rejected")
rejected(client.post("/api/approvals/batch-approve", headers=H,
                     json={"node_ids": [1], "comment": "\x01"}),
         "control char in comment rejected")

print("=" * 72)
print(f"RESULT: {len(PASS)} passed, {len(FAIL)} failed")
print("=" * 72)
if FAIL:
    for name, detail in FAIL:
        print(f"  - {name}: {detail[:300]}")
    sys.exit(1)
