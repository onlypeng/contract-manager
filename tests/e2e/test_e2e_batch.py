"""Batch contract import + batch approval E2E (isolated DB)."""
import io
import json
import os
import tempfile

from openpyxl import Workbook, load_workbook

TMP = tempfile.mkdtemp(prefix="cm-e2e-batch-")
os.environ["DATABASE_PATH"] = os.path.join(TMP, "test.db")
os.environ["UPLOAD_FOLDER"] = os.path.join(TMP, "uploads")
os.environ["SCHEDULER_ENABLED"] = "0"
os.environ["SEED_AUTO"] = "1"
os.environ["ADMIN_PASSWORD"] = "Admin@123"

import sys  # noqa: E402
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))  # noqa: E402

from app import create_app  # noqa: E402

app = create_app()
app.config["TESTING"] = True
client = app.test_client()

PASS, FAIL = [], []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name if cond else (name, detail))
    print(f"  [{'PASS' if cond else 'FAIL'}] {name}" + ("" if cond else f" :: {detail}"))


def jr(r):
    try:
        return json.loads(r.data)
    except Exception:
        return {"_raw": r.data[:200].decode("utf-8", "replace")}


H = {"Authorization": "Bearer " + jr(
    client.post("/api/auth/login", json={"username": "admin", "password": "Admin@123"})
)["data"]["token"]}

print("=" * 70)
print("BATCH IMPORT + BATCH APPROVAL E2E TEST")
print("=" * 70)

# Pick an active contract type from the seeded dictionary.
bootstrap = jr(client.get("/api/meta/bootstrap", headers=H))["data"]
type_options = bootstrap.get("dicts", {}).get("contract_type", [])
CTYPE = type_options[0]["value"] if type_options else "服务协议"
print(f"\n[setup] using contract type: {CTYPE}")
print(f"[setup] bootstrap keys: {sorted(bootstrap.keys())[:10]}")


def make_flow(nodes):
    r = client.post("/api/flows", headers=H, json={
        "name": f"批量测试流程-{CTYPE}", "contract_type": CTYPE,
        "description": "批量审批测试", "is_active": True, "nodes": nodes,
    })
    if r.status_code not in (200, 201):
        return None, jr(r)
    fid = jr(r)["data"]["id"]
    r2 = client.put(f"/api/flows/{fid}", headers=H, json={
        "name": f"批量测试流程-{CTYPE}", "contract_type": CTYPE,
        "description": "批量审批测试", "is_active": True, "nodes": nodes,
    })
    if r2.status_code != 200:
        return None, jr(r2)
    return fid, None


# ---------------------------------------------------------------- [A] CSV import
print("\n[A] Batch import from pasted CSV")
csv_text = "\n".join([
    "标题,合同类型,相对方,金额,币种,开始日期,结束日期,分组,备注",
    f"批量导入合同A,{CTYPE},批量相对方公司,10000,CNY,2026-01-01,2026-12-31,,备注A",
    f"批量导入合同B,{CTYPE},批量相对方公司,20000,CNY,2026-02-01,2026-12-31,,备注B",
    f",{CTYPE},批量相对方公司,30000,CNY,2026-03-01,2026-12-31,,缺标题",
    f"批量导入合同D,不存在的类型XYZ,批量相对方公司,40000,CNY,2026-04-01,2026-12-31,,错误类型",
])
r = client.post("/api/contracts/batch-import", headers=H, json={"csv": csv_text})
res = jr(r)
check("CSV import 200", r.status_code == 200, str(r.status_code) + " " + str(res)[:200])
data = (res.get("data") or {})
check("CSV total=4", data.get("total") == 4, str(data.get("total")))
check("CSV created=2", data.get("created") == 2, str(data.get("created")))
check("CSV failed=2", data.get("failed") == 2, str(data.get("failed")))
items = data.get("items") or []
check("CSV failed rows reported",
      sum(1 for i in items if not i.get("ok")) == 2, str([i.get("ok") for i in items]))
check("CSV failed rows carry reasons",
      all(i.get("errors") for i in items if not i.get("ok")), str(items)[:300])

r = client.get("/api/contracts", headers=H, query_string={"keyword": "批量导入合同A"})
found = (jr(r).get("data") or {}).get("items") or []
check("imported contract A searchable", len(found) == 1, str(len(found)))
if found:
    check("imported contract A remark stored", found[0].get("remark") == "备注A", str(found[0].get("remark")))
    check("imported contract A amount stored", float(found[0].get("amount") or 0) == 10000,
          str(found[0].get("amount")))

