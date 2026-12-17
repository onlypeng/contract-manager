"""系统管理员岗位 & 系统维护权限可按岗位/部门授予 的端到端测试。"""
import json
import os
import tempfile

TMP = tempfile.mkdtemp(prefix="cm-e2e-syspos-")
os.environ["DATABASE_PATH"] = os.path.join(TMP, "test.db")
os.environ["UPLOAD_FOLDER"] = os.path.join(TMP, "uploads")
os.environ["SCHEDULER_ENABLED"] = "0"
os.environ["SEED_AUTO"] = "1"
os.environ["ADMIN_PASSWORD"] = "Admin@123"

import sys  # noqa: E402
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))  # noqa: E402

from app import create_app  # noqa: E402
from app.permission_catalog import ALL_KEYS  # noqa: E402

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


def boot(token):
    r = client.get("/api/meta/bootstrap", headers=token)
    return jr(r).get("data", {})


H = login("admin", "Admin@123")

print("=" * 70)
print("SYSTEM ADMIN POSITION E2E TEST")
print("=" * 70)

# ---------------------------------------------------------------- [A] seeded position
print("\n[A] Built-in 系统管理员 position seeded & bound to admin")
r = client.get("/api/positions", headers=H)
items = jr(r).get("data", {}).get("items") or []
syspos = next((p for p in items if p.get("code") == "SYS_ADMIN"), None)
check("SYS_ADMIN position exists", syspos is not None, str([p.get("code") for p in items])[:200])
check("position is shared (no department)", syspos is not None and not syspos.get("department_id"))
sys_perms = set((syspos or {}).get("permissions") or [])
for key in (
    "menu_users", "menu_departments", "menu_positions", "menu_flows",
    "menu_dictionaries", "menu_company", "menu_email", "menu_logs",
    "user_manage", "department_manage", "position_manage", "flow_manage",
    "dict_manage", "company_manage", "email_manage", "logs_view",
):
    check(f"sysadmin package has {key}", key in sys_perms, str(sorted(sys_perms)))
check("sysadmin package is system-only (no contract keys)",
      not any(k in sys_perms for k in ("contract_create", "contract_edit",
                                       "contract_export", "menu_contracts",
                                       "payment_manage")),
      str(sorted(sys_perms)))
check("sysadmin position has admin bound", syspos is not None and syspos.get("user_count", 0) >= 1,
      str(syspos and syspos.get("user_count")))
syspos_id = syspos["id"] if syspos else None

r = client.get("/api/admin/users", headers=H)
users = jr(r).get("data", {}).get("items") or []
admin_row = next((u for u in users if u["username"] == "admin"), None)
check("admin user bound to 系统管理员 position",
      admin_row is not None and admin_row.get("position_id") == syspos_id
      and admin_row.get("position_name") == "系统管理员",
      str(admin_row and (admin_row.get("position_id"), admin_row.get("position_name"))))

b = boot(H)
check("admin bootstrap shows position_name", b.get("user", {}).get("position_name") == "系统管理员",
      str(b.get("user", {}).get("position_name")))
check("admin still holds all permission keys", len(b.get("permissions", {}).get("keys") or []) == len(ALL_KEYS),
      str(len(b.get("permissions", {}).get("keys") or [])))

# ---------------------------------------------------------------- [B] position grants system perms
print("\n[B] Non-admin granted system functions through a position")
r = client.post("/api/departments", headers=H, json={"name": "系统测试部", "code": "SYS_TEST_D", "is_active": True})
dept_id = jr(r).get("data", {}).get("id")
check("department created", bool(dept_id), str(r.status_code))

r = client.post("/api/positions", headers=H, json={
    "name": "用户管理员", "code": "USER_OPS",
    "permissions": ["menu_users", "user_manage"],
})
pos_user_ops = jr(r).get("data", {}).get("id")
check("create 用户管理员 position 200", r.status_code == 200, str(r.status_code) + str(jr(r))[:160])

r = client.post("/api/positions", headers=H, json={
    "name": "字典管理员", "code": "DICT_OPS",
    "permissions": ["menu_dictionaries", "dict_manage"],
})
pos_dict_ops = jr(r).get("data", {}).get("id")

r = client.post("/api/admin/users", headers=H, json={
    "username": "userops", "display_name": "用户管理员甲", "password": "Pass@123",
    "role": "business", "department_id": dept_id, "position_id": pos_user_ops,
})
check("create non-admin user with 用户管理员 position 200", r.status_code == 200,
      str(r.status_code) + str(jr(r))[:200])
UOPS = login("userops", "Pass@123")
b = boot(UOPS)
p = b.get("permissions", {})
check("userops sees 系统管理›用户与角色 menu", p.get("menus", {}).get("users") is True,
      str(p.get("menus")))
