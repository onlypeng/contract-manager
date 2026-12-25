"""E2E: 创建合同与录入合同时选择合同归属部门及合同管理人。

Run:  python tests/e2e/test_e2e_contract_ownership.py
"""
import io
import json
import os
import sys
import tempfile

TMP = tempfile.mkdtemp(prefix="cm-e2e-ownership-")
os.environ["DATABASE_PATH"] = os.path.join(TMP, "test.db")
os.environ["UPLOAD_FOLDER"] = os.path.join(TMP, "uploads")
os.environ["SCHEDULER_ENABLED"] = "0"
os.environ["SEED_AUTO"] = "1"
os.environ["ADMIN_PASSWORD"] = "Admin@123"
os.environ["PDF_CONVERTER"] = "builtin"

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))  # noqa: E402

from app import create_app  # noqa: E402
from _legacy_roles import seed_legacy_roles  # noqa: E402
from app.db import get_db  # noqa: E402

app = create_app()
app.config["TESTING"] = True
seed_legacy_roles(app)
client = app.test_client()
PASS, FAIL = [], []
PDF = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF\n"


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
        return {"_raw": resp.data[:300].decode("utf-8", "replace")}


def login(username, password="Pass@123"):
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    return {"Authorization": "Bearer " + (jr(r).get("data") or {}).get("token", "")}


H = login("admin", "Admin@123")
check("admin login", len(H["Authorization"]) > 20)


def new_dept(name, code):
    r = client.post("/api/departments", headers=H, json={
        "name": name, "code": code, "is_active": True, "permissions": [],
    })
    return (jr(r).get("data") or {}).get("id")


def new_user(username, display_name, role, department_id, permissions=None):
    payload = {
        "username": username, "display_name": display_name,
        "password": "Pass@123", "role": role, "department_id": department_id,
        "position_id": None, "permissions": permissions or [],
        "gender": "", "email": "",
    }
    r = client.post("/api/admin/users", headers=H, json=payload)
    if r.status_code != 200:
        return None, None, r
    rows = (jr(client.get("/api/admin/users", headers=H)).get("data") or {}).get("items") or []
    row = next((u for u in rows if u["username"] == username), None)
    return (row["id"] if row else None), login(username), r


DEPT_A = "归属甲部"
DEPT_B = "归属乙部"
DEPT_A_ID = new_dept(DEPT_A, "OWN_A")
DEPT_B_ID = new_dept(DEPT_B, "OWN_B")
check("departments created", bool(DEPT_A_ID and DEPT_B_ID))

USER_A_ID, USER_A, _ = new_user("own_a", "甲部发起人", "business", DEPT_A_ID)
USER_B_ID, USER_B, _ = new_user("own_b", "乙部发起人", "business", DEPT_B_ID)
client.post("/api/admin/roles", headers=H, json={
    "role": "business_no_grant", "name": "业务无授权角色",
    "permissions": [
        "dashboard:read", "notification:read", "contract:read", "contract:create",
        "contract:external", "contract:signed_entry", "contract:import",
        "contract:export", "contract:update", "contract:submit", "contract:sign",
        "contract:renew", "contract_file:manage", "approval:read", "approval:act",
        "payment:manage", "supplement:manage",
    ],
})
USER_NOGRANT_ID, USER_NOGRANT, _ = new_user(
    "own_nogrant", "无授权发起人", "business_no_grant", DEPT_A_ID
)
check("users created", bool(USER_A_ID and USER_B_ID and USER_NOGRANT_ID))

r = client.post("/api/positions", headers=H, json={
    "name": "归属测试专员", "code": "OWN_POS", "scope": "shared",
    "permissions": [],
})
POS_ID = (jr(r).get("data") or {}).get("id")
check("position created", bool(POS_ID), str(jr(r))[:200])

# ---- [A] bootstrap assignable_departments ---------------------------------
print("\n[A] Bootstrap assignable departments")
boot_admin = (jr(client.get("/api/meta/bootstrap", headers=H)).get("data") or {})
admin_ids = {d["id"] for d in boot_admin.get("assignable_departments", [])}
check("admin sees all active departments", DEPT_A_ID in admin_ids and DEPT_B_ID in admin_ids)

