"""E2E: 独立上传（暂存）与表单保存解耦。

Covers:
- selecting a file uploads it immediately and returns a short-lived token;
- contract form save binds tokens in order (sealed page main/page2..., attachment);
- both external registration and signed entry work with tokens;
- legacy multipart upload path remains unchanged;
- token ownership / expiry / reuse / discard protections.

Run:  python tests/e2e/test_e2e_staged_uploads.py
"""
import io
import json
import os
import sys
import tempfile

TMP = tempfile.mkdtemp(prefix="cm-e2e-staged-")
os.environ["DATABASE_PATH"] = os.path.join(TMP, "test.db")
os.environ["UPLOAD_FOLDER"] = os.path.join(TMP, "uploads")
os.environ["SCHEDULER_ENABLED"] = "0"
os.environ["SEED_AUTO"] = "1"
os.environ["ADMIN_PASSWORD"] = "Admin@123"
os.environ["PDF_CONVERTER"] = "builtin"

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))  # noqa: E402

from app import create_app  # noqa: E402
from app.db import get_db  # noqa: E402

app = create_app()
app.config["TESTING"] = True
client = app.test_client()
PASS, FAIL = [], []
PDF = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF\n"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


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
        return {"_raw": resp.data[:300].decode("utf-8", "replace")}


def login(username, password="Pass@123"):
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    return {"Authorization": "Bearer " + (jr(r).get("data") or {}).get("token", "")}


H = login("admin", "Admin@123")
check("admin login", len(H["Authorization"]) > 20)
BOOT = jr(client.get("/api/meta/bootstrap", headers=H))["data"]
CTYPE = (BOOT.get("dicts", {}).get("contract_type") or [{}])[0].get("value", "服务协议")


def stage(filename, data, category="sealed_scan", headers=None, sort_order=0):
    form = {
        "file": (io.BytesIO(data), filename),
        "file_category": category,
        "sort_order": str(sort_order),
    }
    return client.post(
        "/api/uploads/staged", headers=headers or H,
        data=form, content_type="multipart/form-data",
    )


def contract_files(contract_id):
    with app.app_context():
        db = get_db()
        return [dict(r) for r in db.execute(
            "SELECT * FROM contract_file WHERE contract_id = ? AND deleted_at IS NULL ORDER BY id",
            (contract_id,),
        ).fetchall()]


def staged_rows():
    with app.app_context():
        return [dict(r) for r in get_db().execute("SELECT * FROM staged_upload").fetchall()]


def base_fields(title):
    return {
        "title": title,
        "contract_type": CTYPE,
        "counterparty": "独立上传测试公司",
        "signed_date": "2026-01-10",
        "end_date": "2026-12-31",
        "amount": "1000",
        "pricing_type": "fixed_total",
        "currency": "CNY",
    }


# 1. Independent upload with progress-capable endpoint
print("\n[1] 选择文件即独立上传")
r = stage("scan_1.pdf", PDF, "sealed_scan", sort_order=0)
check("stage sealed scan 1", r.status_code == 200, jr(r))
tok1 = (jr(r).get("data") or {}).get("token", "")
check("token returned", len(tok1) > 20)
r = stage("scan_2.png", PNG, "sealed_scan", sort_order=1)
check("stage sealed scan 2", r.status_code == 200, jr(r))
tok2 = (jr(r).get("data") or {}).get("token", "")
r = stage("attach.pdf", PDF, "attachment", sort_order=2)
check("stage attachment", r.status_code == 200, jr(r))
tok3 = (jr(r).get("data") or {}).get("token", "")

r = client.get("/api/uploads/staged", headers=H)
check("list staged uploads", r.status_code == 200 and len(jr(r)["data"]) == 3, jr(r))

bad = stage("bad.exe", b"MZ\x90\x00", "sealed_scan")
check("invalid file rejected at upload time", bad.status_code == 422, jr(bad))
bad_cat = stage("x.pdf", PDF, "draft")
check("invalid category rejected", bad_cat.status_code == 422, jr(bad_cat))

# 2. External registration bound by tokens (form save carries no file bytes)
print("\n[2] 外部合同登记仅提交 token")
payload = {**base_fields("外部独立上传合同"), "upload_tokens": [tok1, tok2, tok3], "submit": "0"}
r = client.post("/api/contracts/external", headers=H, json=payload)
check("external contract created via tokens", r.status_code == 200, jr(r))
cid = (jr(r).get("data") or {}).get("id")
files = contract_files(cid)
sealed = [f for f in files if f["file_category"] == "sealed_scan"]
atts = [f for f in files if f["file_category"] == "attachment"]
check("two sealed pages bound", len(sealed) == 2, files)
check("sealed page types main/page2", [f["file_type"] for f in sealed] == ["main", "page2"], sealed)
check("one attachment bound", len(atts) == 1 and atts[0]["original_name"] == "attach.pdf", atts)
check("staged records consumed", all(row["consumed_at"] for row in staged_rows()), staged_rows())
check("staging file removed", not any(os.path.isfile(os.path.join(TMP, "uploads", row["stored_path"])) for row in staged_rows()))