check("userops lacks department/dict/flow/company/email/logs menus",
      not any(p.get("menus", {}).get(k) for k in ("departments", "positions", "dictionaries", "flows", "company", "email", "logs")),
      str(p.get("menus")))
check("userops can manage users", p.get("can_manage_users") is True)
check("userops cannot manage dictionaries", p.get("can_manage_dicts") is False)
check("userops bootstrap lists only granted key set",
      "user_manage" in p.get("keys", []) and "dict_manage" not in p.get("keys", []),
      str(p.get("keys")))

r = client.get("/api/admin/users", headers=UOPS)
check("userops GET /admin/users 200", r.status_code == 200, str(r.status_code))
r = client.post("/api/admin/users", headers=UOPS, json={
    "username": "created_by_userops", "display_name": "被创建用户", "password": "Pass@123",
    "role": "viewer",
})
check("userops creates user 200", r.status_code == 200, str(r.status_code) + str(jr(r))[:160])
r = client.post("/api/dictionaries/types", headers=UOPS,
                json={"code": "userops_dict_type", "name": "用户管理员字典测试"})
check("userops POST /dictionaries/types 403 (no dict permission)", r.status_code == 403, str(r.status_code))
r = client.get("/api/settings/company", headers=UOPS)
check("userops company profile can_manage False",
      jr(r).get("data", {}).get("can_manage") is False,
      str(jr(r).get("data", {}).get("can_manage")) if r.status_code == 200 else str(r.status_code))

# admin's permission explain shows the position as source for menu_users
uid = next((u["id"] for u in users if u["username"] == "admin"), None)
r = client.get("/api/admin/users", headers=H)
uid = next(u["id"] for u in (jr(r).get("data", {}).get("items") or []) if u["username"] == "userops")
r = client.get(f"/api/admin/users/{uid}/permissions", headers=H)
exp = jr(r).get("data", {})
item = next((i for i in (exp.get("items") or []) if i.get("key") == "menu_users"), None)
check("explain userops menu_users source is 岗位允许",
      item is not None and item.get("effective") is True and "岗位允许" in item.get("source", ""),
      str(item))

# ---------------------------------------------------------------- [C] position grants partial sys package
print("\n[C] A narrower position grants only its own system function")
r = client.post("/api/admin/users", headers=H, json={
    "username": "dictops", "display_name": "字典管理员乙", "password": "Pass@123",
    "role": "business", "department_id": dept_id, "position_id": pos_dict_ops,
})
check("create dictops user 200", r.status_code == 200, str(r.status_code) + str(jr(r))[:160])
DOPS = login("dictops", "Pass@123")
b = boot(DOPS)
p = b.get("permissions", {})
check("dictops sees 数据字典 menu & has dict_manage",
      p.get("menus", {}).get("dictionaries") is True and p.get("can_manage_dicts") is True,
      str(p.get("menus")))
check("dictops cannot manage users", p.get("can_manage_users") is False)
r = client.post("/api/dictionaries/types", headers=DOPS,
                json={"code": "dictops_dict_type", "name": "字典管理员字典测试"})
check("dictops POST /dictionaries/types 200", r.status_code == 200,
      str(r.status_code) + " " + str(jr(r))[:120])
r = client.get("/api/admin/users", headers=DOPS)
check("dictops GET /admin/users 403", r.status_code == 403, str(r.status_code))

# ---------------------------------------------------------------- [D] department rule grants system perms
print("\n[D] Department rule grants system-maintenance permissions")
r = client.post("/api/departments", headers=H, json={
    "name": "流程信息部", "code": "FLOW_DEPT", "is_active": True,
    "permissions": ["menu_flows", "flow_manage", "company_manage", "menu_company"],
})
dept2 = jr(r).get("data", {}).get("id")
check("department with system rules created", r.status_code == 200, str(r.status_code))

r = client.post("/api/admin/users", headers=H, json={
    "username": "flowmember", "display_name": "流程信息员", "password": "Pass@123",
    "role": "business", "department_id": dept2,
})
check("create flowmember 200", r.status_code == 200, str(r.status_code))
FM = login("flowmember", "Pass@123")
b = boot(FM)
p = b.get("permissions", {})
check("dept member sees 审批流程 & 公司信息 menus",
      p.get("menus", {}).get("flows") is True and p.get("menus", {}).get("company") is True,
      str(p.get("menus")))
r = client.get("/api/flows", headers=FM)
check("dept member GET /flows 200", r.status_code == 200, str(r.status_code))
r = client.get("/api/settings/company", headers=FM)
check("dept member company can_manage True",
      r.status_code == 200 and jr(r).get("data", {}).get("can_manage") is True,
      str(jr(r).get("data", {}).get("can_manage")) if r.status_code == 200 else str(r.status_code))
