"""Signed-contract entry & management E2E (isolated DB)."""
import io
import json
import os
import tempfile

TMP = tempfile.mkdtemp(prefix="cm-e2e-signed-")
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

PDF = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF\n"
JPG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"
PNG = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"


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
print("SIGNED CONTRACT ENTRY & MANAGEMENT E2E TEST")
print("=" * 70)

bootstrap = jr(client.get("/api/meta/bootstrap", headers=H))["data"]
type_options = bootstrap.get("dicts", {}).get("contract_type", [])
CTYPE = type_options[0]["value"] if type_options else "服务协议"
print(f"\n[setup] using contract type: {CTYPE}")

with app.app_context():
    from app.db import get_db
    db = get_db()
    if not db.execute("SELECT 1 FROM user WHERE username='sales1'").fetchone():
        dept = db.execute("SELECT id FROM department WHERE name='管理层'").fetchone()
        db.execute(
            """INSERT INTO user (username,password_hash,display_name,role,department,
                                 department_id,is_active,created_at)
               VALUES (?,?,?,?,?,?,1,?)""",
            ("sales1", hash_password("Pass@123"), "业务甲", "business", "管理层",
             dept["id"] if dept else None, "2026-01-01 00:00:00"),
        )
    db.commit()
SALES = login("sales1", "Pass@123")


def make_signed(token=H, scan_files=None, **overrides):
    if scan_files is None:
        scan_files = [(JPG, "signed.jpg")]
    fields = {
        "title": "已签订测试合同",
        "contract_type": CTYPE,
        "counterparty": "已签相对方公司",
        "amount": "36000.00",
        "currency": "CNY",
        "start_date": "2026-03-01",
        "signed_date": "2026-03-05",
        "end_date": "2027-02-28",
        "department": "管理层",
        "signer": "双方授权代表",
        "remark": "纸质合同已归档至档案室 A-12",
    }
    fields.update(overrides)
    data = dict(fields)
    if scan_files:
        data["sealed_scan"] = [(io.BytesIO(blob), filename) for blob, filename in scan_files]
    return client.post(
        "/api/contracts/signed", headers=token, data=data,
        content_type="multipart/form-data",
    )


def detail(cid, token=H):
    return jr(client.get(f"/api/contracts/{cid}", headers=token))["data"]


# ---------------------------------------------------------------- [A] validation
print("\n[A] Validation")
r = make_signed(scan_files=[])
check("missing signed scan rejected 422", r.status_code == 422, str(r.status_code))
check("missing scan error mentions 扫描件/盖章",
      any(("扫描件" in e or "盖章" in e) for e in (jr(r).get("errors") or [])),
      str(jr(r).get("errors")))
r = make_signed(signed_date="")
check("missing signed_date rejected 422", r.status_code == 422,
      str(r.status_code) + " " + str(jr(r).get("errors")))
r = make_signed(scan_files=[(b"not an image", "fake.jpg")])
check("fake magic rejected 422", r.status_code == 422, str(r.status_code))
r = make_signed(scan_files=[(PDF, "ok.pdf")], contract_type="不存在的类型ZZZ")
check("invalid contract type rejected 422", r.status_code == 422, str(r.status_code))
r = make_signed(scan_files=[(PDF, "ok.pdf")], end_date="2026-03-01")
check("date order validated (signed after end)", r.status_code == 422, str(r.status_code))

# ---------------------------------------------------------------- [B] create
print("\n[B] Entry with multi-page scans")
r = make_signed(scan_files=[(JPG, "signed_p1.jpg"), (PNG, "signed_p2.png"), (PDF, "signed_p3.pdf")])
res = jr(r)
check("create signed 200", r.status_code == 200, str(r.status_code) + " " + str(res)[:200])
data = res.get("data") or {}
cid = data.get("id")
check("status signed on create", data.get("status") == "signed", str(data.get("status")))
det = detail(cid)
check("source is signed", det["contract"]["source"] == "signed", str(det["contract"].get("source")))
check("contract status signed", det["contract"]["status"] == "signed", det["contract"]["status"])
check("signed_date stored", det["contract"]["signed_date"] == "2026-03-05",
      str(det["contract"].get("signed_date")))
check("signer stored", det["contract"]["signer"] == "双方授权代表",
      str(det["contract"].get("signer")))
check("start/end stored",
      det["contract"]["start_date"] == "2026-03-01" and det["contract"]["end_date"] == "2027-02-28",
      str((det["contract"].get("start_date"), det["contract"].get("end_date"))))
check("no approval instance created (no approval needed)", det.get("instance") is None,
      str(det.get("instance")))
sealed = [f for f in det["files"] if f["file_category"] == "sealed_scan"]
check("3 scan pages stored", len(sealed) == 3, str(len(sealed)))
check("scan page types main/page2/page3",
      sorted(f["file_type"] for f in sealed) == ["main", "page2", "page3"],
      str(sorted(f["file_type"] for f in sealed)))
