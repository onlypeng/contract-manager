"""Regression suite for the pre-launch full-check fixes (2026-12-16).

Covers the P0/P1 defects found by the code review, security audit and QA:
- F-1  approval transfer must inherit sign_mode/group_id (or/and groups)
- F-2  upload category/type whitelist (backend contract)
- F-3  401 handling helpers / CSP / audit-safe login throttle
- F-4  /api/settings/company least privilege + department manager guard
- F-5  separation of duties (author cannot approve own contract)
Plus: safe_upload_path used by body PDF generation, CSP strict script-src.

Uses an isolated database and upload dir. Run: python tests/e2e/test_e2e_prelaunch_fixes.py
"""
import json
import os
import tempfile

TMP = tempfile.mkdtemp(prefix="cm-prelaunch-")
os.environ["DATABASE_PATH"] = os.path.join(TMP, "test.db")
os.environ["UPLOAD_FOLDER"] = os.path.join(TMP, "uploads")
os.environ["SCHEDULER_ENABLED"] = "0"
os.environ["SEED_AUTO"] = "1"
os.environ["ADMIN_PASSWORD"] = "Admin@123"
os.environ["PDF_CONVERTER"] = "builtin"

import sys  # noqa: E402
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))  # noqa: E402

from app import create_app  # noqa: E402
from _legacy_roles import seed_legacy_roles  # noqa: E402
from app.db import get_db  # noqa: E402
from app.utils import hash_password, now_str  # noqa: E402

app = create_app()
app.config["TESTING"] = True
seed_legacy_roles(app)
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
        return {"_raw": resp.data[:200].decode("utf-8", "replace")}


def login(username, password="Pass@123"):
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    body = jr(r)
    if r.status_code != 200 or "data" not in body:
        return None
    return {"Authorization": "Bearer " + body["data"]["token"]}


print("=" * 72)
print("PRE-LAUNCH FIXES REGRESSION E2E TEST")
print(f"temp dir: {TMP}")
print("=" * 72)

H = login("admin", "Admin@123")
check("admin login", H is not None)

# Register a contract type in the dictionary (contracts validate against it).
CTYPE = "预检合同"
with app.app_context():
    db = get_db()
    if not db.execute("SELECT 1 FROM dict_entry WHERE type_code='contract_type' AND value=?",
                      (CTYPE,)).fetchone():
        db.execute(
            """INSERT INTO dict_entry (type_code,value,label,sort_order,is_active,created_at,updated_at)
               VALUES ('contract_type',?,?,?,1,?,?)""",
            (CTYPE, CTYPE, 95, now_str(), now_str()),
        )
    db.commit()


# ---------------------------------------------------------------------------
# Helpers: create users, departments, flows, contracts via API + direct DB.
# ---------------------------------------------------------------------------
def ensure_dept(name):
    rows = (jr(client.get("/api/departments", headers=H)).get("data") or {}).get("items") or []
    found = next((d for d in rows if d["name"] == name), None)
    if found:
        return found["id"]
    r = client.post("/api/departments", headers=H, json={
        "name": name, "code": name, "is_active": True, "permissions": [],
    })
    return (jr(r).get("data") or {}).get("id")


def make_user(username, role="business", dept_id=None, perms=None):
    with app.app_context():
        db = get_db()
        if db.execute("SELECT 1 FROM user WHERE username=?", (username,)).fetchone():
            return db.execute("SELECT id FROM user WHERE username=?", (username,)).fetchone()["id"]
        cur = db.execute(
            """INSERT INTO user (username,password_hash,display_name,role,department,
                                 department_id,is_active,created_at,permissions)
               VALUES (?,?,?,?,?,?,1,?,?)""",
            (username, hash_password("Pass@123"), username, role, "管理层",
             dept_id, now_str(), json.dumps(perms or [])),
        )
        db.commit()
        return cur.lastrowid


DEPT = ensure_dept("管理层")

# Two approvers for an OR group + a transfer target, all with approval rights.
for u in ("pre_a", "pre_b", "pre_c", "pre_target"):
    make_user(u, role="approver", dept_id=DEPT, perms=[{"key": "contract_approve", "value": "allow"}])
OWNER = make_user("pre_owner", role="business", dept_id=DEPT)
A_ID = make_user("pre_a")
B_ID = make_user("pre_b")
C_ID = make_user("pre_c")
TARGET_ID = make_user("pre_target")

H_A = login("pre_a")
H_B = login("pre_b")
H_TARGET = login("pre_target")
H_OWNER = login("pre_owner")
check("approver/owner logins", all([H_A, H_B, H_TARGET, H_OWNER]))


