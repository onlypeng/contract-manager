"""Org relations & permission preview E2E: dept-owned positions, personal rules, explain API."""
import json
import os
import tempfile

TMP = tempfile.mkdtemp(prefix="cm-e2e-org-")
os.environ["DATABASE_PATH"] = os.path.join(TMP, "test.db")
os.environ["UPLOAD_FOLDER"] = os.path.join(TMP, "uploads")
os.environ["SCHEDULER_ENABLED"] = "0"
os.environ["SEED_AUTO"] = "1"
os.environ["ADMIN_PASSWORD"] = "Admin@123"

import sys  # noqa: E402
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))  # noqa: E402

from app import create_app  # noqa: E402
from app.permission_catalog import PERMISSIONS  # noqa: E402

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
print("ORG RELATIONS & PERMISSION PREVIEW E2E TEST")
print("=" * 70)

# ---------------------------------------------------------------- setup departments
print("\n[A] Department-owned positions")
r = client.post("/api/departments", headers=H, json={"name": "组织测试部A", "code": "ORG_A", "is_active": True})
dept_a = jr(r).get("data", {}).get("id")
r = client.post("/api/departments", headers=H, json={"name": "组织测试部B", "code": "ORG_B", "is_active": True})
dept_b = jr(r).get("data", {}).get("id")
check("departments created", bool(dept_a and dept_b), f"{dept_a} {dept_b}")

r = client.post("/api/positions", headers=H, json={
    "name": "组织测试专员", "code": "ORG_SPEC", "department_id": dept_a,
    "permissions": ["!contract_export"],
})
pos_a = jr(r).get("data", {}).get("id")
check("create department-owned position 200", r.status_code == 200,
      str(r.status_code) + " " + str(jr(r))[:160])

r = client.post("/api/positions", headers=H, json={"name": "组织测试通用岗", "code": "ORG_GEN"})
pos_gen = jr(r).get("data", {}).get("id")
check("create shared position 200", r.status_code == 200, str(r.status_code))

r = client.get("/api/positions", headers=H)
items = jr(r).get("data", {}).get("items") or []
pa = next((p for p in items if p["id"] == pos_a), None)
pg = next((p for p in items if p["id"] == pos_gen), None)
check("position exposes department_id + name",
      pa is not None and pa.get("department_id") == dept_a and pa.get("department_name") == "组织测试部A",
      str(pa and (pa.get("department_id"), pa.get("department_name"))))
check("shared position has null department", pg is not None and pg.get("department_id") is None, "")

r = client.get("/api/departments", headers=H)
drow = next((d for d in (jr(r).get("data", {}).get("items") or []) if d["id"] == dept_a), None)
check("department list includes position_count", drow is not None and drow.get("position_count") == 1,
      str(drow and drow.get("position_count")))

# ---------------------------------------------------------------- [B] user binding consistency
print("\n[B] User department / position consistency")
r = client.post("/api/admin/users", headers=H, json={
    "username": "orgua", "display_name": "组织用户A", "password": "Pass@123",
    "role": "business", "department_id": dept_a, "position_id": pos_a,
    "permissions": [],
})
check("user in matching dept + position 200", r.status_code == 200,
      str(r.status_code) + " " + str(jr(r))[:200])
r = client.get("/api/admin/users", headers=H)
urow = next((u for u in (jr(r).get("data", {}).get("items") or []) if u["username"] == "orgua"), None)
uid_a = urow["id"] if urow else None
check("user list keeps position & permissions",
      urow is not None and urow.get("position_name") == "组织测试专员"
      and urow.get("permissions") == [], str(urow and (urow.get("position_name"), urow.get("permissions"))))

r = client.post("/api/admin/users", headers=H, json={
    "username": "orgub", "display_name": "组织用户B", "password": "Pass@123",
    "role": "business", "department_id": dept_b, "position_id": pos_a,
})
check("position from another department rejected 422", r.status_code == 422,
      str(r.status_code) + " " + str(jr(r))[:200])

r = client.post("/api/admin/users", headers=H, json={
    "username": "orgub", "display_name": "组织用户B", "password": "Pass@123",
    "role": "business", "department_id": dept_b, "position_id": pos_gen,
})
check("shared position usable in any department 200", r.status_code == 200,
      str(r.status_code) + " " + str(jr(r))[:200])

r = client.put(f"/api/positions/{pos_a}", headers=H, json={
    "name": "组织测试专员", "code": "ORG_SPEC", "department_id": dept_b,
    "is_active": True, "sort_order": 0, "permissions": ["!contract_export"],
})
check("changing position department with mismatched users rejected 422",
      r.status_code == 422, str(r.status_code) + " " + str(jr(r))[:200])