check("all pages current", all(f["is_current"] for f in sealed),
      str([f["is_current"] for f in sealed]))
check("has_sealed true", det.get("has_sealed") is True, str(det.get("has_sealed")))
check("can_edit true", det["permissions"]["can_edit"] is True, str(det["permissions"].get("can_edit")))
check("can_archive true", det["permissions"]["can_archive"] is True,
      str(det["permissions"].get("can_archive")))
check("cannot submit approval (already signed)", det["permissions"]["can_submit"] is False,
      str(det["permissions"].get("can_submit")))
check("cannot mark signed again", det["permissions"]["can_sign"] is False,
      str(det["permissions"].get("can_sign")))

# ---------------------------------------------------------------- [C] list & summary
print("\n[C] Management list + summary")
r = client.get("/api/contracts", headers=H, query_string={"source": "signed", "keyword": "已签订测试合同"})
items = (jr(r).get("data") or {}).get("items") or []
check("signed contract listed under source=signed", len(items) == 1, str(len(items)))
check("row carries sealed_count", items and items[0].get("sealed_count") == 3,
      str(items[0].get("sealed_count") if items else None))
r = client.get("/api/contracts/signed/summary", headers=H)
summary = jr(r).get("data") or {}
check("summary total >= 1", summary.get("total", 0) >= 1, str(summary))
check("summary active >= 1", summary.get("active", 0) >= 1, str(summary))
check("summary amount_total includes contract", summary.get("amount_total", 0) >= 36000,
      str(summary.get("amount_total")))

# ---------------------------------------------------------------- [D] edit
print("\n[D] Edit metadata (including signer)")
r = client.put(f"/api/contracts/{cid}", headers=H, json={
    "title": "已签订测试合同（修订标题）",
    "contract_type": CTYPE,
    "counterparty": "已签相对方公司",
    "amount": "40000",
    "currency": "CNY",
    "start_date": "2026-03-01",
    "signed_date": "2026-03-06",
    "end_date": "2027-02-28",
    "department": "管理层",
    "signer": "重新确认签署人",
    "remark": "更新备注",
})
check("update signed contract 200", r.status_code == 200,
      str(r.status_code) + " " + str(jr(r))[:200])
det = detail(cid)
check("title updated", det["contract"]["title"] == "已签订测试合同（修订标题）",
      det["contract"]["title"])
check("signer updated via edit", det["contract"]["signer"] == "重新确认签署人",
      det["contract"].get("signer"))
check("signed_date updated", det["contract"]["signed_date"] == "2026-03-06",
      det["contract"].get("signed_date"))
check("amount updated", float(det["contract"]["amount"]) == 40000,
      str(det["contract"].get("amount")))

# ---------------------------------------------------------------- [E] non-privileged owner
print("\n[E] Business owner can enter & edit, but cannot archive")
r = make_signed(token=SALES, scan_files=[(JPG, "sales.jpg")], title="业务员录入已签合同")
res = jr(r)
check("business user create signed 200", r.status_code == 200,
      str(r.status_code) + " " + str(res)[:200])
sales_cid = (res.get("data") or {}).get("id")
det_sales = detail(sales_cid, token=SALES)
check("owner can edit own signed contract", det_sales["permissions"]["can_edit"] is True,
      str(det_sales["permissions"].get("can_edit")))
check("business owner cannot archive", det_sales["permissions"]["can_archive"] is False,
      str(det_sales["permissions"].get("can_archive")))
r = client.post(f"/api/contracts/{sales_cid}/archive", headers=SALES, json={})
check("business archive attempt forbidden 403", r.status_code == 403, str(r.status_code))

# ---------------------------------------------------------------- [F] archive
print("\n[F] Archive signed contract")
r = client.post(f"/api/contracts/{cid}/archive", headers=H, json={})
check("admin archive 200", r.status_code == 200, str(r.status_code) + " " + str(jr(r))[:200])
det = detail(cid)
check("archived status set", det["contract"]["status"] == "archived", det["contract"]["status"])
check("archived contract becomes read-only", det["permissions"]["can_edit"] is False,
      str(det["permissions"].get("can_edit")))
summary2 = jr(client.get("/api/contracts/signed/summary", headers=H)).get("data") or {}
check("summary archived increased", summary2.get("archived", 0) >= 1, str(summary2))
check("summary active reflects archive",
      summary2.get("active", 0) <= summary.get("active", 0), str((summary, summary2)))

print("\n" + "=" * 70)
print(f"RESULT: {len(PASS)} passed, {len(FAIL)} failed")
print("=" * 70)
if FAIL:
    for item in FAIL:
        print("FAILED:", item)
    raise SystemExit(1)