r = client.get("/api/admin/users", headers=FM)
check("dept member GET /admin/users 403 (not granted)", r.status_code == 403, str(r.status_code))

# ---------------------------------------------------------------- [E] non-admin speaking as 系统管理员 position
print("\n[E] Non-admin with 系统管理员 position performs full system maintenance")
r = client.post("/api/admin/users", headers=H, json={
    "username": "ops2", "display_name": "运维管理员", "password": "Pass@123",
    "role": "viewer", "department_id": dept_id, "position_id": syspos_id,
})
check("create ops2 user with SYS_ADMIN position 200", r.status_code == 200,
      str(r.status_code) + str(jr(r))[:200])
OPS = login("ops2", "Pass@123")
b = boot(OPS)
p = b.get("permissions", {})
check("ops2 bootstrap position_name is 系统管理员",
      b.get("user", {}).get("position_name") == "系统管理员", str(b.get("user", {}).get("position_name")))
for key in ("can_manage_users", "can_manage_departments", "can_manage_positions",
            "can_manage_flows", "can_manage_dicts", "can_manage_company",
            "can_manage_email", "can_view_logs"):
    check(f"ops2 holds {key}", p.get(key) is True, str(p.get(key)))
check("ops2 role stays viewer (not admin)",
      b.get("user", {}).get("role") == "viewer" and p.get("is_admin") is False,
      str((b.get("user", {}).get("role"), p.get("is_admin"))))
check("ops2 has no contract_create key",
      "contract_create" not in p.get("keys", []),
      str([k for k in p.get("keys", []) if k.startswith("contract_")]))
r = client.get("/api/admin/users", headers=OPS)
check("ops2 GET /admin/users 200", r.status_code == 200, str(r.status_code))
r = client.post("/api/dictionaries/types", headers=OPS,
                json={"code": "ops2_dict_type", "name": "系统管理员字典测试"})
check("ops2 POST /dictionaries/types 200", r.status_code == 200,
      str(r.status_code) + " " + str(jr(r))[:120])
r = client.get("/api/flows", headers=OPS)
check("ops2 GET /flows 200", r.status_code == 200, str(r.status_code))
r = client.post("/api/contracts", headers=OPS, json={"title": "x"})
check("ops2 POST /contracts 403 (no contract_create)", r.status_code == 403, str(r.status_code))

# ---------------------------------------------------------------- [F] plain business user still blocked
print("\n[F] Plain business user has no system permissions")
r = client.post("/api/admin/users", headers=H, json={
    "username": "plainbiz", "display_name": "普通业务员", "password": "Pass@123",
    "role": "business", "department_id": dept_id,
})
check("create plainbiz 200", r.status_code == 200, str(r.status_code))
PB = login("plainbiz", "Pass@123")
b = boot(PB)
p = b.get("permissions", {})
check("plainbiz has no system menus",
      not any(p.get("menus", {}).get(k) for k in ("users", "departments", "positions", "flows", "dictionaries", "company", "email", "logs")),
      str(p.get("menus")))
r = client.get("/api/admin/users", headers=PB)
check("plainbiz GET /admin/users 403", r.status_code == 403, str(r.status_code))
r = client.post("/api/dictionaries/types", headers=PB,
                json={"code": "plainbiz_dict_type", "name": "无权限字典测试"})
check("plainbiz POST /dictionaries/types 403", r.status_code == 403, str(r.status_code))

# ---------------------------------------------------------------- [G] idempotent reseed
print("\n[G] Re-running init_db keeps the single 系统管理员 position and binding")
r = client.get("/api/positions", headers=H)
before = [p for p in (jr(r).get("data", {}).get("items") or []) if p.get("code") == "SYS_ADMIN"]
with app.app_context():
    from app.db import init_db
    init_db(app)
r = client.get("/api/positions", headers=H)
after = [p for p in (jr(r).get("data", {}).get("items") or []) if p.get("code") == "SYS_ADMIN"]
check("still exactly one SYS_ADMIN position after re-init",
      len(before) == 1 and len(after) == 1 and before[0]["id"] == after[0]["id"],
      f"{len(before)} -> {len(after)}")
r = client.get("/api/admin/users", headers=H)
admin_row = next((u for u in (jr(r).get("data", {}).get("items") or []) if u["username"] == "admin"), None)
check("admin still bound after re-init", admin_row and admin_row.get("position_id") == syspos_id,
      str(admin_row and admin_row.get("position_id")))

print("\n" + "=" * 70)
print(f"RESULT: {len(PASS)} passed, {len(FAIL)} failed")
if FAIL:
    for name in FAIL:
        print("  FAILED:", name)
print("=" * 70)
raise SystemExit(1 if FAIL else 0)