# 3. Signed contract entry bound by tokens
print("\n[3] 已签合同录入仅提交 token")
r = stage("signed_a.pdf", PDF, "sealed_scan", sort_order=0)
s1 = jr(r)["data"]["token"]
r = stage("signed_b.pdf", PDF, "sealed_scan", sort_order=1)
s2 = jr(r)["data"]["token"]
payload = {**base_fields("已签独立上传合同"), "upload_tokens": [s1, s2]}
r = client.post("/api/contracts/signed", headers=H, json=payload)
check("signed contract created via tokens", r.status_code == 200, jr(r))
sid = (jr(r).get("data") or {}).get("id")
sfiles = [f for f in contract_files(sid) if f["file_category"] == "sealed_scan"]
check("signed contract sealed pages", len(sfiles) == 2 and [f["file_type"] for f in sfiles] == ["main", "page2"], sfiles)

# 4. Validation and security
print("\n[4] 校验与越权保护")
r = client.post("/api/contracts/signed", headers=H, json=base_fields("无扫描件合同"))
check("missing sealed scan rejected", r.status_code == 422 and "请上传" in str(jr(r)), jr(r))

r = stage("reuse.pdf", PDF)
reuse_tok = jr(r)["data"]["token"]
payload = {**base_fields("重复 token 合同"), "upload_tokens": [reuse_tok, reuse_tok]}
r = client.post("/api/contracts/signed", headers=H, json=payload)
check("duplicate token rejected", r.status_code == 422, jr(r))

r = stage("discard.pdf", PDF)
discard_tok = jr(r)["data"]["token"]
r = client.delete(f"/api/uploads/staged/{discard_tok}", headers=H)
check("discard staged upload", r.status_code == 200, jr(r))
r = client.delete(f"/api/uploads/staged/{discard_tok}", headers=H)
check("discard again 404", r.status_code == 404, jr(r))

# Cross-user token: create a business user with contract create permission
with app.app_context():
    dept = get_db().execute("SELECT id FROM department ORDER BY id LIMIT 1").fetchone()["id"]
r = client.post("/api/admin/users", headers=H, json={
    "username": "stage_user", "display_name": "上传用户", "password": "Pass@123",
    "role": "business", "department_id": dept, "position_id": None,
    "gender": "", "email": "",
})
check("create second user", r.status_code == 200, jr(r))
UH = login("stage_user")
r = stage("other_user.pdf", PDF, headers=UH)
check("second user can stage", r.status_code == 200, jr(r))
other_tok = jr(r)["data"]["token"]
r = client.post("/api/contracts/signed", headers=H, json={
    **base_fields("越权 token 合同"), "upload_tokens": [other_tok],
})
check("cross-user token rejected", r.status_code == 422, jr(r))

# Expired token
r = stage("expired.pdf", PDF)
exp_tok = jr(r)["data"]["token"]
with app.app_context():
    db = get_db()
    db.execute("UPDATE staged_upload SET expires_at = '2000-01-01 00:00:00' WHERE token = ?", (exp_tok,))
    db.commit()
r = client.post("/api/contracts/signed", headers=H, json={
    **base_fields("过期 token 合同"), "upload_tokens": [exp_tok],
})
check("expired token rejected", r.status_code == 422, jr(r))

# 5. Legacy multipart path unchanged
print("\n[5] 兼容旧 multipart 直传")
legacy = {**base_fields("旧直传合同")}
for k, v in legacy.items():
    legacy[k] = v
legacy["sealed_scan"] = (io.BytesIO(PDF), "legacy.pdf")
legacy["submit"] = "0"
r = client.post("/api/contracts/external", headers=H, data=legacy, content_type="multipart/form-data")
check("legacy multipart still works", r.status_code == 200, jr(r))
lid = (jr(r).get("data") or {}).get("id")
lfiles = [f for f in contract_files(lid) if f["file_category"] == "sealed_scan"]
check("legacy file bound", len(lfiles) == 1 and lfiles[0]["original_name"] == "legacy.pdf", lfiles)

print(f"\n===== RESULT: {len(PASS)} passed, {len(FAIL)} failed =====")
if FAIL:
    for name, detail in FAIL:
        print(f"  FAILED: {name} :: {detail}")
    sys.exit(1)
