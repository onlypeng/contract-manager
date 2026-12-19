"""E2E: online file preview + group/tag reference sync information."""
import io
import json
import os
import tempfile
import zipfile

TMP = tempfile.mkdtemp(prefix="cm-e2e-file-refs-")
os.environ["DATABASE_PATH"] = os.path.join(TMP, "test.db")
os.environ["UPLOAD_FOLDER"] = os.path.join(TMP, "uploads")
os.environ["SCHEDULER_ENABLED"] = "0"
os.environ["SEED_AUTO"] = "1"
os.environ["ADMIN_PASSWORD"] = "Admin@123"
os.environ["PDF_CONVERTER"] = "builtin"

import sys  # noqa: E402
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))  # noqa: E402

from openpyxl import Workbook  # noqa: E402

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


def make_docx_bytes(text="在线预览测试段落"):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/word/document.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
            "</Types>",
        )
        zf.writestr(
            "word/document.xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            f"<w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p>"
            "<w:tbl><w:tr><w:tc><w:p><w:r><w:t>单元格A</w:t></w:r></w:p></w:tc>"
            "<w:tc><w:p><w:r><w:t>单元格B</w:t></w:r></w:p></w:tc></w:tr></w:tbl>"
            "</w:body></w:document>",
        )
    return buf.getvalue()


def make_xlsx_bytes():
    buf = io.BytesIO()
    wb = Workbook()
    ws = wb.active
    ws.title = "费用表"
    ws.append(["项目", "单价"])
    ws.append(["污泥", 800])
    wb.save(buf)
    return buf.getvalue()


def make_zip_bytes():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("readme.txt", "hello")
    return buf.getvalue()


PDF = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF\n"
PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01"
    b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)

r = client.post("/api/auth/login", json={"username": "admin", "password": "Admin@123"})
H = {"Authorization": "Bearer " + (jr(r).get("data") or {}).get("token", "")}
check("admin login", len(H["Authorization"]) > 20)

# ---- create a contract for uploads / references ---------------------------
r = client.post("/api/contracts", headers=H, json={
    "title": "文件预览与引用同步测试合同",
    "contract_type": "服务协议",
    "counterparty": "预览测试相对方",
    "amount": 1000,
    "currency": "CNY",
    "start_date": "2026-01-01",
    "end_date": "2026-12-31",
})
cid = (jr(r).get("data") or {}).get("id")
check("create test contract", r.status_code == 200 and bool(cid))
check("no token view -> 401",
      client.get(f"/api/contracts/{cid}/files/1/view").status_code == 401)

# ---- upload different formats and view inline ------------------------------
uploads = [
    ("pdf", "合同扫描件.pdf", PDF, "application/pdf", b"%PDF", b"inline"),
    ("png", "现场照片.png", PNG, "image/png", b"\x89PNG", b"inline"),
    ("txt", "说明.txt", "这是一段在线预览文本".encode("utf-8"),
     "text/plain", "在线预览".encode("utf-8"), b"inline"),
    ("docx", "补充协议.docx", make_docx_bytes(), "text/html",
     "在线预览测试段落".encode("utf-8"), b"inline"),
    ("xlsx", "费用表.xlsx", make_xlsx_bytes(), "text/html",
     "污泥".encode("utf-8"), b"inline"),
]
uploaded = {}
for key, filename, content, expect_type, expect_bytes, _disp in uploads:
    r = client.post(
        f"/api/contracts/{cid}/files",
        headers=H,
        data={"file": (io.BytesIO(content), filename), "file_category": "attachment"},
        content_type="multipart/form-data",
    )
    fid = (jr(r).get("data") or {}).get("id")
    check(f"upload {key} attachment", r.status_code == 200 and bool(fid),
          f"{r.status_code} {str(jr(r))[:160]}")
    uploaded[key] = fid

for key, filename, content, expect_type, expect_bytes, _disp in uploads:
    fid = uploaded.get(key)
    if not fid:
        continue
    r = client.get(f"/api/contracts/{cid}/files/{fid}/view", headers=H)
    ctype = (r.headers.get("Content-Type") or "").lower()
    disp = (r.headers.get("Content-Disposition") or "").lower()
    check(
        f"view {key} inline",
        r.status_code == 200
        and "attachment" not in disp
        and ctype.startswith(expect_type)
        and expect_bytes in r.data,
        f"{r.status_code} type={ctype} disp={disp} len={len(r.data)}",
    )

r = client.post(
    f"/api/contracts/{cid}/files",
    headers=H,
    data={"file": (io.BytesIO(make_zip_bytes()), "归档包.zip"), "file_category": "attachment"},
    content_type="multipart/form-data",
)
zip_id = (jr(r).get("data") or {}).get("id")
if zip_id:
    r = client.get(f"/api/contracts/{cid}/files/{zip_id}/view", headers=H)
    check("unsupported zip view -> 422 with hint",
          r.status_code == 422 and "下载" in str(jr(r)), f"{r.status_code} {str(jr(r))[:120]}")
    r = client.get(f"/api/contracts/{cid}/files/{zip_id}", headers=H)
    check("zip still downloadable",
          r.status_code == 200 and "attachment" in (r.headers.get("Content-Disposition") or "").lower())

