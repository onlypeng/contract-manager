"""End-to-end checks for token revocation and secret-key guard.

Uses an isolated database and uploads dir, like the other E2E scripts.
Run:  python tests/e2e/test_e2e_security.py
"""
import json
import os
import shutil
import tempfile

TMP = tempfile.mkdtemp(prefix="cm-security-")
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


def login(username="admin", password="Admin@123"):
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    return jresp(r).get("data", {}).get("token", "")


print("=" * 70)
print("CONTRACT MANAGER — SECURITY E2E TEST")
print(f"temp dir: {TMP}")
print("=" * 70)

# ---------------------------------------------------------------- 1. baseline
print("\n[1] Login & token version")
tok1 = login()
check("initial login works", client.get("/api/auth/me", headers=auth(tok1)).status_code == 200)
db = __import__("app.db", fromlist=["get_db"])

# ---------------------------------------------------------------- 2. logout revokes
print("\n[2] Logout revokes outstanding token")
r = client.post("/api/auth/logout", headers=auth(tok1), json={})
check("logout 200", r.status_code == 200, str(r.status_code))
r = client.get("/api/auth/me", headers=auth(tok1))
check("token rejected after logout", r.status_code == 401, str(r.status_code))
check("re-login works", bool(login()) and client.get(
    "/api/auth/me", headers=auth(login())
).status_code == 200)

# ---------------------------------------------------------------- 3. password change revokes
print("\n[3] Password change revokes other tokens")
tok_a = login()
tok_b = login()
r = client.post("/api/auth/change-password", headers=auth(tok_a), json={
    "old_password": "Admin@123", "new_password": "NewPass@123",
    "confirm_password": "NewPass@123",
})
check("change-password 200", r.status_code == 200, str(r.status_code))
check("old token A rejected", client.get("/api/auth/me", headers=auth(tok_a)).status_code == 401)
check("old token B rejected", client.get("/api/auth/me", headers=auth(tok_b)).status_code == 401)
r = client.post("/api/auth/login", json={"username": "admin", "password": "NewPass@123"})
check("login with new password", r.status_code == 200, str(r.status_code))

# ---------------------------------------------------------------- 4. secret-key guard
print("\n[4] Production secret-key guard")
from config import Config as _Config, secret_key_is_insecure  # noqa: E402

check("dev default flagged insecure", secret_key_is_insecure("dev-only-secret-key-change-me"))
check("short key flagged insecure", secret_key_is_insecure("short"))
check("strong key accepted", not secret_key_is_insecure("a" * 40))

class _ProdConfig(_Config):
    PRODUCTION = True
    SECRET_KEY = "dev-only-secret-key-change-me"

try:
    create_app(_ProdConfig)
    check("prod rejects weak key", False, "no exception raised")
except RuntimeError:
    check("prod rejects weak key", True)

class _ProdStrong(_Config):
    PRODUCTION = True
    SECRET_KEY = "a" * 40

try:
    create_app(_ProdStrong)
    check("prod accepts strong key", True)
except RuntimeError as e:
    check("prod accepts strong key", False, str(e))

print("\n" + "=" * 70)
print(f"RESULT: {len(PASS)} passed, {len(FAIL)} failed")
print("=" * 70)
for name, detail in FAIL:
    print(f"  FAILED: {name} :: {detail}")

shutil.rmtree(TMP, ignore_errors=True)
raise SystemExit(1 if FAIL else 0)
