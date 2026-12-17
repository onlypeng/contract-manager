"""Temporary end-to-end smoke test using an isolated database.

Run:  python _e2e_test.py
Deletes its own temp DB/uploads on exit. Does NOT touch data/app.db.
"""
import io
import json
import os
import shutil
import sys
import tempfile

TMP = tempfile.mkdtemp(prefix="cm-e2e-")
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
    if cond:
        PASS.append(name)
        print(f"  [PASS] {name}")
    else:
        FAIL.append((name, detail))
        print(f"  [FAIL] {name} :: {detail}")


def jresp(resp):
    try:
        return json.loads(resp.data)
    except Exception:
        return {"_raw": resp.data[:200].decode("utf-8", "replace")}


def auth(token):
    return {"Authorization": f"Bearer {token}"}


print("=" * 70)
print("CONTRACT MANAGER — END TO END TEST")
print(f"temp dir: {TMP}")
print("=" * 70)

# ---------------------------------------------------------------- 1. auth
print("\n[1] Authentication & bootstrap")
r = client.get("/api/meta/bootstrap")
check("bootstrap requires auth", r.status_code == 401, str(r.status_code))

r = client.post("/api/auth/login", json={"username": "admin", "password": "Admin@123"})
data = jresp(r)
check("login 200", r.status_code == 200, str(r.status_code))
token = data.get("data", {}).get("token", "")
check("JWT returned", bool(token), str(data)[:200])
H = auth(token)

r = client.get("/api/meta/bootstrap", headers=H)
boot = jresp(r).get("data", {})
check("bootstrap 200", r.status_code == 200, str(r.status_code))
check("only admin seeded", len(boot.get("users", [])) == 1,
      f"users={len(boot.get('users', []))}")

# ---------------------------------------------------------------- 2. fixed vars
print("\n[2] Fixed variables / system vars")
r = client.get("/api/templates/system-vars", headers=H)
sv = jresp(r).get("data", {})
items = sv.get("items", [])
check("system-vars 200", r.status_code == 200, str(r.status_code))
check("fixed variables present", len(items) >= 20, f"count={len(items)}")
check("company info in response", "company" in sv, str(list(sv.keys())))
names = {i.get("name") for i in items}
for expected in ("本公司名称", "相对方名称", "合同编号", "签订日期"):
    check(f"var exists: {expected}", expected in names, str(sorted(names))[:300])

# ---------------------------------------------------------------- 3. pdf engine
print("\n[3] PDF engine status")
r = client.get("/api/templates/pdf-engine", headers=H)
eng = jresp(r).get("data", {})
check("pdf-engine 200", r.status_code == 200, str(r.status_code))
check("active engine reported", bool(eng.get("active")), str(eng))
check("fallback=builtin", eng.get("fallback") == "builtin", str(eng.get("fallback")))

# ---------------------------------------------------------------- 4. company
print("\n[4] Company settings")
r = client.get("/api/settings/company", headers=H)
check("company GET 200", r.status_code == 200, str(r.status_code))
r = client.put("/api/settings/company", headers=H, json={
    "company_name": "测试甲方有限公司",
    "company_credit_code": "91310000TEST0000001",
    "company_legal_person": "张三",
    "company_bank_name": "中国银行上海分行",
    "company_bank_account": "1234567890123456",
    "company_address": "上海市浦东新区测试路1号",
})
check("company PUT 200", r.status_code == 200, jresp(r).get("message", str(r.status_code)))
r = client.get("/api/settings/company", headers=H)
co = jresp(r).get("data", {}).get("company", {})
check("company persisted", co.get("company_name") == "测试甲方有限公司", str(co.get("company_name")))

# ---------------------------------------------------------------- 5. counterparty
print("\n[5] Counterparty CRUD")
r = client.post("/api/counterparties", headers=H, json={
    "name": "测试乙方科技有限公司",
    "tax_no": "91310000TEST0000002",
    "bank_name": "工商银行北京分行",
    "bank_account": "6543210987654321",
    "contact_person": "王五", "contact_phone": "13800000000",
})
cp = jresp(r)
check("counterparty create 200/201", r.status_code in (200, 201),
      f"{r.status_code} {str(cp)[:200]}")