# ---------------------------------------------------------------- [C] personal override layer
print("\n[C] Personal permission overrides (highest priority)")
# Position denies contract_export; personal rule re-allows it.
r = client.put(f"/api/admin/users/{uid_a}", headers=H, json={
    "display_name": "组织用户A", "role": "business",
    "department_id": dept_a, "position_id": pos_a,
    "permissions": ["contract_export", "!contract_create", "menu_logs"],
})
check("update user with personal rules 200", r.status_code == 200,
      str(r.status_code) + " " + str(jr(r))[:200])

UA = login("orgua", "Pass@123")
boot = jr(client.get("/api/meta/bootstrap", headers=UA))["data"]
perms = boot["permissions"]
check("personal allow overrides position deny (export true)",
      perms["can_export_contracts"] is True, str(perms.get("can_export_contracts")))
check("personal deny removes role default (create false)",
      perms["can_create_contract"] is False, str(perms.get("can_create_contract")))
check("personal grant unlocks menu_logs", perms["menus"]["logs"] is True,
      str(perms["menus"].get("logs")))
check("bootstrap user carries personal rule count? (not required) keys list",
      isinstance(perms.get("keys"), list) and len(perms["keys"]) > 0, "")

r = client.post("/api/contracts", headers=UA, json={})
check("personal deny enforced on API (403)", r.status_code == 403, str(r.status_code))
r = client.get("/api/contracts/export", headers=UA)
check("personal allow enforced on API (200)", r.status_code == 200, str(r.status_code))

# ---------------------------------------------------------------- [D] explanation APIs
print("\n[D] Permission explain / preview APIs")
r = client.get(f"/api/admin/users/{uid_a}/permissions", headers=H)
exp = jr(r).get("data") or {}
check("user permissions explain 200", r.status_code == 200, str(r.status_code))
check("explain returns all catalog items", len(exp.get("items") or []) == len(PERMISSIONS),
      str(len(exp.get("items") or [])))
check("explain effective count matches keys",
      exp.get("effective_count") == len(exp.get("effective_keys") or []),
      f"{exp.get('effective_count')} vs {len(exp.get('effective_keys') or [])}")
by_key = {item["key"]: item for item in exp.get("items") or []}
check("contract_export attributed to personal allow",
      by_key.get("contract_export", {}).get("effective") is True
      and by_key.get("contract_export", {}).get("source") == "个人允许",
      str(by_key.get("contract_export")))
check("contract_create attributed to personal deny",
      by_key.get("contract_create", {}).get("effective") is False
      and by_key.get("contract_create", {}).get("source") == "个人禁止",
      str(by_key.get("contract_create")))
check("menu_logs attributed to personal allow",
      by_key.get("menu_logs", {}).get("effective") is True
      and by_key.get("menu_logs", {}).get("source") == "个人允许",
      str(by_key.get("menu_logs")))

# Simulate unsaved edits with explicit rule overrides.
r = client.post("/api/admin/permissions/preview", headers=H, json={
    "role": "business", "department_id": dept_a, "position_id": pos_gen,
    "permissions": [],
    "department_permissions": ["menu_logs"],
    "position_permissions": ["!menu_logs", "menu_counterparties"],
})
prev = jr(r).get("data") or {}
pby = {item["key"]: item for item in prev.get("items") or []}
check("preview endpoint 200", r.status_code == 200, str(r.status_code))
check("preview: position deny overrides department allow",
      pby.get("menu_logs", {}).get("effective") is False
      and pby.get("menu_logs", {}).get("source") == "岗位禁止",
      str(pby.get("menu_logs")))
check("preview: position allow grants menu",
      pby.get("menu_counterparties", {}).get("effective") is True
      and pby.get("menu_counterparties", {}).get("source") == "岗位允许",
      str(pby.get("menu_counterparties")))

# ---------------------------------------------------------------- [E] department deletion moves positions
print("\n[E] Deleting a department releases its positions to shared")
r = client.post("/api/departments", headers=H, json={"name": "临时组织测试部", "code": "ORG_TMP", "is_active": True})
dept_tmp = jr(r).get("data", {}).get("id")
r = client.post("/api/positions", headers=H, json={"name": "临时测试岗", "code": "ORG_TMP_POS", "department_id": dept_tmp})
pos_tmp = jr(r).get("data", {}).get("id")
r = client.delete(f"/api/departments/{dept_tmp}", headers=H, json={"migrate_to": "__none__"})
check("delete department with only a position 200", r.status_code == 200,
      str(r.status_code) + " " + str(jr(r))[:200])
r = client.get("/api/positions", headers=H)
pt = next((p for p in (jr(r).get("data", {}).get("items") or []) if p["id"] == pos_tmp), None)
check("position becomes shared after department removal", pt is not None and pt.get("department_id") is None,
      str(pt and pt.get("department_id")))

print("\n" + "=" * 70)
print(f"RESULT: {len(PASS)} passed, {len(FAIL)} failed")
print("=" * 70)
if FAIL:
    for item in FAIL:
        print("FAILED:", item)
    raise SystemExit(1)