boot_a = (jr(client.get("/api/meta/bootstrap", headers=USER_A)).get("data") or {})
a_ids = {d["id"] for d in boot_a.get("assignable_departments", [])}
check("business sees only own department", a_ids == {DEPT_A_ID}, str(a_ids))

# ---- [B] manager-options --------------------------------------------------
print("\n[B] Manager options endpoint")
r = client.get("/api/contracts/manager-options", headers=H)
data = jr(r).get("data") or {}
check("manager-options 200", r.status_code == 200, str(jr(r))[:200])
check("manager-options has users/departments/positions",
      any(u["id"] == USER_A_ID for u in data.get("users", []))
      and any(d["id"] == DEPT_A_ID for d in data.get("departments", []))
      and any(p["id"] == POS_ID for p in data.get("positions", [])))
r = client.get("/api/contracts/manager-options", headers=USER_NOGRANT)
check("manager-options denied without contract_grant", r.status_code == 403, str(r.status_code))

BASE = {
    "title": "归属测试合同",
    "contract_type": "服务协议",
    "counterparty": "归属测试相对方",
    "amount": "10000",
    "pricing_type": "fixed_total",
    "currency": "CNY",
    "start_date": "2026-01-01",
    "signed_date": "2026-01-02",
    "end_date": "2026-12-31",
}


def managers_of(contract_id):
    with app.app_context():
        db = get_db()
        return [dict(row) for row in db.execute(
            "SELECT * FROM contract_manager WHERE contract_id = ? ORDER BY id", (contract_id,)
        ).fetchall()]


def contract_row(contract_id):
    with app.app_context():
        return dict(get_db().execute(
            "SELECT * FROM contract WHERE id = ?", (contract_id,)
        ).fetchone())


# ---- [C] create contract with ownership + managers ------------------------
print("\n[C] Create contract with ownership and initial managers")
MANAGERS = [
    {"target_type": "user", "user_id": USER_B_ID,
     "permissions": {"view": 1, "edit": 1, "files": 0, "delete": 0}},
    {"target_type": "department", "department_id": DEPT_A_ID,
     "permissions": {"view": 1, "edit": 0, "files": 0, "delete": 0}},
    {"target_type": "position", "position_id": POS_ID,
     "permissions": {"view": 1, "edit": 0, "files": 0, "delete": 0}},
    {"target_type": "user", "user_id": USER_B_ID,  # duplicate -> deduped
     "permissions": {"view": 1, "edit": 0, "files": 0, "delete": 0}},
]
payload = {
    **BASE, "title": "新建归属合同",
    "department": DEPT_B, "department_id": DEPT_B_ID,
    "managers": json.dumps(MANAGERS),
}
r = client.post("/api/contracts", headers=H, json=payload)
cid = (jr(r).get("data") or {}).get("id")
check("create contract with department_id + managers", r.status_code == 200 and cid, str(jr(r))[:300])
row = contract_row(cid)
check("contract department_id persisted", row["department_id"] == DEPT_B_ID and row["department"] == DEPT_B,
      str((row["department"], row["department_id"])))
mgrs = managers_of(cid)
check("3 deduplicated manager grants inserted", len(mgrs) == 3, str(len(mgrs)))
check("user manager flags", any(
    m["user_id"] == USER_B_ID and m["can_view"] == 1 and m["can_edit"] == 1
    and m["can_manage_files"] == 0 and m["can_delete"] == 0 for m in mgrs
), str(mgrs))
check("department manager", any(m["department_id"] == DEPT_A_ID for m in mgrs))
check("position manager", any(m["position_id"] == POS_ID for m in mgrs))
check("granted_by is creator", all(m["granted_by"] == boot_admin["user"]["id"] for m in mgrs))
check("granted user can view contract",
      client.get(f"/api/contracts/{cid}", headers=USER_B).status_code == 200)

# ---- [D] authorization boundaries ----------------------------------------
print("\n[D] Ownership and grant authorization")
r = client.post("/api/contracts", headers=USER_NOGRANT, json={
    **BASE, "title": "无授权指定管理人",
    "department": DEPT_A, "department_id": DEPT_A_ID,
    "managers": [{"target_type": "user", "user_id": USER_B_ID,
                  "permissions": {"view": 1}}],
})
check("grant without contract_grant rejected", r.status_code == 422,
      f"{r.status_code} {str(jr(r))[:200]}")
