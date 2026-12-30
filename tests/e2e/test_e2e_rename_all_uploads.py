"""E2E: 所有上传文件改名 + 新建/编辑相对方内嵌附件管理。

Covers:
- contract file rename (attachment / sealed_scan / supplement, permission & status guards)
- staged upload rename and propagation to contract files on bind
- template filename rename (upload, edit, quick rename endpoint)
- counterparty create/edit with staged upload, rename, delete and binding
"""
import io
import json
import os
import sqlite3
import sys
import tempfile
from urllib.parse import unquote

TMP = tempfile.mkdtemp(prefix="cm-e2e-rename-all-")
os.environ["DATABASE_PATH"] = os.path.join(TMP, "test.db")
os.environ["UPLOAD_FOLDER"] = os.path.join(TMP, "uploads")
os.environ["SCHEDULER_ENABLED"] = "0"
os.environ["SEED_AUTO"] = "1"
os.environ["ADMIN_PASSWORD"] = "Admin@123"
os.environ["PDF_CONVERTER"] = "builtin"

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))  # noqa: E402

from app import create_app  # noqa: E402
from app.db import get_db  # noqa: E402
from app.sample_template import build_sample_docx  # noqa: E402

app = create_app()
app.config["TESTING"] = True
client = app.test_client()

PASS, FAIL = [], []
PDF = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF\n"


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name if cond else (name, detail))
    print(f"  [{'PASS' if cond else 'FAIL'}] {name}" + ("" if cond else f" :: {detail}"))


def jr(resp):
    try:
        return json.loads(resp.data)
    except Exception:
        return {"_raw": resp.data[:300].decode("utf-8", "replace")}


def data(resp):
    return jr(resp).get("data") or {}


def login(username, password="Pass@123"):
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    token = data(r).get("token")
    return {"Authorization": "Bearer " + token} if token else None


def conn():
    c = sqlite3.connect(os.environ["DATABASE_PATH"])
    c.row_factory = sqlite3.Row
    return c


def pdf(name="文件.pdf", content=PDF):
    return (io.BytesIO(content), name)


H = login("admin", "Admin@123")
check("admin login", H is not None)
BOOT = data(client.get("/api/meta/bootstrap", headers=H))
CTYPE = (BOOT.get("dicts", {}).get("contract_type") or [{}])[0].get("value", "服务协议")


def stage(filename, category="sealed_scan", content=PDF, headers=None, remark=None):
    form = {
        "file": (io.BytesIO(content), filename),
        "file_category": category,
    }
    if remark is not None:
        form["remark"] = remark
    return client.post(
        "/api/uploads/staged", headers=headers or H,
        data=form, content_type="multipart/form-data",
    )


def contract_fields(title):
    return {
        "title": title, "contract_type": CTYPE,
        "counterparty": "改名测试有限公司",
        "signed_date": "2026-01-10", "end_date": "2026-12-31",
        "amount": "1000", "pricing_type": "fixed_total", "currency": "CNY",
    }


def contract_files(cid):
    with app.app_context():
        db = get_db()
        return [dict(r) for r in db.execute(
            "SELECT * FROM contract_file WHERE contract_id = ? AND deleted_at IS NULL ORDER BY id",
            (cid,),
        ).fetchall()]


print("\n[A] Staged upload rename and propagation")
r = stage("原始盖章件.pdf", "sealed_scan")
check("stage sealed scan 200", r.status_code == 200, jr(r))
tok_sealed = data(r)["token"]
r = stage("原始附件.pdf", "attachment", remark="补充说明")
check("stage attachment with remark", r.status_code == 200 and data(r)["remark"] == "补充说明", jr(r))
tok_att = data(r)["token"]

r = client.patch(f"/api/uploads/staged/{tok_sealed}", headers=H, json={"name": "2026正式盖章件"})
check("rename staged sealed scan", r.status_code == 200 and data(r)["name"] == "2026正式盖章件.pdf", jr(r))
r = client.patch(f"/api/uploads/staged/{tok_att}", headers=H,
                 json={"original_name": "2026正式附件.pdf"})
check("rename staged attachment idempotent", r.status_code == 200 and data(r)["name"] == "2026正式附件.pdf", jr(r))

for bad in ("", "   ", "非法/名称", "非法:名称", "..", "x" * 130):
    rb = client.patch(f"/api/uploads/staged/{tok_att}", headers=H, json={"name": bad})
    check(f"staged rejects {bad[:16]!r}", rb.status_code == 422, jr(rb))

