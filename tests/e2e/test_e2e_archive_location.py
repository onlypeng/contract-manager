"""Unified contract archive location E2E: not per-user, configurable, migrates old rows."""
import json
import os
import tempfile

TMP = tempfile.mkdtemp(prefix="cm-e2e-archive-")
os.environ["DATABASE_PATH"] = os.path.join(TMP, "test.db")
os.environ["UPLOAD_FOLDER"] = os.path.join(TMP, "uploads")
os.environ["SCHEDULER_ENABLED"] = "0"
os.environ["SEED_AUTO"] = "1"
os.environ["ADMIN_PASSWORD"] = "Admin@123"
os.environ.pop("CONTRACT_ARCHIVE_LOCATION", None)

import sys  # noqa: E402
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))  # noqa: E402

from app import create_app  # noqa: E402
from _legacy_roles import seed_legacy_roles  # noqa: E402

app = create_app()
app.config["TESTING"] = True
seed_legacy_roles(app)
client = app.test_client()

DEFAULT_LOCATION = "合同档案（纸质原件）"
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
print("UNIFIED CONTRACT ARCHIVE LOCATION E2E TEST")
print("=" * 70)

# ---------------------------------------------------------------- [A] bootstrap value
print("\n[A] Bootstrap exposes the unified archive directory")
r = client.get("/api/meta/bootstrap", headers=H)
boot = jr(r).get("data", {})
check("bootstrap archive_location is unified default",
      boot.get("archive_location") == DEFAULT_LOCATION,
      str(boot.get("archive_location")))
DEPT_ID = next((d["id"] for d in boot.get("departments", [])
                if d.get("name") == "管理层"), None)

# ---------------------------------------------------------------- [B] admin-created contract
print("\n[B] Contract created by admin uses the unified directory")
payload = {
    "title": "归档位置测试合同A", "contract_type": "服务协议",
    "counterparty": "归档测试相对方", "amount": "12000.00", "currency": "CNY",
    "start_date": "2026-01-01", "signed_date": "2026-01-02",
    "end_date": "2026-12-31", "department": "管理层",
}
r = client.post("/api/contracts", headers=H, json=payload)
c1 = (jr(r).get("data") or {}).get("id")
check("admin contract created 200", r.status_code == 200, f"{r.status_code} {jr(r)}")
r = client.get(f"/api/contracts/{c1}", headers=H)
loc1 = (jr(r).get("data") or {}).get("contract", {}).get("original_location")
check("admin contract archive location is unified", loc1 == DEFAULT_LOCATION, str(loc1))

# ---------------------------------------------------------------- [C] per-user location ignored
print("\n[C] Creator's personal default location no longer affects contracts")
r = client.post("/api/admin/users", headers=H, json={
    "username": "archuser", "display_name": "归档专员", "password": "Pass@123",
    "role": "business", "department": "管理层", "department_id": DEPT_ID,
    "original_location": "个人档案柜 A1",
})
check("create user with legacy personal location 200", r.status_code == 200,
      f"{r.status_code} {jr(r)}")
U = login("archuser", "Pass@123")
r = client.post("/api/contracts", headers=U, json={
    **payload, "title": "归档位置测试合同B", "department": "管理层"
})
c2 = (jr(r).get("data") or {}).get("id")
check("user contract created 200", r.status_code == 200, f"{r.status_code} {jr(r)}")
r = client.get(f"/api/contracts/{c2}", headers=U)
loc2 = (jr(r).get("data") or {}).get("contract", {}).get("original_location")
check("user contract archive location is unified (not personal)",
      loc2 == DEFAULT_LOCATION and loc2 != "个人档案柜 A1", str(loc2))

# ---------------------------------------------------------------- [D] configurable globally
print("\n[D] Deployment-level override applies to every contract")
app.config["CONTRACT_ARCHIVE_LOCATION"] = "总部档案室 A 柜"
r = client.get("/api/meta/bootstrap", headers=H)
check("bootstrap reflects configured location",
      (jr(r).get("data") or {}).get("archive_location") == "总部档案室 A 柜",
      str((jr(r).get("data") or {}).get("archive_location")))
r = client.post("/api/contracts", headers=H, json={**payload, "title": "归档位置测试合同C"})
c3 = (jr(r).get("data") or {}).get("id")
r = client.get(f"/api/contracts/{c3}", headers=H)
loc3 = (jr(r).get("data") or {}).get("contract", {}).get("original_location")
check("new contract uses configured unified location", loc3 == "总部档案室 A 柜", str(loc3))

# ---------------------------------------------------------------- [E] migrate legacy rows
print("\n[E] Legacy per-user values are normalised on init_db")
app.config["CONTRACT_ARCHIVE_LOCATION"] = DEFAULT_LOCATION
with app.app_context():
    from app.db import get_db, init_db
    db = get_db()
    db.execute("UPDATE contract SET original_location = ? WHERE id = ?",
               ("销售部 / 张三（纸质原件）", c1))
    db.commit()
    init_db(app)
    row = db.execute("SELECT original_location FROM contract WHERE id = ?", (c1,)).fetchone()
    check("init_db rewrites legacy location to unified default",
          row["original_location"] == DEFAULT_LOCATION, str(row["original_location"]))
    from app.contracts import auto_original_location
    check("auto_original_location ignores user argument",
          auto_original_location({"original_location": "某人的柜子", "department": "销售部",
                                  "display_name": "张三"}) == DEFAULT_LOCATION,
          str(auto_original_location({"original_location": "某人的柜子"})))

print("\n" + "=" * 70)
print(f"RESULT: {len(PASS)} passed, {len(FAIL)} failed")
if FAIL:
    for name in FAIL:
        print("  FAILED:", name)
print("=" * 70)
raise SystemExit(1 if FAIL else 0)