r = client.get("/api/counterparties", headers=H)
cps = jresp(r).get("data", {}).get("items", [])
check("counterparty listed", any(c.get("name") == "测试乙方科技有限公司" for c in cps),
      str([c.get("name") for c in cps]))

# ---------------------------------------------------------------- 6. template upload
print("\n[6] Template upload / field discovery / fill")
from app.sample_template import build_sample_docx
doc = build_sample_docx()
check("sample DOCX generated", len(doc) > 1000, f"bytes={len(doc)}")

r = client.post(
    "/api/templates",
    headers=H,
    data={
        "name": "E2E测试模板",
        "contract_type": "服务协议",
        "file": (io.BytesIO(doc), "test_template.docx",
                 "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    },
    content_type="multipart/form-data",
)
up = jresp(r)
check("template upload 200/201", r.status_code in (200, 201),
      f"{r.status_code} {str(up)[:300]}")
tid = up.get("data", {}).get("id") if isinstance(up.get("data"), dict) else None
check("template id returned", bool(tid), str(up)[:300])

if tid:
    r = client.get(f"/api/templates/{tid}/fields", headers=H)
    fields = jresp(r).get("data", {})
    check("fields discovered", r.status_code == 200 and fields.get("fillable"),
          f"{r.status_code} {json.dumps(fields, ensure_ascii=False)[:300]}")
    fnames = {f["name"] for f in fields.get("items", [])}
    check("placeholders recognized", "合作内容" in fnames and "本公司名称" in fnames,
          str(sorted(fnames)))
    check("system var flagged auto",
          any(f.get("name") == "本公司名称" and f.get("auto") for f in fields.get("items", [])),
          json.dumps(fields.get("items", [])[:5], ensure_ascii=False))
    table_fields = [f for f in fields.get("items", []) if f.get("kind") == "table"]
    check("dynamic table discovered",
          any(f.get("name") == "服务明细" and "服务内容" in f.get("columns", [])
              for f in table_fields),
          json.dumps(table_fields, ensure_ascii=False))
    check("table columns hidden from scalar fields",
          not any(f["name"] in ("列:服务内容", "表格:服务明细") for f in fields.get("items", [])),
          str([f["name"] for f in fields.get("items", [])]))

    r = client.put(f"/api/templates/{tid}/required-fields", headers=H,
                   json={"fields": ["合作内容"]})
    check("required-fields set", r.status_code == 200, jresp(r).get("message", str(r.status_code)))

    table_rows = [
        {"服务内容": "现场部署", "数量": "2", "单价": "1000", "小计": "2000"},
        {"服务内容": "使用培训", "数量": "1", "单价": "500", "小计": "500"},
    ]
    fill_payload = {
        "values": {"合作内容": "提供技术咨询服务", "本公司名称": "测试甲方有限公司",
                   "服务明细": table_rows},
        "contract": {"counterparty": "测试乙方科技有限公司", "title": "E2E技术服务合同",
                     "contract_no": "HT-TEST-001", "signed_date": "2026-01-02",
                     "amount": "100000.00"},
    }
    r = client.post(f"/api/templates/{tid}/render", headers=H, json=fill_payload)
    rend = jresp(r).get("data", {})
    html = rend.get("html", "")
    check("render HTML 200", r.status_code == 200, str(r.status_code))
    check("typed value substituted in HTML", "提供技术咨询服务" in html, html[:300])

    r = client.post(f"/api/templates/{tid}/render/docx", headers=H, json=fill_payload)
    check("render DOCX 200", r.status_code == 200, str(r.status_code))
    check("DOCX bytes valid", r.data[:2] == b"PK", str(r.data[:20]))
    import zipfile
    with zipfile.ZipFile(io.BytesIO(r.data)) as archive:
        filled_xml = archive.read("word/document.xml").decode("utf-8")
    check("table rows expanded in DOCX",
          "现场部署" in filled_xml and "使用培训" in filled_xml
          and filled_xml.count("<w:tr>") >= 3,
          f"rows={filled_xml.count('<w:tr>')}")
    check("table markers removed in DOCX",
          "表格:服务明细" not in filled_xml.split("<w:tbl>")[-1].split("</w:tbl>")[0],
          "marker left in table")

    # Preview PDF — same renderer as archived body, inline (not attachment).
    r = client.post(f"/api/templates/{tid}/render/pdf", headers=H, json=fill_payload)
    check("render preview PDF 200", r.status_code == 200,
          f"{r.status_code} {jresp(r).get('error', str(r.data[:80]))}")
    check("preview PDF magic bytes", r.data[:4] == b"%PDF", str(r.data[:20]))
    check("preview PDF inline (no attachment)",
          "attachment" not in r.headers.get("Content-Disposition", ""),
          r.headers.get("Content-Disposition", ""))
    try:
        from pypdf import PdfReader
        ptxt = "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(r.data)).pages)
        check("preview PDF contains filled value", "提供技术咨询服务" in ptxt, ptxt[:200])
        check("preview PDF contains resolved company", "测试甲方有限公司" in ptxt, ptxt[:200])
    except Exception as e:
        check("preview PDF text extractable", False, str(e))

    # Fidelity: embedded real font keeps ASCII proportional and file small.
    from app import pdf_render_embedded as embedded
    if embedded.available():
        check("preview embeds a real CJK font (SimSun/Noto/SimHei)",
              any(tag in r.data for tag in (b"SimSun", b"NotoSans", b"NotoSerif",
                                            b"SimHei", b"MicrosoftYaHei", b"YaHei")),
              "font name not found in PDF")
        check("preview PDF subset is compact (<2MB)", len(r.data) < 2_000_000,
              f"bytes={len(r.data)}")
    # pypdf extracts proportional ASCII as contiguous text (legacy CID font
    # emitted full-width glyphs that could not be extracted as one token).
    check("preview ASCII digits contiguous (proportional font)",
          "HT-TEST-001" in ptxt or "2026-01-02" in ptxt, ptxt[:300])

    r = client.post("/api/templates/99999/render/pdf", headers=H, json=fill_payload)
    check("preview PDF missing template 404", r.status_code == 404, str(r.status_code))

# ---------------------------------------------------------------- 7. contract create + body PDF
print("\n[7] Contract creation with template + body PDF")
payload = {
    "title": "E2E技术服务合同",
    "contract_type": "服务协议",
    "counterparty": "测试乙方科技有限公司",
    "amount": "100000.00",
    "currency": "CNY",
    "start_date": "2026-01-01",
    "signed_date": "2026-01-02",
    "end_date": "2026-12-31",
    "department": "管理层",
    "remark": "端到端测试合同",
    "template_id": tid,
    "template_values": {"合作内容": "提供技术咨询服务", "服务明细": table_rows},
}
r = client.post("/api/contracts", headers=H, json=payload)
cr = jresp(r)
check("contract create 200/201", r.status_code in (200, 201),
      f"{r.status_code} {json.dumps(cr, ensure_ascii=False)[:400]}")
cid = cr.get("data", {}).get("id")
body_fid = cr.get("data", {}).get("body_file_id")
check("contract id returned", bool(cid), str(cr)[:300])
check("body PDF generated (body_file_id)", bool(body_fid), str(cr.get("data")))

if cid:
    r = client.get(f"/api/contracts/{cid}", headers=H)
    det = jresp(r).get("data", {})
    check("contract detail 200", r.status_code == 200, str(r.status_code))
    tv = det.get("template_values") or {}
    if isinstance(tv, str):
        try:
            tv = json.loads(tv)
        except Exception:
            tv = {}
    check("fixed var 本公司名称 auto-resolved", tv.get("本公司名称") == "测试甲方有限公司",
          json.dumps(tv, ensure_ascii=False)[:300])
    check("fixed var 相对方名称 auto-resolved", tv.get("相对方名称") == "测试乙方科技有限公司",
          json.dumps(tv, ensure_ascii=False)[:300])
    check("typed value retained", tv.get("合作内容") == "提供技术咨询服务",
          json.dumps(tv, ensure_ascii=False)[:300])
    check("table rows retained as JSON",
          isinstance(tv.get("服务明细"), list)
          and tv["服务明细"][0].get("服务内容") == "现场部署",
          json.dumps(tv.get("服务明细"), ensure_ascii=False)[:300])
    check("body file listed in detail",
          any(f.get("id") == body_fid for f in det.get("files", [])),
          str([f.get("id") for f in det.get("files", [])]))

    if body_fid:
        r = client.get(f"/api/contracts/{cid}/files/{body_fid}", headers=H)
        check("body PDF download 200", r.status_code == 200, str(r.status_code))
        check("body PDF magic bytes", r.data[:4] == b"%PDF", str(r.data[:20]))

    # Body version history API
    r = client.get(f"/api/contracts/{cid}/body-versions", headers=H)
    bv = jresp(r).get("data", {})
    check("body-versions 200", r.status_code == 200, str(r.status_code))
    check("body draft listed as version", any(
        i.get("id") == body_fid for i in bv.get("items", [])),
        str(bv.get("items", []))[:200])
    r = client.get(f"/api/contracts/{cid}/body-versions/{body_fid}/view", headers=H)
    check("body version inline view 200", r.status_code == 200 and r.data[:4] == b"%PDF",
          str(r.status_code))

# ---------------------------------------------------------------- 7b. full-text search
print("\n[7b] Full-text keyword search")
def search_ids(kw):
    r = client.get("/api/contracts", headers=H, query_string={"keyword": kw})
    data = jresp(r).get("data", {})
    return {row["id"] for row in data.get("items", [])}

if cid:
    check("search by title", cid in search_ids("E2E技术服务合同"),
          str(sorted(search_ids("E2E技术服务合同"))))
    # '现场部署' only exists in template_values (table body), not in any column.
    check("search matches filled body", cid in search_ids("现场部署"),
          str(sorted(search_ids("现场部署"))))
    # '端到端测试合同' is the remark, 7 chars -> FTS path.
    check("search matches remark", cid in search_ids("端到端测试合同"))
    # Two-char keyword exercises the LIKE fallback (trigram needs >=3 chars).
    check("short keyword fallback", cid in search_ids("E2E"))

# ---------------------------------------------------------------- 8. required field validation
print("\n[8] Required-field validation")
if tid:
    bad = dict(payload)
    bad["title"] = "缺必填字段测试"
    bad["template_values"] = {}
    r = client.post("/api/contracts", headers=H, json=bad)
    check("missing required field rejected", r.status_code == 422,
          f"{r.status_code} {json.dumps(jresp(r), ensure_ascii=False)[:300]}")

# ---------------------------------------------------------------- 9. sample downloads
print("\n[9] Sample template downloads")
r = client.get("/api/templates/sample/download", headers=H)
check("sample DOCX download", r.status_code == 200 and r.data[:2] == b"PK",
      f"{r.status_code} {str(r.data[:10])}")
r = client.get("/api/templates/sample/pdf/download", headers=H)
check("sample PDF download", r.status_code == 200 and r.data[:4] == b"%PDF",
      f"{r.status_code} {str(r.data[:10])}")

# ---------------------------------------------------------------- 10. dashboard / export
print("\n[10] Dashboard / group summary / export")
r = client.get("/api/dashboard", headers=H)
check("dashboard 200", r.status_code == 200, str(r.status_code))
r = client.get("/api/dashboard/stats", headers=H)
check("dashboard/stats 200", r.status_code == 200, str(r.status_code))
r = client.get("/api/contracts/group-summary", headers=H)
check("group-summary 200", r.status_code == 200, str(r.status_code))
r = client.get("/api/contracts/export", headers=H)
check("contract export 200", r.status_code == 200, str(r.status_code))
check("export is xlsx", r.data[:2] == b"PK", str(r.data[:10]))

# ---------------------------------------------------------------- summary
print("\n" + "=" * 70)
print(f"RESULT: {len(PASS)} passed, {len(FAIL)} failed")
if FAIL:
    print("\nFAILURES:")
    for name, detail in FAIL:
        print(f"  - {name}: {detail[:300]}")
print("=" * 70)

shutil.rmtree(TMP, ignore_errors=True)
sys.exit(1 if FAIL else 0)