r = client.get(f"/api/uploads/staged/{tok_att}/download", headers=H)
check("staged download uses renamed name",
      r.status_code == 200 and "2026正式附件.pdf" in unquote(r.headers.get("Content-Disposition", "")),
      r.headers.get("Content-Disposition"))

r = client.post("/api/contracts/signed", headers=H, json={
    **contract_fields("改名传播合同"), "upload_tokens": [tok_sealed, tok_att],
})
check("signed contract created via renamed tokens", r.status_code == 200, jr(r))
CID = data(r)["id"]
files = contract_files(CID)
check("sealed name propagated", any(f["original_name"] == "2026正式盖章件.pdf" for f in files), files)
check("attachment name propagated",
      any(f["original_name"] == "2026正式附件.pdf" and f["remark"] == "补充说明" for f in files), files)
check("staged renamed token rejected after bind",
      client.patch(f"/api/uploads/staged/{tok_sealed}", headers=H, json={"name": "x"}).status_code == 404)


print("\n[B] Contract file rename (attachment / sealed / permission / status)")
r = client.post(
    f"/api/contracts/{CID}/files", headers=H,
    data={"file_category": "attachment", "file": pdf("合同附件.pdf")},
    content_type="multipart/form-data",
)
check("upload contract attachment", r.status_code == 200, jr(r))
FID = data(r)["id"]
with conn() as c:
    before = c.execute("SELECT stored_path, file_hash FROM contract_file WHERE id = ?", (FID,)).fetchone()

r = client.patch(f"/api/contracts/{CID}/files/{FID}", headers=H,
                 json={"name": "补充资质证明"})
check("contract file rename 200", r.status_code == 200 and data(r)["original_name"] == "补充资质证明.pdf", jr(r))
with conn() as c:
    after = c.execute("SELECT stored_path, file_hash FROM contract_file WHERE id = ?", (FID,)).fetchone()
check("contract physical path unchanged", after["stored_path"] == before["stored_path"])
check("contract file hash unchanged", after["file_hash"] == before["file_hash"])
r = client.get(f"/api/contracts/{CID}/files/{FID}", headers=H)
check("contract download uses renamed name",
      "补充资质证明.pdf" in unquote(r.headers.get("Content-Disposition", "")),
      r.headers.get("Content-Disposition"))

r = client.patch(f"/api/contracts/{CID}/files/{FID}", headers=H,
                 json={"original_name": "补充资质证明2026.pdf"})
check("contract rename via original_name", r.status_code == 200 and data(r)["original_name"] == "补充资质证明2026.pdf", jr(r))
for bad in ("", "非法\\名称", "非法*名称", ".."):
    rb = client.patch(f"/api/contracts/{CID}/files/{FID}", headers=H, json={"name": bad})
    check(f"contract rejects {bad[:16]!r}", rb.status_code == 422, jr(rb))

sealed_id = next(f["id"] for f in files if f["file_category"] == "sealed_scan")
r = client.patch(f"/api/contracts/{CID}/files/{sealed_id}", headers=H, json={"name": "最终盖章件"})
check("sealed scan rename 200", r.status_code == 200 and data(r)["original_name"] == "最终盖章件.pdf", jr(r))

# Draft body versions are system-managed.
with app.app_context():
    db = get_db()
    db.execute(
        """INSERT INTO contract_file
             (contract_id, file_category, file_type, original_name, stored_path,
              uploaded_at)
           VALUES (?, 'draft', 'main', '正文.pdf', 'draft/x.pdf', ?)""",
        (CID, "2026-01-01 00:00:00"),
    )
    db.commit()
    draft_id = db.execute(
        "SELECT id FROM contract_file WHERE contract_id = ? AND file_category = 'draft'", (CID,)
    ).fetchone()["id"]
r = client.patch(f"/api/contracts/{CID}/files/{draft_id}", headers=H, json={"name": "改正文"})
check("system draft cannot be renamed", r.status_code == 409, jr(r))

# View-only contract manager cannot rename.
client.post("/api/admin/users", headers=H, json={
    "username": "file_reader", "display_name": "只读合同人", "password": "Pass@123",
    "role": "viewer",
})
HR = login("file_reader")
check("viewer login", HR is not None)
r = client.post(f"/api/contracts/{CID}/managers", headers=H, json={
    "username": "file_reader",
    "permissions": {"view": True, "edit": False, "files": False, "delete": False},
})
check("grant view-only manager", r.status_code == 200, jr(r))
r = client.get(f"/api/contracts/{CID}", headers=HR)
check("viewer can open contract", r.status_code == 200, r.status_code)
r = client.patch(f"/api/contracts/{CID}/files/{FID}", headers=HR, json={"name": "越权改名"})
check("viewer cannot rename contract file", r.status_code == 403, r.status_code)