# ---------------------------------------------------------------- [B] XLSX import
print("\n[B] Batch import from uploaded XLSX")
wb = Workbook()
ws = wb.active
ws.append(["标题", "合同类型", "相对方", "金额", "币种", "开始日期", "结束日期", "备注"])
ws.append(["Excel导入合同X", CTYPE, "批量相对方公司", 5200, "CNY", "2026-05-01", "2026-11-30", "来自Excel"])
ws.append(["Excel导入合同Y", CTYPE, "批量相对方公司", 6200, "CNY", "2026-06-01", "2026-11-30", ""])
buf = io.BytesIO()
wb.save(buf)
buf.seek(0)
r = client.post(
    "/api/contracts/batch-import", headers=H,
    data={"file": (buf, "contracts.xlsx",
                   "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    content_type="multipart/form-data",
)
res = jr(r)
check("XLSX import 200", r.status_code == 200, str(r.status_code) + " " + str(res)[:200])
data = res.get("data") or {}
check("XLSX created=2", data.get("created") == 2, str(data.get("created")))
r = client.get("/api/contracts", headers=H, query_string={"keyword": "Excel导入合同X"})
found = (jr(r).get("data") or {}).get("items") or []
check("XLSX imported row searchable", len(found) == 1, str(len(found)))
if found:
    check("XLSX date cell normalised", found[0].get("start_date") == "2026-05-01",
          str(found[0].get("start_date")))

# Reject unsupported extension
r = client.post(
    "/api/contracts/batch-import", headers=H,
    data={"file": (io.BytesIO(b"hello"), "notes.txt", "text/plain")},
    content_type="multipart/form-data",
)
check("unsupported file rejected 422", r.status_code == 422, str(r.status_code))

# Missing table headers
r = client.post("/api/contracts/batch-import", headers=H, json={"csv": "姓名,电话\n张三,123"})
check("missing required headers rejected", r.status_code == 422, str(r.status_code))

# ---------------------------------------------------------------- [C] Template
print("\n[C] Import template download")
r = client.get("/api/contracts/import-template", headers=H)
check("template download 200", r.status_code == 200, str(r.status_code))
check("template is xlsx", r.data[:2] == b"PK", str(r.data[:4]))
try:
    twb = load_workbook(io.BytesIO(r.data))
    headers = [c.value for c in next(twb["合同导入"].iter_rows(max_row=1))]
    check("template headers include 标题 and 相对方",
          "标题" in headers and "相对方" in headers, str(headers))
except Exception as exc:
    check("template parseable", False, str(exc))

# ---------------------------------------------------------------- [D] Batch approve
print("\n[D] Batch approve")
BATCH_TYPE = "批量测试合同"
with app.app_context():
    from app.db import get_db
    db = get_db()
    if not db.execute(
        "SELECT 1 FROM dict_entry WHERE type_code='contract_type' AND value=?",
        (BATCH_TYPE,),
    ).fetchone():
        db.execute(
            """INSERT INTO dict_entry (type_code,value,label,sort_order,is_active,created_at,updated_at)
               VALUES ('contract_type',?,?,?,1,?,?)""",
            (BATCH_TYPE, BATCH_TYPE, 95, "2026-01-01 00:00:00", "2026-01-01 00:00:00"),
        )
    db.commit()

CTYPE = BATCH_TYPE
fid, err = make_flow([{
    "node_name": "管理员批量审批", "approver_type": "role", "approver_role": "admin",
    "department_id": None, "sign_mode": "single",
    "condition_field": "", "condition_op": "eq", "condition_value": "",
}])
check("batch flow created", bool(fid), str(err))

node_ids = []
for name in ("批量审批合同一", "批量审批合同二"):
    r = client.post("/api/contracts", headers=H, json={
        "title": name, "contract_type": CTYPE, "counterparty": "批量相对方公司",
        "amount": "1000", "currency": "CNY",
        "start_date": "2026-01-01", "signed_date": "2026-01-02", "end_date": "2026-12-31",
    })
    cid = jr(r).get("data", {}).get("id")
    r = client.post(f"/api/contracts/{cid}/submit", headers=H, json={})
    check(f"submit {name} 200", r.status_code == 200,
          str(r.status_code) + " " + str(jr(r))[:200])
    det = jr(client.get(f"/api/contracts/{cid}", headers=H))["data"]
    for n in det.get("nodes", []):
        if n["node_order"] == det["instance"]["current_node_order"] and n["result"] == "pending":
            node_ids.append(n["id"])
            break

check("two pending nodes collected", len(node_ids) == 2, str(node_ids))

r = client.post("/api/approvals/batch-approve", headers=H, json={
    "node_ids": node_ids + [999999], "comment": "批量同意",
})
res = jr(r)
check("batch-approve 200", r.status_code == 200, str(r.status_code) + " " + str(res)[:200])
data = res.get("data") or {}
check("batch-approve approved=2", data.get("approved") == 2, str(data.get("approved")))
check("batch-approve failed=1", data.get("failed") == 1, str(data.get("failed")))

# Both contracts should now be approved
for cid_title in ("批量审批合同一", "批量审批合同二"):
    r = client.get("/api/contracts", headers=H, query_string={"keyword": cid_title})
    rows = (jr(r).get("data") or {}).get("items") or []
    check(f"{cid_title} approved", bool(rows) and rows[0].get("status") == "approved",
          str(rows[0].get("status")) if rows else "not found")

# Re-approving already handled nodes must fail gracefully, not 500.
r = client.post("/api/approvals/batch-approve", headers=H, json={
    "node_ids": node_ids, "comment": "重复提交",
})
res = jr(r)
check("repeat batch-approve 200 with failures",
      r.status_code == 200 and (res.get("data") or {}).get("approved") == 0,
      str(r.status_code) + " " + str(res)[:200])

# Empty selection rejected
r = client.post("/api/approvals/batch-approve", headers=H, json={"node_ids": []})
check("empty batch-approve rejected 422", r.status_code == 422, str(r.status_code))

print("\n" + "=" * 70)
print(f"RESULT: {len(PASS)} passed, {len(FAIL)} failed")
print("=" * 70)
if FAIL:
    for item in FAIL:
        print("FAILED:", item)
    raise SystemExit(1)