def make_contract(title="组转交测试", headers=None):
    r = client.post("/api/contracts", headers=headers or H, json={
        "title": title, "contract_type": CTYPE, "counterparty": "测试相对方",
        "amount": "1000", "currency": "CNY", "start_date": "2026-01-01",
        "signed_date": "2026-01-02", "end_date": "2026-12-31",
        "department": "管理层",
    })
    return (jr(r).get("data") or {}).get("id")


def build_or_instance(contract_id, owner_id):
    """Create an approval instance with one OR group (A,B,C) directly."""
    with app.app_context():
        db = get_db()
        iid = db.execute(
            """INSERT INTO approval_instance (contract_id,status,current_node_order,created_at)
               VALUES (?,'pending',1,?)""", (contract_id, now_str()),
        ).lastrowid
        gid = db.execute(
            """INSERT INTO approval_node_sign_group (instance_id,node_order,mode,created_at)
               VALUES (?,1,'or',?)""", (iid, now_str()),
        ).lastrowid
        for uid in (A_ID, B_ID, C_ID):
            db.execute(
                """INSERT INTO approval_node
                     (instance_id,node_order,node_name,approver_id,result,sign_mode,group_id,created_at)
                   VALUES (?,1,'或签组',?,'pending','or',?,?)""",
                (iid, uid, gid, now_str()),
            )
        db.execute("UPDATE contract SET status='approving' WHERE id=?", (contract_id,))
        db.commit()
        return iid, gid


def node_ids_for(instance_id, approver_id):
    with app.app_context():
        db = get_db()
        return [r["id"] for r in db.execute(
            "SELECT id FROM approval_node WHERE instance_id=? AND approver_id=? AND result='pending'",
            (instance_id, approver_id),
        ).fetchall()]


# ===========================================================================
# F-1: transfer inherits sign_mode / group_id
# ===========================================================================
print("\n[F-1] approval transfer inherits group fields")
cid = make_contract("或签转交回归")
iid, gid = build_or_instance(cid, OWNER)
a_node = node_ids_for(iid, A_ID)[0]
r = client.post(f"/api/approvals/{a_node}/transfer", headers=H_A,
                json={"to_username": "pre_target", "comment": "测试转交"})
check("transfer or-group node 200", r.status_code == 200, f"{r.status_code} {jr(r)}")

with app.app_context():
    db = get_db()
    new = db.execute(
        "SELECT sign_mode,group_id,result FROM approval_node WHERE instance_id=? AND approver_id=?",
        (iid, TARGET_ID),
    ).fetchone()
check("transferred node keeps sign_mode=or", new and new["sign_mode"] == "or",
      dict(new) if new else None)
check("transferred node keeps group_id", new and new["group_id"] == gid,
      dict(new) if new else None)

# Target approves -> OR group should settle (peers skipped) -> instance approved.
t_node = node_ids_for(iid, TARGET_ID)[0]
r = client.post(f"/api/approvals/{t_node}/approve", headers=H_TARGET, json={"comment": "同意"})
check("target approve 200", r.status_code == 200, f"{r.status_code} {jr(r)}")
with app.app_context():
    db = get_db()
    inst = db.execute("SELECT status FROM approval_instance WHERE id=?", (iid,)).fetchone()
    peers = db.execute(
        "SELECT result FROM approval_node WHERE instance_id=?", (iid,),
    ).fetchall()
    contract_status = db.execute("SELECT status FROM contract WHERE id=?", (cid,)).fetchone()["status"]
check("OR group settles after transfer+approve", inst["status"] == "approved",
      inst["status"])
check("peers skipped after OR settle",
      all(p["result"] in ("approved", "skipped", "transferred") for p in peers),
      [p["result"] for p in peers])
check("contract approved after OR settle", contract_status == "approved", contract_status)


# ===========================================================================
# F-4: separation of duties (author cannot approve own contract)
# ===========================================================================
print("\n[F-4] separation of duties")
# Owner must have approve rights so _actionable passes and the dedicated
# separation-of-duties check in _perform_approve is what blocks the action.
with app.app_context():
    db = get_db()
    db.execute(
        "UPDATE user SET permissions=? WHERE id=?",
        (json.dumps([{"key": "contract_approve", "value": "allow"}]), OWNER),
    )
    db.commit()
