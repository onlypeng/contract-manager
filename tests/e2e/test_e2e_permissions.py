"""Fine-grained permissions E2E: positions + department rules + menu/button enforcement."""
import json
import os
import tempfile

TMP = tempfile.mkdtemp(prefix="cm-e2e-perm-")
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
print("FINE-GRAINED PERMISSIONS E2E TEST")
print("=" * 70)

# ---------------------------------------------------------------- [A] admin bootstrap
print("\n[A] Admin bootstrap exposes catalog + full permissions")
boot = jr(client.get("/api/meta/bootstrap", headers=H))["data"]
check("permission catalog present", len(boot.get("permission_catalog", [])) == 4,
      str(len(boot.get("permission_catalog", []))))
check("data scope group present",
      any(g.get("key") == "data" for g in boot.get("permission_catalog", [])),
      str([g.get("key") for g in boot.get("permission_catalog", [])]))
admin_perms = boot["permissions"]
check("admin sees all menus", all(admin_perms["menus"].values()), str(admin_perms["menus"]))
check("admin has position manage", admin_perms["can_manage_positions"] is True, "")
check("admin keys include menu & actions",
      "menu_dashboard" in admin_perms["keys"] and "position_manage" in admin_perms["keys"], "")

# ---------------------------------------------------------------- [B] position CRUD
print("\n[B] Position CRUD")
r = client.post("/api/positions", headers=H, json={"name": ""})
check("position name required 422", r.status_code == 422, str(r.status_code))

r = client.post("/api/positions", headers=H, json={
    "name": "合同专员", "code": "CONTRACT_SPEC",
    "description": "负责相对方与合同台账维护",
    "permissions": [
        "!contract_create", "menu_counterparties", "counterparty_manage",
        "!contract_import", "!menu_approvals",
    ],
})
check("create position 200", r.status_code == 200, str(r.status_code) + " " + str(jr(r))[:200])
pos_id = jr(r).get("data", {}).get("id")

r = client.post("/api/positions", headers=H, json={"name": "合同专员"})
check("duplicate position name rejected 422", r.status_code == 422, str(r.status_code))

r = client.get("/api/positions", headers=H)
pos_items = jr(r).get("data", {}).get("items") or []
pos = next((p for p in pos_items if p["id"] == pos_id), None)
check("position listed with rules", pos is not None and "!contract_create" in pos["permissions"],
      str(pos)[:200])
check("position starts with zero users", pos and pos["user_count"] == 0, str(pos and pos["user_count"]))

r = client.put(f"/api/positions/{pos_id}", headers=H, json={
    "name": "合同专员", "code": "CONTRACT_SPEC", "description": "更新后的说明",
    "is_active": True, "sort_order": 1,
    "permissions": [
        "!contract_create", "menu_counterparties", "counterparty_manage",
        "!contract_import", "!menu_approvals",
    ],
})
check("update position 200", r.status_code == 200, str(r.status_code))

# ---------------------------------------------------------------- [C] department rules
print("\n[C] Department permission rules")
r = client.post("/api/departments", headers=H, json={
    "name": "权限测试部", "code": "PERM_DEPT", "is_active": True,
    "permissions": ["menu_groups", "group_manage", "menu_group_summary", "contract_export"],
})
check("create department with rules 200", r.status_code == 200,
      str(r.status_code) + " " + str(jr(r))[:200])
dept_id = jr(r).get("data", {}).get("id")
r = client.get(f"/api/departments/{dept_id}", headers=H)
dept = jr(r).get("data", {}).get("department") or {}
check("department detail returns rules list",
      "menu_groups" in (dept.get("permissions") or []) and "contract_export" in (dept.get("permissions") or []),
      str(dept.get("permissions")))
r = client.get("/api/departments", headers=H)
dept_row = next((d for d in (jr(r).get("data", {}).get("items") or []) if d["id"] == dept_id), None)
check("department list returns rules list",
      dept_row is not None and "group_manage" in (dept_row.get("permissions") or []),
      str(dept_row and dept_row.get("permissions")))

# ---------------------------------------------------------------- [D] user binding
print("\n[D] User bound to department + position")
r = client.post("/api/admin/users", headers=H, json={
    "username": "permuser", "display_name": "权限测试员", "password": "Pass@123",
    "role": "business", "department_id": dept_id, "position_id": 999999,
})
check("invalid position rejected 422", r.status_code == 422, str(r.status_code))

r = client.post("/api/admin/users", headers=H, json={
    "username": "permuser", "display_name": "权限测试员", "password": "Pass@123",
    "role": "business", "department_id": dept_id, "position_id": pos_id,
})
check("create user with position 200", r.status_code == 200,
      str(r.status_code) + " " + str(jr(r))[:200])
r = client.get("/api/admin/users", headers=H)
users = jr(r).get("data", {}).get("items") or []
u_row = next((u for u in users if u["username"] == "permuser"), None)
uid = u_row["id"] if u_row else None
check("user list shows position name",
      u_row is not None and u_row.get("position_name") == "合同专员",
      str(u_row and u_row.get("position_name")))

U = login("permuser", "Pass@123")
uboot = jr(client.get("/api/meta/bootstrap", headers=U))["data"]
uperms = uboot["permissions"]
check("bootstrap exposes user position",
      uboot["user"].get("position_name") == "合同专员", str(uboot["user"]))