# Archived contract files are read-only.
r = client.post(f"/api/contracts/{CID}/archive", headers=H, json={})
check("archive contract", r.status_code == 200, jr(r))
r = client.patch(f"/api/contracts/{CID}/files/{FID}", headers=H, json={"name": "归档改名"})
check("archived contract file rename blocked", r.status_code == 409, jr(r))
with conn() as c:
    c.execute("UPDATE contract SET status = 'signed' WHERE id = ?", (CID,))
    c.commit()


print("\n[C] Supplement attachment rename")
r = client.post(f"/api/contracts/{CID}/supplements", headers=H, json={
    "supplement_no": "BC-001", "title": "补充协议一", "supp_type": "amount",
    "amount_delta": 100, "signed_date": "2026-02-01",
    "effective_date": "2026-02-01", "status": "effective",
})
check("create supplement", r.status_code == 200, jr(r))
SID = data(r)["supplement"]["id"]
r = client.post(
    f"/api/contracts/{CID}/supplements/{SID}/attachment", headers=H,
    data={"file": pdf("补充协议盖章.pdf")}, content_type="multipart/form-data",
)
check("upload supplement attachment", r.status_code == 200, jr(r))
SUP_FID = data(r)["file_id"]
r = client.patch(f"/api/contracts/{CID}/files/{SUP_FID}", headers=H, json={"name": "补充协议2026盖章"})
check("supplement attachment rename", r.status_code == 200
      and data(r)["original_name"] == "补充协议2026盖章.pdf", jr(r))
r = client.get(f"/api/contracts/{CID}/supplements", headers=H)
sup = next(s for s in data(r)["items"] if s["id"] == SID)
check("supplement list reflects renamed attachment",
      sup.get("attachment", {}).get("original_name") == "补充协议2026盖章.pdf", sup.get("attachment"))


print("\n[D] Template filename rename")
r = client.post("/api/templates", headers=H, data={
    "name": "改名测试模板", "contract_type": CTYPE,
    "file_name": "模板自定义文件名",
    "file": (io.BytesIO(build_sample_docx()), "原模板.docx"),
}, content_type="multipart/form-data")
check("template upload with custom file_name", r.status_code == 200
      and "改名" not in str(jr(r)), jr(r))
TID = data(r)["id"]
r = client.get("/api/templates", headers=H)
tpl = next(t for t in data(r)["items"] if t["id"] == TID)
check("template original_name set from file_name",
      tpl["original_name"] == "模板自定义文件名.docx", tpl["original_name"])
r = client.patch(f"/api/templates/{TID}/rename", headers=H, json={"name": "2026版标准模板"})
check("template quick rename", r.status_code == 200
      and data(r)["original_name"] == "2026版标准模板.docx", jr(r))
r = client.patch(f"/api/templates/{TID}/rename", headers=H, json={"name": "非法/名称"})
check("template rejects illegal name", r.status_code == 422, jr(r))
r = client.put(f"/api/templates/{TID}", headers=H, data={
    "name": "改名测试模板", "contract_type": CTYPE,
    "file_name": "编辑时改名",
}, content_type="multipart/form-data")
check("template edit renames filename without replacing file", r.status_code == 200, jr(r))
r = client.get("/api/templates", headers=H)
tpl = next(t for t in data(r)["items"] if t["id"] == TID)
check("template edit rename applied", tpl["original_name"] == "编辑时改名.docx", tpl["original_name"])


print("\n[E] Counterparty create with staged files (upload/rename/delete/bind)")
r = client.post("/api/admin/roles", headers=H,
                json={"role": "cp_mgr_rename", "name": "相对方维护",
                      "permissions": ["counterparty:manage"]})
client.post("/api/admin/users", headers=H, json={
    "username": "cp_mgr_rename", "display_name": "相对方管理员",
    "password": "Pass@123", "roles": ["cp_mgr_rename"],
})
HMGR = login("cp_mgr_rename")
check("counterparty manager login", HMGR is not None)

r = stage("营业执照.pdf", "counterparty", headers=HMGR, remark="主体资质")
check("counterparty manager stages file", r.status_code == 200, jr(r))
tok_cp1 = data(r)["token"]
r = stage("作废文件.pdf", "counterparty", headers=HMGR)
tok_cp_del = data(r)["token"]
r = stage("开户许可.pdf", "counterparty", headers=HMGR)
tok_cp2 = data(r)["token"]

r = client.patch(f"/api/uploads/staged/{tok_cp1}", headers=HMGR, json={"name": "恒信营业执照2026"})
check("rename staged counterparty file", r.status_code == 200
      and data(r)["name"] == "恒信营业执照2026.pdf", jr(r))
