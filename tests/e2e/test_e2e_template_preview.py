"""Template preview E2E: template management preview endpoint (with and without office engine)."""
import io
import json
import os
import tempfile

TMP = tempfile.mkdtemp(prefix="cm-e2e-tplprev-")
os.environ["DATABASE_PATH"] = os.path.join(TMP, "test.db")
os.environ["UPLOAD_FOLDER"] = os.path.join(TMP, "uploads")
os.environ["SCHEDULER_ENABLED"] = "0"
os.environ["SEED_AUTO"] = "1"
os.environ["ADMIN_PASSWORD"] = "Admin@123"
# Force the built-in PDF writer so the offline fallback path is exercised even
# when the test machine has WPS / LibreOffice installed.
os.environ["PDF_CONVERTER"] = "builtin"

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


def login(username, password):
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    return {"Authorization": "Bearer " + jr(r)["data"]["token"]}


H = login("admin", "Admin@123")

print("=" * 70)
print("TEMPLATE PREVIEW E2E TEST")
print("=" * 70)

# ---------------------------------------------------------------- upload DOCX template
print("\n[A] DOCX template source preview (built-in fallback)")
from app.sample_template import build_sample_docx  # noqa: E402

r = client.post(
    "/api/templates", headers=H,
    data={
        "name": "预览测试模板", "contract_type": "服务协议",
        "file": (io.BytesIO(build_sample_docx()), "preview.docx",
                 "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    },
    content_type="multipart/form-data",
)
body = jr(r)
check("upload DOCX template 200/201", r.status_code in (200, 201),
      f"{r.status_code} {str(body)[:200]}")
tid = (body.get("data") or {}).get("id")
check("template id returned", bool(tid), str(body)[:200])

r = client.post(f"/api/templates/{tid}/preview-source/pdf", headers=H, json={})
check("preview-source/pdf 200", r.status_code == 200,
      f"{r.status_code} {r.data[:120]!r}")
check("preview returns PDF content-type",
      r.headers.get("Content-Type", "").startswith("application/pdf"),
      r.headers.get("Content-Type", ""))
data = r.data
check("preview body starts with %PDF", data[:5] == b"%PDF-", str(data[:20]))
check("preview PDF has meaningful size", len(data) > 1000, f"bytes={len(data)}")

# Extracted text should contain template content and keep placeholders.
try:
    import pymupdf
    doc = pymupdf.open(stream=data, filetype="pdf")
    text = "".join(page.get_text() for page in doc)
    doc.close()
    check("preview PDF text contains template content",
          "合同" in text and "合同编号" in text, text[:200].replace("\n", " | "))
    check("preview PDF keeps placeholder markers",
          "{{合同编号}}" in text or "}}" in text, text[:200].replace("\n", " | "))
except Exception as exc:  # pymupdf missing -> skip text assertion but flag
    check("preview PDF extractable", False, f"{type(exc).__name__}: {exc}")

# ---------------------------------------------------------------- PDF template passthrough
print("\n[B] PDF template preview returns the original file unchanged")
from app.sample_template_pdf import build_sample_pdf  # noqa: E402

pdf_bytes = build_sample_pdf()
r = client.post(
    "/api/templates", headers=H,
    data={
        "name": "PDF预览模板", "contract_type": "服务协议",
        "file": (io.BytesIO(pdf_bytes), "sample.pdf", "application/pdf"),
    },
    content_type="multipart/form-data",
)
body = jr(r)
pdf_tid = (body.get("data") or {}).get("id")
check("upload PDF template 200/201", r.status_code in (200, 201), f"{r.status_code}")
r = client.post(f"/api/templates/{pdf_tid}/preview-source/pdf", headers=H, json={})
check("PDF template preview 200", r.status_code == 200, str(r.status_code))
check("PDF template preview bytes unchanged", r.data == pdf_bytes,
      f"{len(r.data)} vs {len(pdf_bytes)}")

# ---------------------------------------------------------------- errors
print("\n[C] Error handling")
r = client.post("/api/templates/999999/preview-source/pdf", headers=H, json={})
check("unknown template preview 404", r.status_code == 404, str(r.status_code))
r = client.post("/api/templates/999999/preview-source/pdf", json={})
check("unauthenticated preview 401", r.status_code == 401, str(r.status_code))
r = client.post(f"/api/templates/{tid}/preview-source/pdf", headers=H, data="not-json",
                content_type="application/json")
check("empty/invalid body still previews 200", r.status_code == 200, str(r.status_code))

# ---------------------------------------------------------------- list endpoint includes templates
r = client.get("/api/templates", headers=H)
items = (jr(r).get("data") or {}).get("items") or []
check("template list includes uploaded preview templates",
      any(t["id"] == tid for t in items) and any(t["id"] == pdf_tid for t in items),
      str([t.get("id") for t in items]))

print("\n" + "=" * 70)
print(f"RESULT: {len(PASS)} passed, {len(FAIL)} failed")
if FAIL:
    for name in FAIL:
        print("  FAILED:", name)
print("=" * 70)
raise SystemExit(1 if FAIL else 0)