r = client.post("/api/contracts", headers=USER_A, json={
    **BASE, "title": "跨部门归属",
    "department": DEPT_B, "department_id": DEPT_B_ID,
})
check("non-privileged cannot pick another department", r.status_code == 422,
      f"{r.status_code} {str(jr(r))[:200]}")
r = client.post("/api/contracts", headers=USER_A, json={
    **BASE, "title": "本人部门归属",
    "department": DEPT_A, "department_id": DEPT_A_ID,
})
own_cid = (jr(r).get("data") or {}).get("id")
check("non-privileged can pick own department_id", r.status_code == 200 and own_cid,
      str(jr(r))[:200])
if own_cid:
    check("own department_id stored", contract_row(own_cid)["department_id"] == DEPT_A_ID)

for bad_name, bad_managers in [
    ("bad json", "{not-json"),
    ("bad target type", [{"target_type": "robot", "user_id": 1,
                          "permissions": {"view": 1}}]),
    ("no permission flags", [{"target_type": "user", "user_id": USER_B_ID,
                              "permissions": {"view": 0, "edit": 0, "files": 0, "delete": 0}}]),
    ("invalid department", [{"target_type": "department", "department_id": 99999,
                             "permissions": {"view": 1}}]),
]:
    r = client.post("/api/contracts", headers=H, json={
        **BASE, "title": f"非法管理人-{bad_name}",
        "department": DEPT_A, "department_id": DEPT_A_ID,
        "managers": bad_managers,
    })
    check(f"reject {bad_name}", r.status_code == 422, f"{r.status_code} {str(jr(r))[:200]}")

# ---- [E] signed contract entry --------------------------------------------
print("\n[E] Signed contract entry with ownership + managers")
signed_form = {
    **BASE, "title": "录入已签归属合同",
    "department": DEPT_B, "department_id": DEPT_B_ID,
    "signer": "测试签署人",
    "managers": json.dumps([
        {"target_type": "user", "user_id": USER_A_ID,
         "permissions": {"view": 1, "edit": 0, "files": 0, "delete": 0}},
        {"target_type": "department", "department_id": DEPT_B_ID,
         "permissions": {"view": 1, "edit": 1, "files": 1, "delete": 0}},
    ]),
    "sealed_scan": [(io.BytesIO(PDF), "signed.pdf")],
}
r = client.post("/api/contracts/signed", headers=H, data=signed_form,
                content_type="multipart/form-data")
scid = (jr(r).get("data") or {}).get("id")
check("signed entry with department_id + managers", r.status_code == 200 and scid,
      str(jr(r))[:300])
if scid:
    srow = contract_row(scid)
    smgrs = managers_of(scid)
    check("signed contract department_id persisted",
          srow["department_id"] == DEPT_B_ID, str(srow["department_id"]))
    check("signed contract managers persisted", len(smgrs) == 2, str(len(smgrs)))
    check("granted user can view signed contract",
          client.get(f"/api/contracts/{scid}", headers=USER_A).status_code == 200)

# ---- [F] external registration --------------------------------------------
print("\n[F] External contract registration with ownership + managers")
ext_form = {
    **BASE, "title": "外部登记归属合同",
    "department": DEPT_A, "department_id": DEPT_A_ID,
    "signer": "测试签署人",
    "managers": json.dumps([
        {"target_type": "position", "position_id": POS_ID,
         "permissions": {"view": 1, "edit": 0, "files": 0, "delete": 0}},
    ]),
    "sealed_scan": [(io.BytesIO(PDF), "external.pdf")],
}
r = client.post("/api/contracts/external", headers=H, data=ext_form,
                content_type="multipart/form-data")
ecid = (jr(r).get("data") or {}).get("id")
check("external registration with department_id + managers", r.status_code == 200 and ecid,
      str(jr(r))[:300])
if ecid:
    erow = contract_row(ecid)
    emgrs = managers_of(ecid)
    check("external contract department_id persisted",
          erow["department_id"] == DEPT_A_ID, str(erow["department_id"]))
    check("external contract manager persisted",
          len(emgrs) == 1 and emgrs[0]["position_id"] == POS_ID, str(emgrs))

print(f"\n===== RESULT: {len(PASS)} passed, {len(FAIL)} failed =====")
if FAIL:
    for name, detail in FAIL:
        print(f"  FAILED: {name} :: {detail}")
    sys.exit(1)
