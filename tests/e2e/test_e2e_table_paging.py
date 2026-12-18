"""E2E regression for list page_size (per-page count) support."""
import json
import os
import tempfile

TMP = tempfile.mkdtemp(prefix="cm-paging-")
os.environ["DATABASE_PATH"] = os.path.join(TMP, "test.db")
os.environ["UPLOAD_FOLDER"] = os.path.join(TMP, "uploads")
os.environ["SCHEDULER_ENABLED"] = "0"
os.environ["SEED_AUTO"] = "1"
os.environ["ADMIN_PASSWORD"] = "Admin@123"
os.environ["PDF_CONVERTER"] = "builtin"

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


def jr(resp):
    try:
        return json.loads(resp.data)
    except Exception:
        return {}


def auth(username, password):
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    token = jr(r).get("data", {}).get("token")
    return {"Authorization": f"Bearer {token}"} if token else {}


H = auth("admin", "Admin@123")
check("admin login", bool(H))

# ---- contracts page_size ----
r = client.get("/api/contracts?page=1&page_size=10", headers=H)
d = jr(r).get("data") or {}
check("contracts page_size=10 echoed", r.status_code == 200 and d.get("page_size") == 10, f"{r.status_code} {str(d)[:120]}")
check("contracts page_size bounds items", len(d.get("items", [])) <= 10, str(len(d.get("items", []))))
expected_pages = max(1, (int(d.get("total", 0)) + 9) // 10)
check("contracts total_pages follows page_size", d.get("total_pages") == expected_pages,
      f"{d.get('total_pages')} != {expected_pages}")

r = client.get("/api/contracts?page_size=9999", headers=H)
d = jr(r).get("data") or {}
check("contracts page_size clamped", r.status_code == 200 and d.get("page_size") == 200, str(d.get("page_size")))

r = client.get("/api/contracts?page_size=0", headers=H)
d = jr(r).get("data") or {}
check("contracts invalid page_size falls back", r.status_code == 200 and d.get("page_size") == 20, str(d.get("page_size")))

# ---- logs page_size ----
r = client.get("/api/admin/logs?page=1&page_size=5", headers=H)
d = jr(r).get("data") or {}
check("logs page_size=5 echoed", r.status_code == 200 and d.get("page_size") == 5, f"{r.status_code} {str(d)[:120]}")
check("logs page_size bounds items", len(d.get("items", [])) <= 5, str(len(d.get("items", []))))
total_logs = int(d.get("total", 0))
expected_log_pages = max(1, (total_logs + 4) // 5)
check("logs total_pages follows page_size", d.get("total_pages") == expected_log_pages,
      f"{d.get('total_pages')} != {expected_log_pages}")

r = client.get("/api/admin/logs?page_size=9999", headers=H)
d = jr(r).get("data") or {}
check("logs page_size clamped", r.status_code == 200 and d.get("page_size") == 200, str(d.get("page_size")))

print("=" * 70)
print(f"RESULT: {len(PASS)} passed, {len(FAIL)} failed")
if FAIL:
    for name, detail in FAIL:
        print("  FAILED:", name, detail)
    sys.exit(1)
