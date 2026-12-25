"""Contract renewal E2E: prefill source link + full approval flow (isolated DB)."""
import io
import json
import os
import tempfile

TMP = tempfile.mkdtemp(prefix="cm-e2e-renew-")
os.environ["DATABASE_PATH"] = os.path.join(TMP, "test.db")
os.environ["UPLOAD_FOLDER"] = os.path.join(TMP, "uploads")
os.environ["SCHEDULER_ENABLED"] = "0"
os.environ["SEED_AUTO"] = "1"
os.environ["ADMIN_PASSWORD"] = "Admin@123"

import sys  # noqa: E402
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))  # noqa: E402

from app import create_app  # noqa: E402
from _legacy_roles import seed_legacy_roles  # noqa: E402
from app.utils import hash_password  # noqa: E402

app = create_app()
app.config["TESTING"] = True
seed_legacy_roles(app)
client = app.test_client()

PASS, FAIL = [], []

JPG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name if cond else (name, detail))
    print(f"  [{'PASS' if cond else 'FAIL'}] {name}" + ("" if cond else f" :: {detail}"))


def jr(r):
    try:
        return json.loads(r.data)
    except Exception:
        return {"_raw": r.data[:200].decode("utf-8", "replace")}


def login(username, password):
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    return {"Authorization": "Bearer " + jr(r)["data"]["token"]}


H = login("admin", "Admin@123")

print("=" * 70)
print("CONTRACT RENEWAL E2E TEST")
print("=" * 70)

CTYPE = "续期测试类型"
with app.app_context():
    from app.db import get_db
    db = get_db()
    if not db.execute(
        "SELECT 1 FROM dict_entry WHERE type_code='contract_type' AND value=?", (CTYPE,)
    ).fetchone():
        db.execute(
            """INSERT INTO dict_entry (type_code,value,label,sort_order,is_active,created_at,updated_at)
               VALUES ('contract_type',?,?,?,1,?,?)""",
            (CTYPE, CTYPE, 97, "2026-01-01 00:00:00", "2026-01-01 00:00:00"),
        )
    db.execute(
        "INSERT OR IGNORE INTO department (name, is_active, created_at, updated_at) "
        "VALUES ('销售部', 1, '2026-01-01 00:00:00', '2026-01-01 00:00:00')"
    )
    if not db.execute("SELECT 1 FROM user WHERE username='sales1'").fetchone():
        dept = db.execute("SELECT id FROM department WHERE name='销售部'").fetchone()
        db.execute(
            """INSERT INTO user (username,password_hash,display_name,role,department,
                                 department_id,is_active,created_at)
               VALUES (?,?,?,?,?,?,1,?)""",
            ("sales1", hash_password("Pass@123"), "业务甲", "business", "销售部",
             dept["id"] if dept else None, "2026-01-01 00:00:00"),
        )
    db.commit()
SALES = login("sales1", "Pass@123")


def make_flow(nodes, contract_type=CTYPE, name="续期类型流程"):
    r = client.post("/api/flows", headers=H, json={
        "name": name, "contract_type": contract_type, "description": "续期测试",
        "is_active": True, "nodes": nodes,
    })
    if r.status_code not in (200, 201):
        return None, jr(r)
    fid = jr(r)["data"]["id"]
    r2 = client.put(f"/api/flows/{fid}", headers=H, json={
        "name": name, "contract_type": contract_type, "description": "续期测试",
        "is_active": True, "nodes": nodes,
    })
    if r2.status_code != 200:
        return None, jr(r2)
    return fid, None


fid, err = make_flow([{
    "node_name": "类型专属审批", "approver_type": "role", "approver_role": "admin",
    "department_id": None, "sign_mode": "single",
    "condition_field": "", "condition_op": "eq", "condition_value": "",
}])
check("type flow created", bool(fid), str(err))