r = client.patch(f"/api/uploads/staged/{tok_cp1}", headers=H, json={"name": "越权改名"})
check("other user cannot rename staged counterparty file", r.status_code == 404, jr(r))
r = client.delete(f"/api/uploads/staged/{tok_cp_del}", headers=HMGR)
check("discard staged counterparty file", r.status_code == 200, jr(r))
r = client.get(f"/api/uploads/staged/{tok_cp1}/download", headers=HMGR)
check("staged counterparty download uses renamed name",
      r.status_code == 200 and "恒信营业执照2026.pdf" in unquote(r.headers.get("Content-Disposition", "")),
      r.headers.get("Content-Disposition"))

r = client.post("/api/counterparties", headers=HMGR, json={
    "name": "恒信达科技有限公司", "category": "供应商",
    "file_tokens": [tok_cp1, tok_cp2],
})
check("create counterparty with bound files", r.status_code == 200, jr(r))
CP = data(r)["id"]
r = client.get(f"/api/counterparties/{CP}/files", headers=HMGR)
items = data(r)["items"]
check("two files bound on create", len(items) == 2, items)
check("renamed staged file persisted with remark",
      any(i["original_name"] == "恒信营业执照2026.pdf" and i["remark"] == "主体资质" for i in items), items)
check("second staged file persisted",
      any(i["original_name"] == "开户许可.pdf" for i in items), items)
check("discarded token not bound",
      not any(i["original_name"] == "作废文件.pdf" for i in items), items)


print("\n[F] Counterparty edit: rename / delete existing + upload new")
r = client.get(f"/api/counterparties/{CP}", headers=HMGR)
existing = data(r)["counterparty"]["files"]
check("counterparty detail includes files", len(existing) == 2, existing)
f_keep = next(i for i in existing if i["original_name"] == "恒信营业执照2026.pdf")
f_del = next(i for i in existing if i["original_name"] == "开户许可.pdf")

r = stage("授权委托书.pdf", "counterparty", headers=HMGR, remark="新增资质")
check("stage new file for edit", r.status_code == 200, jr(r))
tok_new = data(r)["token"]
r = client.patch(f"/api/uploads/staged/{tok_new}", headers=HMGR, json={"name": "2026授权委托书"})
check("rename new staged file", r.status_code == 200 and data(r)["name"] == "2026授权委托书.pdf", jr(r))

r = client.put(f"/api/counterparties/{CP}", headers=HMGR, json={
    "name": "恒信达科技有限公司", "category": "供应商",
    "delete_file_ids": [f_del["id"]],
    "rename_files": {str(f_keep["id"]): "恒信营业执照最新版"},
    "file_tokens": [tok_new],
})
check("edit counterparty with file changes", r.status_code == 200, jr(r))
r = client.get(f"/api/counterparties/{CP}/files", headers=HMGR)
items = data(r)["items"]
check("deleted existing file hidden", len(items) == 2, items)
check("existing file renamed", any(i["original_name"] == "恒信营业执照最新版.pdf" for i in items), items)
check("new file bound", any(i["original_name"] == "2026授权委托书.pdf" and i["remark"] == "新增资质" for i in items), items)

with conn() as c:
    deleted_row = c.execute("SELECT deleted_at FROM counterparty_file WHERE id = ?", (f_del["id"],)).fetchone()
check("deleted existing row soft-deleted", deleted_row and deleted_row["deleted_at"] is not None)

r = client.put(f"/api/counterparties/{CP}", headers=HMGR, json={
    "name": "恒信达科技有限公司",
    "rename_files": {str(f_keep["id"]): "非法/文件名"},
})
check("invalid rename rolls back whole save", r.status_code == 422, jr(r))
r = client.get(f"/api/counterparties/{CP}/files", headers=HMGR)
check("no partial rename after failure",
      any(i["original_name"] == "恒信营业执照最新版.pdf" for i in data(r)["items"]))

print("\n[G] Cross-resource token protection")
r = stage("错误类别.pdf", "sealed_scan", headers=HMGR)
tok_wrong = data(r)["token"]
r = client.post("/api/counterparties", headers=HMGR, json={
    "name": "错误类别测试公司", "file_tokens": [tok_wrong],
})
check("contract staged token rejected for counterparty", r.status_code == 422, jr(r))

print(f"\n===== RESULT: {len(PASS)} passed, {len(FAIL)} failed =====")
if FAIL:
    for name, detail in FAIL:
        print(f"  FAILED: {name} :: {detail}")
    sys.exit(1)
