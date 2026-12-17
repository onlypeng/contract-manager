"""E2E: renewal carries the chain through standard/external/signed entry modes."""
import io
import json
import os
import tempfile
from datetime import date, timedelta

TMP = tempfile.mkdtemp(prefix="cm-renew-")
os.environ["DATABASE_PATH"] = os.path.join(TMP, "test.db")
os.environ["UPLOAD_FOLDER"] = os.path.join(TMP, "uploads")
os.environ["SCHEDULER_ENABLED"] = "0"
os.environ["SEED_AUTO"] = "1"
os.environ["ADMIN_PASSWORD"] = "Admin@123"
os.environ["PDF_CONVERTER"] = "builtin"

import sys  # noqa: E402
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))  # noqa: E402

from app import create_app  # noqa: E402
from app.db import get_db  # noqa: E402

app = create_app()
app.config["TESTING"] = True
client = app.test_client()
PASS, FAIL = [], []
PDF = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF\n"


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name if cond else (name, detail))
    print(f"  [{'PASS' if cond else 'FAIL'}] {name}" + ("" if cond else f" :: {detail}"))


def jr(r):
    try:
        return json.loads(r.data)
    except Exception:
        return {}


def login(username, password):
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    data = jr(r).get("data") or {}
    return {"Authorization": "Bearer " + data["token"]} if data.get("token") else None


H = login("admin", "Admin@123")
check("admin login", H is not None)

today = date.today()
base = {
    "title": "续期源合同", "contract_type": "服务协议", "counterparty": "续期测试相对方",
    "amount": 5000, "currency": "CNY", "start_date": today.isoformat(),
    "end_date": (today + timedelta(days=30)).isoformat(),
}
r = client.post("/api/contracts", headers=H, json=base)
sid = (jr(r).get("data") or {}).get("id")
check("create source contract", r.status_code == 200 and sid)
with app.app_context():
    db = get_db()
    db.execute("UPDATE contract SET status='approved' WHERE id=?", (sid,))
    db.commit()

# --- standard renewal (JSON, with renewed_from_id) ---
r = client.post("/api/contracts", headers=H, json={**base, "title": "标准续期", "renewed_from_id": sid})
std_id = (jr(r).get("data") or {}).get("id")
check("standard renewal created", r.status_code == 200 and std_id)
sd = jr(client.get(f"/api/contracts/{std_id}", headers=H)).get("data") or {}
check("standard renewal carries chain", sd.get("contract", {}).get("renewed_from_id") == sid)


def multipart(path, title, source_id):
    data = {
        "title": title, "contract_type": "服务协议", "counterparty": "续期测试相对方",
        "amount": "6000", "currency": "CNY", "start_date": today.isoformat(),
        "signed_date": today.isoformat(), "end_date": (today + timedelta(days=30)).isoformat(),
        "department": "管理层", "signer": "签署人",
        "renewed_from_id": str(source_id),
        "sealed_scan": (io.BytesIO(PDF), "renew.pdf"),
        "submit": "0",
    }
    return client.post(path, headers=H, data=data, content_type="multipart/form-data")


# --- external renewal (with stamped scan) ---
r = multipart("/api/contracts/external", "外部登记续期", sid)
ext_id = (jr(r).get("data") or {}).get("id")
check("external renewal created", r.status_code == 200 and ext_id)
ed = jr(client.get(f"/api/contracts/{ext_id}", headers=H)).get("data") or {}
check("external renewal carries chain", ed.get("contract", {}).get("renewed_from_id") == sid)
check("external renewal has sealed scan",
      any(f["file_category"] == "sealed_scan" for f in ed.get("files", [])))

# --- signed renewal (with signed scan) ---
r = multipart("/api/contracts/signed", "已签录入续期", sid)
sgd_id = (jr(r).get("data") or {}).get("id")
check("signed renewal created", r.status_code == 200 and sgd_id)
sd2 = jr(client.get(f"/api/contracts/{sgd_id}", headers=H)).get("data") or {}
check("signed renewal carries chain", sd2.get("contract", {}).get("renewed_from_id") == sid)
check("signed renewal has signed scan",
      any(f["file_category"] == "sealed_scan" for f in sd2.get("files", [])))

# Source detail lists all renewals.
src_detail = jr(client.get(f"/api/contracts/{sid}", headers=H)).get("data") or {}
renewal_ids = {i["id"] for i in src_detail.get("renewals", [])}
check("renewals visible on source", {std_id, ext_id, sgd_id} <= renewal_ids)

# Invalid renewal source rejected.
r = client.post("/api/contracts", headers=H, json={**base, "title": "坏续期", "renewed_from_id": 999999})
check("invalid renewal source rejected", r.status_code == 422)

print("=" * 72)
print(f"RESULT: {len(PASS)} passed, {len(FAIL)} failed")
print("=" * 72)
if FAIL:
    for name, detail in FAIL:
        print(f"  - {name}: {detail}")
    sys.exit(1)