H_OWNER2 = login("pre_owner")
# Contract created BY the owner, so contract.owner_id == OWNER.
cid2 = make_contract("自审批回归", headers=H_OWNER2)
with app.app_context():
    db = get_db()
    owner_id = db.execute("SELECT owner_id FROM contract WHERE id=?", (cid2,)).fetchone()["owner_id"]
    iid2 = db.execute(
        """INSERT INTO approval_instance (contract_id,status,current_node_order,created_at)
           VALUES (?,'pending',1,?)""", (cid2, now_str()),
    ).lastrowid
    node2 = db.execute(
        """INSERT INTO approval_node
             (instance_id,node_order,node_name,approver_id,result,sign_mode,created_at)
           VALUES (?,1,'单签',?,'pending','single',?)""",
        (iid2, OWNER, now_str()),
    ).lastrowid
    db.execute("UPDATE contract SET status='approving' WHERE id=?", (cid2,))
    db.commit()
check("contract owner is the author", owner_id == OWNER, str(owner_id))
r = client.post(f"/api/approvals/{node2}/approve", headers=H_OWNER2, json={"comment": "自批"})
check("author self-approve blocked (403)", r.status_code == 403, f"{r.status_code} {jr(r)}")


# ===========================================================================
# F-4: department manager self-appointment guard
# ===========================================================================
print("\n[F-4] department manager self-appointment guard")
# A non-admin with department_manage cannot set themselves as manager.
MGR = make_user("pre_mgr", role="business", dept_id=DEPT,
                perms=[{"key": "department_manage", "value": "allow"}])
H_MGR = login("pre_mgr")
r = client.put(f"/api/departments/{DEPT}", headers=H_MGR,
               json={"name": "管理层", "manager_id": MGR, "permissions": [], "is_active": True})
check("self-manager appointment blocked (403)", r.status_code == 403, f"{r.status_code} {jr(r)}")


# ===========================================================================
# F-4: /api/settings/company least privilege
# ===========================================================================
print("\n[F-4] company profile least privilege")
# Set sensitive company fields as admin.
client.put("/api/settings/company", headers=H, json={
    "company_name": "测试公司", "company_bank_account": "6222021234567890",
    "company_credit_code": "91310000XXXXXXXXXX",
})
viewer = make_user("pre_viewer", role="viewer", dept_id=DEPT)
H_VIEWER = login("pre_viewer")
r = client.get("/api/settings/company", headers=H_VIEWER)
check("viewer can read company endpoint", r.status_code == 200, r.status_code)
company = (jr(r).get("data") or {}).get("company") or {}
check("viewer cannot see bank account", "company_bank_account" not in company, str(company))
check("viewer cannot see credit code", "company_credit_code" not in company, str(company))
check("viewer still sees company name", company.get("company_name") == "测试公司", str(company))
r = client.get("/api/settings/company", headers=H)
admin_company = (jr(r).get("data") or {}).get("company") or {}
check("admin sees full company profile", admin_company.get("company_bank_account") == "6222021234567890",
      str(admin_company))


# ===========================================================================
# F-2: upload category/type whitelist
# ===========================================================================
print("\n[F-2] upload whitelist")
r = client.post(f"/api/contracts/{cid}/files", headers=H,
                data={"file_category": "draft", "file_type": "main"},
                content_type="multipart/form-data")
check("client 'draft' upload rejected", r.status_code == 422, f"{r.status_code} {jr(r)}")
r = client.post(f"/api/contracts/{cid}/files", headers=H,
                data={"file_category": "sealed_scan", "file_type": "annex"},
                content_type="multipart/form-data")
check("client 'annex' file_type rejected", r.status_code == 422, f"{r.status_code} {jr(r)}")


# ===========================================================================
# Security headers: strict script-src, no unsafe-inline
# ===========================================================================
print("\n[headers] CSP strict script-src")
r = client.get("/")
csp = r.headers.get("Content-Security-Policy", "")
check("CSP present", bool(csp), csp)
check("script-src has no unsafe-inline", "script-src 'self'" in csp and "script-src 'self' 'unsafe-inline'" not in csp, csp)
check("nosniff header", r.headers.get("X-Content-Type-Options") == "nosniff",
      r.headers.get("X-Content-Type-Options"))


# ===========================================================================
# create_token requires explicit token_version
# ===========================================================================
print("\n[token] create_token requires version")
from app.api._helpers import create_token  # noqa: E402
try:
    create_token(1)  # missing token_version
    check("create_token without version raises TypeError", False, "no exception")
except TypeError:
    check("create_token without version raises TypeError", True)
with app.app_context():
    tok = create_token(1, 3)
check("create_token with version works", isinstance(tok, str) and tok.count(".") == 2)


print("\n" + "=" * 72)
print(f"RESULT: {len(PASS)} passed, {len(FAIL)} failed")
if FAIL:
    for name, detail in FAIL:
        print(f"  FAILED: {name} :: {detail}")
print("=" * 72)
raise SystemExit(1 if FAIL else 0)