def make_signed(token=H, title="已签基础合同"):
    dept_name = "销售部" if token is SALES else "管理层"
    r = client.post(
        "/api/contracts/signed", headers=token,
        data={
            "title": title, "contract_type": CTYPE, "counterparty": "续期相对方",
            "amount": "30000", "currency": "CNY", "start_date": "2026-01-01",
            "signed_date": "2026-01-01", "end_date": "2026-12-31",
            "department": dept_name, "signer": "签署人",
            "sealed_scan": [(io.BytesIO(JPG), "base.jpg")],
        },
        content_type="multipart/form-data",
    )
    return jr(r).get("data", {}).get("id")


base_id = make_signed()
check("base signed contract created", bool(base_id), str(base_id))


def detail(cid, token=H):
    return jr(client.get(f"/api/contracts/{cid}", headers=token))["data"]


base = detail(base_id)
check("base contract can renew", base["permissions"]["can_renew"] is True,
      str(base["permissions"].get("can_renew")))

# ---------------------------------------------------------------- [A] validation
print("\n[A] Renewal source validation")
payload_base = {
    "title": "续期合同", "contract_type": CTYPE, "counterparty": "续期相对方",
    "amount": "30000", "currency": "CNY", "start_date": "2027-01-01",
    "signed_date": "2026-12-01", "end_date": "2027-12-31", "department": "管理层",
}
r = client.post("/api/contracts", headers=H, json={**payload_base, "renewed_from_id": 999999})
check("nonexistent source rejected 422", r.status_code == 422, str(r.status_code))
check("nonexistent source error mentions 续期",
      any("续期" in e for e in (jr(r).get("errors") or [])), str(jr(r).get("errors")))

# Renewing a draft contract is not allowed.
r = client.post("/api/contracts", headers=H, json=payload_base)
draft_id = (jr(r).get("data") or {}).get("id")
r = client.post("/api/contracts", headers=H, json={**payload_base, "renewed_from_id": draft_id})
check("draft source rejected 422", r.status_code == 422,
      str(r.status_code) + " " + str(jr(r))[:200])
check("draft source error explains status",
      any("已通过" in e or "已签署" in e for e in (jr(r).get("errors") or [])),
      str(jr(r).get("errors")))

# Another user cannot renew a contract they cannot see.
r = client.post("/api/contracts", headers=SALES, json={**payload_base, "renewed_from_id": base_id})
check("foreign contract protected 422", r.status_code == 422, str(r.status_code))
check("foreign contract error mentions 权限",
      any("权限" in e for e in (jr(r).get("errors") or [])), str(jr(r).get("errors")))

# ---------------------------------------------------------------- [B] create renewal
print("\n[B] Create renewal with manual overrides + link to source")
renew_payload = {
    **payload_base,
    "title": "续期合同（手动改标题）",
    "amount": "88000",
    "remark": "续期补充说明",
    "renewed_from_id": base_id,
}
r = client.post("/api/contracts", headers=H, json=renew_payload)
res = jr(r)
check("create renewal 200", r.status_code == 200, str(r.status_code) + " " + str(res)[:200])
renew_id = (res.get("data") or {}).get("id")
det = detail(renew_id)
check("renewal starts as draft", det["contract"]["status"] == "draft", det["contract"]["status"])
check("renewal source is internal", det["contract"]["source"] == "internal",
      det["contract"].get("source"))
check("renewal links back to source", det["contract"]["renewed_from_id"] == base_id,
      str(det["contract"].get("renewed_from_id")))
check("manual override title kept", det["contract"]["title"] == "续期合同（手动改标题）",
      det["contract"].get("title"))
check("manual override amount kept", float(det["contract"]["amount"]) == 88000,
      str(det["contract"].get("amount")))
check("renewal detail exposes renewed_from",
      (det.get("renewed_from") or {}).get("id") == base_id, str(det.get("renewed_from")))
base = detail(base_id)
check("source detail lists renewal",
      any(item["id"] == renew_id for item in base.get("renewals", [])), str(base.get("renewals")))

r = client.get("/api/contracts", headers=H, query_string={"keyword": "续期合同（手动改标题）"})
rows = (jr(r).get("data") or {}).get("items") or []
check("list row carries renewed_from_id",
      bool(rows) and rows[0].get("renewed_from_id") == base_id,
      str(rows[0].get("renewed_from_id") if rows else None))

