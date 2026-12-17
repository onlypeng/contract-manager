"""Approval lifecycle + PDF content verification (isolated DB)."""
import io
import json
import os
import shutil
import tempfile

TMP = tempfile.mkdtemp(prefix="cm-e2e-approve-")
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


H = {"Authorization": "Bearer " + client.post(
    "/api/auth/login", json={"username": "admin", "password": "Admin@123"}
).get_json()["data"]["token"]}

print("=" * 70)
print("APPROVAL LIFECYCLE + PDF CONTENT TEST")
print("=" * 70)

# Setup: company + counterparty + template + contract
client.put("/api/settings/company", headers=H, json={
    "company_name": "甲方测试公司", "company_bank_name": "建行", "company_bank_account": "1234567890123456",
})
client.post("/api/counterparties", headers=H, json={
    "name": "乙方测试公司", "bank_name": "工行", "bank_account": "6543210987654321",
})
from app.sample_template import build_sample_docx
r = client.post("/api/templates", headers=H, data={
    "name": "审批测试模板", "contract_type": "服务协议",
    "file": (io.BytesIO(build_sample_docx()), "t.docx",
             "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
}, content_type="multipart/form-data")
tid = r.get_json()["data"]["id"]

# Verify migrated flow exists
r = client.get("/api/flows", headers=H)
flows = r.get_json()["data"].get("items", [])
print(f"\n[setup] flows migrated: {[f['contract_type'] for f in flows]}")

# Create contract
payload = {
    "title": "审批流程测试合同", "contract_type": "服务协议",
    "counterparty": "乙方测试公司", "amount": "88888.00", "currency": "CNY",
    "start_date": "2026-01-01", "signed_date": "2026-01-02", "end_date": "2026-12-31",
    "department": "管理层", "template_id": tid,
    "template_values": {"合作内容": "系统集成服务", "交付标准": "验收合格",
                        "付款方式": "一次性付清", "争议管辖地": "上海"},
    "notify_user_ids": [1],
}
r = client.post("/api/contracts", headers=H, json=payload)
cid = r.get_json()["data"]["id"]
body_fid = r.get_json()["data"]["body_file_id"]
print(f"[setup] contract id={cid}, body_file_id={body_fid}")

# ---------------------------------------------------------------- PDF content
print("\n[A] Body PDF content")
r = client.get(f"/api/contracts/{cid}/files/{body_fid}", headers=H)
pdf_bytes = r.data
check("body PDF is %PDF", pdf_bytes[:4] == b"%PDF", str(pdf_bytes[:20]))
check("body PDF non-trivial size", len(pdf_bytes) > 3000, f"bytes={len(pdf_bytes)}")
from pypdf import PdfReader
try:
    reader = PdfReader(io.BytesIO(pdf_bytes))
    text = "\n".join(p.extract_text() or "" for p in reader.pages)
    check("PDF has pages", len(reader.pages) >= 1, f"pages={len(reader.pages)}")
    for token in ("甲方测试公司", "乙方测试公司", "系统集成服务", "88888"):
        check(f"PDF text contains {token}", token in text, text[:200])
    print(f"  [info] extracted text length = {len(text)}")
except Exception as e:
    check("PDF text extractable", False, str(e))

# ---------------------------------------------------------------- submit
print("\n[B] Submit for approval")
r = client.post(f"/api/contracts/{cid}/submit", headers=H, json={})
check("submit 200", r.status_code == 200,
      f"{r.status_code} {json.dumps(jr(r), ensure_ascii=False)[:250]}")
r = client.get(f"/api/contracts/{cid}", headers=H)
det = r.get_json()["data"]
check("status=approving", det["contract"]["status"] == "approving", det["contract"].get("status"))
inst = det.get("instance") or {}
check("approval instance created", bool(inst), str(inst)[:200])
nodes = det.get("nodes", [])
check("approval nodes exist", len(nodes) >= 1, f"nodes={len(nodes)}")

# notification created on submit
r = client.get("/api/notifications", headers=H)
notes = r.get_json()["data"].get("items", [])
check("todo notification on submit", any("审批" in json.dumps(n, ensure_ascii=False) for n in notes),
      json.dumps(notes, ensure_ascii=False)[:250])

# ---------------------------------------------------------------- approve all nodes
print("\n[C] Approve through all nodes + body freeze")
# Re-fetch node ids each time (orders advance); always approve the current pending node
for i in range(10):
    r = client.get(f"/api/contracts/{cid}", headers=H)
    det = r.get_json()["data"]
    pending = [n for n in det.get("nodes", []) if n.get("result") == "pending"]
    if not pending:
        break
    node = min(pending, key=lambda n: n.get("node_order", 0))
    r = client.post(f"/api/approvals/{node['id']}/approve", headers=H,
                    json={"comment": f"测试通过{i+1}", "notify_user_ids": [1]})
    check(f"approve node {i+1} (order {node['node_order']}) 200", r.status_code == 200,
          f"{r.status_code} {json.dumps(jr(r), ensure_ascii=False)[:250]}")

r = client.get(f"/api/contracts/{cid}", headers=H)
det = r.get_json()["data"]
check("final status=approved", det["contract"]["status"] == "approved", det["contract"].get("status"))

# frozen body version
files = det.get("files", [])
body_files = [f for f in files if f.get("id") == body_fid]
frozen = [f for f in body_files if f.get("frozen_at")]
check("body frozen after approval", bool(frozen),
      json.dumps(body_files, ensure_ascii=False)[:300])

# ---------------------------------------------------------------- double-submit guard
print("\n[D] Concurrency / state guards")
r = client.post(f"/api/contracts/{cid}/submit", headers=H, json={})
check("re-submit approved contract rejected", r.status_code in (409, 400),
      f"{r.status_code} {json.dumps(jr(r), ensure_ascii=False)[:200]}")

# ---------------------------------------------------------------- audit log
print("\n[E] Audit log")
r = client.get("/api/admin/logs", headers=H)
check("audit logs 200", r.status_code == 200, str(r.status_code))
logs = r.get_json()["data"].get("items", [])
actions = {lg.get("action") for lg in logs}
check("create logged", "create" in actions, str(actions))
check("submit logged", "submit" in actions, str(actions))
check("approve logged", "approve" in actions, str(actions))
check("body_version logged", "body_version" in actions, str(actions))

print("\n" + "=" * 70)
print(f"RESULT: {len(PASS)} passed, {len(FAIL)} failed")
for name, detail in FAIL:
    print(f"  - {name}: {detail[:300]}")
print("=" * 70)

shutil.rmtree(TMP, ignore_errors=True)
import sys
sys.exit(1 if FAIL else 0)
