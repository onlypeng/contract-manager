"""E2E: counterparty qualification attachments (upload / rename / permission)."""
import io
import json
import os
import sqlite3
import sys
import tempfile
from urllib.parse import unquote

TMP = tempfile.mkdtemp(prefix="cm-e2e-cp-files-")
os.environ["DATABASE_PATH"] = os.path.join(TMP, "test.db")
os.environ["UPLOAD_FOLDER"] = os.path.join(TMP, "uploads")
os.environ["SCHEDULER_ENABLED"] = "0"
os.environ["SEED_AUTO"] = "1"
os.environ["ADMIN_PASSWORD"] = "Admin@123"

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from app import create_app  # noqa: E402

app = create_app()
app.config["TESTING"] = True
client = app.test_client()

PASS, FAIL = [], []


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
    token = (jr(r).get("data") or {}).get("token")
    return {"Authorization": "Bearer " + token} if token else None


H = login("admin", "Admin@123")
check("admin login", H is not None)


def pdf(name="营业执照.pdf", content=b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF\n"):
    return (io.BytesIO(content), name)


def txt(name="资质说明.txt", content=b"qualification note\n"):
    return (io.BytesIO(content), name)


def upload(cp_id, files, headers=None, remark=None):
    form = {"file": files}
    if remark is not None:
        form["remark"] = remark
    return client.post(
        f"/api/counterparties/{cp_id}/files",
        data=form, headers=headers or H, content_type="multipart/form-data",
    )


def rows(cp_id, headers=None):
    return client.get(f"/api/counterparties/{cp_id}/files", headers=headers or H)


def conn():
    c = sqlite3.connect(os.environ["DATABASE_PATH"])
    c.row_factory = sqlite3.Row
    return c


print("\n[A] Create counterparties and role-scoped users")
r1 = client.post("/api/counterparties", headers=H,
                 json={"name": "华源环保科技有限公司", "category": "供应商"})
r2 = client.post("/api/counterparties", headers=H,
                 json={"name": "星海物业服务有限公司", "category": "客户"})
check("counterparty A created", r1.status_code == 200, jr(r1))
check("counterparty B created", r2.status_code == 200, jr(r2))
CP_A, CP_B = data(r1)["id"], data(r2)["id"]

client.post("/api/admin/roles", headers=H,
            json={"role": "cp_reader", "name": "相对方只读",
                  "permissions": ["counterparty:read"]})
client.post("/api/admin/roles", headers=H,
            json={"role": "cp_manager", "name": "相对方维护",
                  "permissions": ["counterparty:manage"]})
client.post("/api/admin/users", headers=H,
            json={"username": "cp_read_user", "display_name": "只读员",
                  "password": "Pass@123", "roles": ["cp_reader"]})
client.post("/api/admin/users", headers=H,
            json={"username": "cp_mgr_user", "display_name": "维护员",
                  "password": "Pass@123", "roles": ["cp_manager"]})
client.post("/api/admin/users", headers=H,
            json={"username": "cp_no_user", "display_name": "无关人员",
                  "password": "Pass@123", "roles": ["viewer"]})
H_READ = login("cp_read_user")
H_MGR = login("cp_mgr_user")
H_NONE = login("cp_no_user")
check("reader login", H_READ is not None)
check("manager login", H_MGR is not None)
check("unrelated login", H_NONE is not None)

print("\n[B] Upload batch and list")
r = upload(CP_A, [pdf(), txt()], remark="资质文件")
check("batch upload 200", r.status_code == 200, jr(r))
items = data(r).get("items") or []
check("two files returned", len(items) == 2, items)
check("remark persisted", all(item["remark"] == "资质文件" for item in items))
check("uploader name returned", all(item.get("uploader_name") == "系统管理员" for item in items))
check("mime type pdf", any(i["original_name"] == "营业执照.pdf" and i["mime_type"] == "application/pdf" for i in items))
check("mime type txt", any(i["original_name"] == "资质说明.txt" and "text/plain" in (i["mime_type"] or "") for i in items))
F_PDF = next(i["id"] for i in items if i["original_name"] == "营业执照.pdf")
F_TXT = next(i["id"] for i in items if i["original_name"] == "资质说明.txt")

r = rows(CP_A)
check("list 200", r.status_code == 200, jr(r))
check("list contains both", len(data(r)["items"]) == 2, data(r))
check("list can_manage for admin", data(r)["can_manage"] is True)
r = client.get("/api/counterparties?keyword=华源", headers=H)
check("counterparty list exposes file_count", any(i["id"] == CP_A and i["file_count"] == 2 for i in data(r)["items"]), data(r))
with conn() as c:
    stored = c.execute("SELECT stored_path, file_hash FROM counterparty_file WHERE id = ?", (F_PDF,)).fetchone()
check("stored under counterparty folder", stored["stored_path"].startswith(f"counterparty_{CP_A}/"), stored["stored_path"])
check("sha256 recorded", len(stored["file_hash"] or "") == 64)

print("\n[C] Rename display name without touching physical file")
r = client.patch(f"/api/counterparties/{CP_A}/files/{F_PDF}", headers=H,
                 json={"name": "华源环保营业执照2026"})
check("rename 200", r.status_code == 200, jr(r))
check("extension preserved", data(r)["original_name"] == "华源环保营业执照2026.pdf", data(r))
with conn() as c:
    after = c.execute("SELECT stored_path, file_hash FROM counterparty_file WHERE id = ?", (F_PDF,)).fetchone()
check("physical path unchanged", after["stored_path"] == stored["stored_path"])
check("file hash unchanged", after["file_hash"] == stored["file_hash"])

r = client.patch(f"/api/counterparties/{CP_A}/files/{F_PDF}", headers=H,
                 json={"original_name": "华源环保营业执照2026.pdf"})
check("idempotent full-name rename", r.status_code == 200 and data(r)["original_name"] == "华源环保营业执照2026.pdf", jr(r))

r = client.patch(f"/api/counterparties/{CP_A}/files/{F_PDF}", headers=H,
                 json={"name": "营业执照.exe"})
check("extension cannot be spoofed", r.status_code == 200 and data(r)["original_name"] == "营业执照.exe.pdf", jr(r))

for bad in ("", "   ", "营业/执照", "营业:执照", "营业执照*", "..", "x" * 130):
    rb = client.patch(f"/api/counterparties/{CP_A}/files/{F_PDF}", headers=H, json={"name": bad})
    check(f"reject bad name {bad[:18]!r}", rb.status_code == 422, jr(rb))

r = client.get(f"/api/counterparties/{CP_A}/files/{F_PDF}", headers=H)
check("download after rename uses new name",
      r.status_code == 200 and "营业执照.exe.pdf" in unquote(r.headers.get("Content-Disposition", "")),
      r.headers.get("Content-Disposition"))
check("download content matches", r.data.startswith(b"%PDF"), r.data[:20])

print("\n[D] Preview and download permissions")
r = client.get(f"/api/counterparties/{CP_A}/files/{F_TXT}/view", headers=H)
check("txt inline preview 200", r.status_code == 200, jr(r))
check("txt inline content", b"qualification note" in r.data)
r = client.get(f"/api/counterparties/{CP_A}/files/{F_PDF}/view", headers=H)
check("pdf inline preview 200", r.status_code == 200 and r.data.startswith(b"%PDF"), r.status_code)

check("reader can list", rows(CP_A, H_READ).status_code == 200)
check("reader can download", client.get(f"/api/counterparties/{CP_A}/files/{F_TXT}", headers=H_READ).status_code == 200)
check("reader can preview", client.get(f"/api/counterparties/{CP_A}/files/{F_TXT}/view", headers=H_READ).status_code == 200)
check("reader cannot upload", upload(CP_A, [txt("x.txt")], headers=H_READ).status_code == 403)
check("reader cannot rename", client.patch(f"/api/counterparties/{CP_A}/files/{F_TXT}", headers=H_READ, json={"name": "x"}).status_code == 403)
check("reader cannot delete", client.delete(f"/api/counterparties/{CP_A}/files/{F_TXT}", headers=H_READ).status_code == 403)
check("unrelated cannot list", rows(CP_A, H_NONE).status_code == 403)
check("unrelated cannot download", client.get(f"/api/counterparties/{CP_A}/files/{F_TXT}", headers=H_NONE).status_code == 403)
r_up_b = upload(CP_B, [txt("授权书.txt")], headers=H_MGR)
check("manager can upload", r_up_b.status_code == 200, jr(r_up_b))
F_B = (data(r_up_b).get("items") or [{}])[0].get("id")
r_ren_b = client.patch(f"/api/counterparties/{CP_B}/files/{F_B}", headers=H_MGR,
                       json={"name": "授权书2026"})
check("manager can rename", r_ren_b.status_code == 200
      and data(r_ren_b)["original_name"] == "授权书2026.txt", jr(r_ren_b))

print("\n[E] Upload validation")
check("reject unsupported ext", upload(CP_A, [(io.BytesIO(b"MZ\x90\x00"), "木马.exe")]).status_code == 422)
check("reject mismatched magic", upload(CP_A, [pdf(content=b"not a pdf")]).status_code == 422)
check("reject empty file", upload(CP_A, [pdf(content=b"")]).status_code == 422)
check("reject no file", upload(CP_A, []).status_code == 422)
check("invalid uploads left no rows", len(data(rows(CP_A))["items"]) == 2)

print("\n[F] Delete and cascade")
r = client.delete(f"/api/counterparties/{CP_A}/files/{F_TXT}", headers=H)
check("soft delete 200", r.status_code == 200, jr(r))
check("list now has 1", len(data(rows(CP_A))["items"]) == 1)
check("deleted file download 404", client.get(f"/api/counterparties/{CP_A}/files/{F_TXT}", headers=H).status_code == 404)
r = client.delete(f"/api/counterparties/{CP_A}", headers=H, json={})
check("counterparty delete 200", r.status_code == 200, jr(r))
with conn() as c:
    remain = c.execute("SELECT COUNT(*) FROM counterparty_file WHERE counterparty_id = ?", (CP_A,)).fetchone()[0]
check("cascade removed attachment rows", remain == 0, remain)
check("other party attachments untouched", len(data(rows(CP_B))["items"]) == 1)

print(f"\nRESULT: {len(PASS)} passed, {len(FAIL)} failed")
if FAIL:
    print("FAILED:", FAIL)
    sys.exit(1)