# Editing a renewal keeps the source link.
r = client.put(f"/api/contracts/{renew_id}", headers=H, json={
    "title": "续期合同（手动改标题）v2", "contract_type": CTYPE, "counterparty": "续期相对方",
    "amount": "88000", "currency": "CNY", "start_date": "2027-01-01",
    "signed_date": "2026-12-01", "end_date": "2027-12-31", "department": "管理层",
    "remark": "续期补充说明",
})
check("update renewal 200", r.status_code == 200, str(r.status_code))
check("source link preserved after edit",
      detail(renew_id)["contract"]["renewed_from_id"] == base_id, "")

# ---------------------------------------------------------------- [C] full approval
print("\n[C] Renewal goes through full approval flow (type flow, not external)")
r = client.post(f"/api/contracts/{renew_id}/submit", headers=H, json={})
check("submit renewal 200", r.status_code == 200, str(r.status_code) + " " + str(jr(r))[:200])
det = detail(renew_id)
check("renewal status approving after submit", det["contract"]["status"] == "approving",
      det["contract"]["status"])
node_names = [n["node_name"] for n in det.get("nodes", [])]
check("type flow used for renewal", node_names == ["类型专属审批"], str(node_names))

inst = det.get("instance") or {}
pending = next((n for n in det.get("nodes", [])
                if n["node_order"] == inst.get("current_node_order")
                and n["result"] == "pending"), None)
check("pending approval node exists", pending is not None, str(inst))
if pending:
    r = client.post(f"/api/approvals/{pending['id']}/approve",
                    headers=H, json={"comment": "续期同意"})
    check("approve renewal node 200", r.status_code == 200, str(r.status_code))
det = detail(renew_id)
check("renewal becomes approved after approval", det["contract"]["status"] == "approved",
      det["contract"]["status"])
check("source contract stays unchanged", detail(base_id)["contract"]["status"] == "signed",
      detail(base_id)["contract"]["status"])

# A renewal can itself be renewed again (chain).
r = client.post("/api/contracts", headers=H, json={
    **payload_base, "title": "二次续期合同", "renewed_from_id": renew_id,
})
res = jr(r)
check("renew from approved renewal 200", r.status_code == 200,
      str(r.status_code) + " " + str(res)[:200])
second_id = (res.get("data") or {}).get("id")
check("renewal chain recorded on middle contract",
      any(item["id"] == second_id for item in detail(renew_id).get("renewals", [])), "")

# ---------------------------------------------------------------- [D] archived source + owner
print("\n[D] Archived source + owner permissions")
r = client.post(f"/api/contracts/{base_id}/archive", headers=H, json={})
check("archive base 200", r.status_code == 200, str(r.status_code))
base = detail(base_id)
check("archived contract can still be renewed", base["permissions"]["can_renew"] is True,
      str(base["permissions"].get("can_renew")))
r = client.post("/api/contracts", headers=H, json={
    **payload_base, "title": "归档合同续期", "renewed_from_id": base_id,
})
check("renew from archived 200", r.status_code == 200, str(r.status_code))

sales_base = make_signed(token=SALES, title="业务员已签合同")
check("business owner signed contract created", bool(sales_base), str(sales_base))
det_sales = detail(sales_base, token=SALES)
check("owner can renew own contract", det_sales["permissions"]["can_renew"] is True,
      str(det_sales["permissions"].get("can_renew")))
r = client.post("/api/contracts", headers=SALES, json={
    **payload_base, "title": "业务员续期合同", "department": "销售部",
    "renewed_from_id": sales_base,
})
check("owner creates renewal 200", r.status_code == 200,
      str(r.status_code) + " " + str(jr(r))[:200])

# Draft contracts expose no renew permission.
r = client.get(f"/api/contracts/{draft_id}", headers=H)
check("draft contract can_renew false",
      (jr(r).get("data") or {}).get("permissions", {}).get("can_renew") is False, "")

print("\n" + "=" * 70)
print(f"RESULT: {len(PASS)} passed, {len(FAIL)} failed")
print("=" * 70)
if FAIL:
    for item in FAIL:
        print("FAILED:", item)
    raise SystemExit(1)