# ---------------------------------------------------------------- [E] effective permissions
print("\n[E] Effective permissions: role → department → position")
check("role default menu dashboard kept", uperms["menus"]["dashboard"] is True, "")
check("position grants menu_counterparties", uperms["menus"]["counterparties"] is True, "")
check("department grants menu_groups", uperms["menus"]["groups"] is True, "")
check("department grants menu_group_summary", uperms["menus"]["group_summary"] is True, "")
check("position denies menu_approvals", uperms["menus"]["approvals"] is False,
      str(uperms["menus"].get("approvals")))
check("position denies contract_create (overrides role default)",
      uperms["can_create_contract"] is False, str(uperms.get("can_create_contract")))
check("position denies contract_import", uperms["can_import_contracts"] is False, "")
check("position grants counterparty_manage", uperms["can_manage_counterparties"] is True, "")
check("department grants group_manage", uperms["can_manage_groups"] is True, "")
check("department grants contract_export", uperms["can_export_contracts"] is True,
      str(uperms.get("can_export_contracts")))
check("admin menu hidden (no menu_users)",
      all(uperms["menus"][k] is False for k in ("users", "departments", "positions", "flows")),
      str(uperms["menus"]))
check("position_manage false", uperms["can_manage_positions"] is False, "")

# ---------------------------------------------------------------- [F] API enforcement
print("\n[F] Backend endpoints enforce fine-grained permissions")
r = client.post("/api/contracts", headers=U, json={})
check("denied contract_create blocks POST /contracts (403)", r.status_code == 403, str(r.status_code))
r = client.get("/api/contracts/import-template", headers=U)
check("denied contract_import blocks import-template (403)", r.status_code == 403, str(r.status_code))
r = client.get("/api/contracts/export", headers=U)
check("department-granted contract_export allows export (200)", r.status_code == 200, str(r.status_code))
r = client.get("/api/admin/users", headers=U)
check("no admin menu blocks /admin/users (403)", r.status_code == 403, str(r.status_code))
r = client.post("/api/positions", headers=U, json={"name": "拒绝岗位"})
check("no position_manage blocks POST /positions (403)", r.status_code == 403, str(r.status_code))
r = client.post("/api/counterparties", headers=U, json={"name": "权限测试相对方"})
check("position-granted counterparty_manage allows create (200)", r.status_code == 200,
      str(r.status_code) + " " + str(jr(r))[:160])
r = client.post("/api/groups", headers=U, json={"name": "权限测试分组"})
check("department-granted group_manage allows create (200)", r.status_code == 200,
      str(r.status_code) + " " + str(jr(r))[:160])

# ---------------------------------------------------------------- [G] precedence & unassign
print("\n[G] Position overrides department; revoking restores access")
# Position denies export even though department grants it.
r = client.put(f"/api/positions/{pos_id}", headers=H, json={
    "name": "合同专员", "code": "CONTRACT_SPEC", "description": "更新后的说明",
    "is_active": True, "sort_order": 1,
    "permissions": [
        "!contract_create", "menu_counterparties", "counterparty_manage",
        "!contract_import", "!menu_approvals", "!contract_export",
    ],
})
check("add contract_export deny to position 200", r.status_code == 200, str(r.status_code))
uboot = jr(client.get("/api/meta/bootstrap", headers=U))["data"]
check("position deny overrides department allow",
      uboot["permissions"]["can_export_contracts"] is False,
      str(uboot["permissions"].get("can_export_contracts")))
r = client.get("/api/contracts/export", headers=U)
check("export rejected 403 after position deny", r.status_code == 403, str(r.status_code))

# Remove the deny -> department grant applies again.
r = client.put(f"/api/positions/{pos_id}", headers=H, json={
    "name": "合同专员", "code": "CONTRACT_SPEC", "description": "更新后的说明",
    "is_active": True, "sort_order": 1,
    "permissions": ["!contract_create", "menu_counterparties", "counterparty_manage", "!contract_import"],
})
uboot = jr(client.get("/api/meta/bootstrap", headers=U))["data"]
check("removing position deny restores department grant",
      uboot["permissions"]["can_export_contracts"] is True, "")

# Toggle position inactive -> its rules no longer apply (role defaults return).
r = client.post(f"/api/positions/{pos_id}/toggle", headers=H, json={})
check("toggle position 200", r.status_code == 200, str(r.status_code))
uboot = jr(client.get("/api/meta/bootstrap", headers=U))["data"]
check("inactive position stops overriding role defaults",
      uboot["permissions"]["can_create_contract"] is True
      and uboot["permissions"]["menus"]["approvals"] is True,
      str(uboot["permissions"].get("can_create_contract")))
client.post(f"/api/positions/{pos_id}/toggle", headers=H, json={})

# Deleting a position in use is blocked.
r = client.delete(f"/api/positions/{pos_id}", headers=H)
check("delete position in use rejected 422", r.status_code == 422, str(r.status_code))
r = client.put(f"/api/admin/users/{uid}", headers=H, json={
    "display_name": "权限测试员", "role": "business",
    "department_id": dept_id, "position_id": None,
})
check("unassign position from user 200", r.status_code == 200, str(r.status_code))
r = client.delete(f"/api/positions/{pos_id}", headers=H)
check("delete unused position 200", r.status_code == 200, str(r.status_code))

print("\n" + "=" * 70)
print(f"RESULT: {len(PASS)} passed, {len(FAIL)} failed")
print("=" * 70)
if FAIL:
    for item in FAIL:
        print("FAILED:", item)
    raise SystemExit(1)