# ---- group reference info + sync rename ------------------------------------
gname = "引用同步分组A"
r = client.post("/api/groups", headers=H, json={"name": gname, "description": "原始说明"})
gid = (jr(r).get("data") or {}).get("id")
check("create group", r.status_code == 200 and bool(gid))

tname = "引用同步标签A"
r = client.post("/api/tags", headers=H, json={"name": tname, "group_name": gname})
tid = (jr(r).get("data") or {}).get("id")
check("create tag under group", r.status_code == 200 and bool(tid))

r = client.put(f"/api/contracts/{cid}", headers=H, json={
    "title": "文件预览与引用同步测试合同",
    "contract_type": "服务协议",
    "counterparty": "预览测试相对方",
    "amount": 1000,
    "currency": "CNY",
    "start_date": "2026-01-01",
    "end_date": "2026-12-31",
    "group_name": gname,
    "tags": [tname],
})
check("attach group + tag to contract", r.status_code == 200, str(jr(r))[:200])

r = client.get(f"/api/groups/{gid}", headers=H)
gd = jr(r).get("data") or {}
check("group detail returns reference info",
      gd.get("linked") == 1 and gd.get("linked_tags") == 1
      and any(c.get("title") == "文件预览与引用同步测试合同" for c in gd.get("contract_samples", []))
      and any(t.get("name") == tname for t in gd.get("tag_samples", [])),
      str(gd)[:260])

gname2 = "引用同步分组B"
r = client.put(f"/api/groups/{gid}", headers=H, json={
    "name": gname2, "description": "新说明", "is_active": True, "sort_order": 1,
})
res = jr(r).get("data") or {}
check("group rename reports synced contracts + tags",
      r.status_code == 200 and res.get("synced") == 1 and res.get("synced_tags") == 1
      and "1 份合同" in str(jr(r).get("message")) and "1 个标签" in str(jr(r).get("message")),
      f"{r.status_code} {str(jr(r))[:220]}")

detail = jr(client.get(f"/api/contracts/{cid}", headers=H)).get("data") or {}
check("contract group reference updated",
      (detail.get("contract") or {}).get("group_name") == gname2)
tag_row = jr(client.get(f"/api/tags/{tid}", headers=H)).get("data") or {}
check("tag group reference updated",
      (tag_row.get("tag") or {}).get("group_name") == gname2,
      str(tag_row.get("tag"))[:160])
gl = jr(client.get("/api/groups", headers=H)).get("data") or {}
group_row = next((g for g in gl.get("items", []) if g.get("id") == gid), {})
check("group list exposes tag_count", group_row.get("tag_count") == 1, str(group_row)[:160])

# ---- tag reference info + synced rename ------------------------------------
td = jr(client.get(f"/api/tags/{tid}", headers=H)).get("data") or {}
check("tag detail returns linked contract references",
      td.get("linked") == 1
      and any(c.get("title") == "文件预览与引用同步测试合同"
              for c in td.get("linked_contracts", [])),
      str(td)[:220])

r = client.put(f"/api/tags/{tid}", headers=H, json={
    "name": "引用同步标签B", "group_name": gname2, "description": "x",
    "is_active": True, "sort_order": 2, "sync_contracts": False,
})
check("tag rename without sync rejected", r.status_code == 422)

r = client.put(f"/api/tags/{tid}", headers=H, json={
    "name": "引用同步标签B", "group_name": gname2, "description": "x",
    "is_active": True, "sort_order": 2, "sync_contracts": True,
})
res = jr(r).get("data") or {}
check("tag rename reports synced contract references",
      r.status_code == 200 and res.get("synced") == 1
      and "1 份合同" in str(jr(r).get("message")),
      f"{r.status_code} {str(jr(r))[:200]}")
detail = jr(client.get(f"/api/contracts/{cid}", headers=H)).get("data") or {}
check("contract tag reference updated",
      detail.get("tags") == ["引用同步标签B"], str(detail.get("tags")))

# ---- deleting group migrates linked tags as well ---------------------------
r = client.post("/api/groups", headers=H, json={"name": "临时待删分组"})
gid2 = (jr(r).get("data") or {}).get("id")
r = client.post("/api/tags", headers=H, json={"name": "临时待删标签", "group_name": "临时待删分组"})
tid2 = (jr(r).get("data") or {}).get("id")
check("create second group + tag", bool(gid2) and bool(tid2))
r = client.delete(f"/api/groups/{gid2}", headers=H, json={"migrate_to": "__none__"})
td2 = jr(client.get(f"/api/tags/{tid2}", headers=H)).get("data") or {}
check("deleting group clears tag group reference",
      r.status_code == 200 and not (td2.get("tag") or {}).get("group_name"),
      f"{r.status_code} {str(td2.get('tag'))[:160]}")

print("=" * 72)
print(f"RESULT: {len(PASS)} passed, {len(FAIL)} failed")
print("=" * 72)
if FAIL:
    for item in FAIL:
        print("FAIL:", item)
    raise SystemExit(1)
