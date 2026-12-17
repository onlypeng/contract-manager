"""E2E regression for admin contract deletion with audit logging."""
import json
import os
import tempfile
from datetime import date, timedelta

TMP = tempfile.mkdtemp(prefix="cm-del-")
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
from app.utils import hash_password, now_str  # noqa: E402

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


def login(username, password="Pass@123"):
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    data = jr(r).get("data") or {}
    return {"Authorization": "Bearer " + data["token"]} if data.get("token") else None


def make_user(username, role):
    with app.app_context():
        db = get_db()
        if db.execute("SELECT 1 FROM user WHERE username=?", (username,)).fetchone():
            return
        db.execute(
            """INSERT INTO user (username,password_hash,display_name,role,department,
                                 department_id,is_active,created_at,permissions)
               VALUES (?,?,?,?,?,NULL,1,?, '[]')""",
            (username, hash_password("Pass@123"), username, role, "销售部", now_str()),
        )
        db.commit()


H = login("admin", "Admin@123")
check("admin login", H is not None)
make_user("del_biz", "business")
make_user("del_legal", "legal")
HB, HL = login("del_biz"), login("del_legal")

boot = jr(client.get("/api/meta/bootstrap", headers=H)).get("data") or {}
check("contract_delete permission exposed",
      "contract_delete" in boot.get("permissions", {}).get("keys", []))

today = date.today()
payload = {
    "title": "待删除测试合同", "contract_type": "服务协议", "counterparty": "删除测试相对方",
    "amount": 1234, "currency": "CNY", "start_date": today.isoformat(),
    "end_date": (today + timedelta(days=10)).isoformat(),
}
r = client.post("/api/contracts", headers=H, json=payload)
cid = (jr(r).get("data") or {}).get("id")
check("create contract to delete", r.status_code == 200 and cid)
detail = jr(client.get(f"/api/contracts/{cid}", headers=H)).get("data") or {}
check("detail exposes can_delete for admin", detail.get("permissions", {}).get("can_delete") is True)

# Non-admin cannot delete even with permission key.
r = client.delete(f"/api/contracts/{cid}", headers=HB, json={"reason": "biz try"})
check("business cannot delete", r.status_code in (403, 404))
r = client.delete(f"/api/contracts/{cid}", headers=HL, json={"reason": "legal try"})
check("legal cannot delete by default", r.status_code in (403, 404))

# Admin deletes with a reason.
r = client.delete(f"/api/contracts/{cid}", headers=H, json={"reason": "测试合同误建"})
check("admin deletes contract", r.status_code == 200)
check("detail hidden after delete", client.get(f"/api/contracts/{cid}", headers=H).status_code == 404)
listed = jr(client.get("/api/contracts", headers=H)).get("data") or {}
check("deleted contract absent from list",
      all(item["id"] != cid for item in listed.get("items", [])))
r = client.post("/api/contracts", headers=H, json=payload)
check("deleted contract number reused allowed", r.status_code == 200)

# Audit log recorded.
logs = jr(client.get("/api/admin/logs?action=delete&object_type=contract", headers=H)).get("data") or {}
hits = [i for i in logs.get("items", []) if i.get("contract_id") == cid]
check("delete action logged", len(hits) >= 1)
check("log records reason", any("测试合同误建" in (i.get("detail") or "") for i in hits))

print("=" * 72)
print(f"RESULT: {len(PASS)} passed, {len(FAIL)} failed")
print("=" * 72)
if FAIL:
    for name, detail in FAIL:
        print(f"  - {name}: {detail}")
    sys.exit(1)
