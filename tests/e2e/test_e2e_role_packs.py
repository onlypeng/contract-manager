"""E2E v2: role permission packs (functional only, multi-role union, positive-only)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _v2_common import Suite, start  # noqa: E402

app, client = start("cm-e2e-role-packs-")
S = Suite("ROLE PACKS V2 E2E TEST")
H = S.login(client, "admin", "Admin@123")
S.check("admin login", H is not None)

print("\n[A] Built-in roles and protections")
r = client.get("/api/admin/roles", headers=H)
rows = S.data(r).get("items") or []
codes = [row["role"] for row in rows]
S.check("built-in roles exist including system_admin",
        {"admin", "system_admin", "legal", "business", "approver", "viewer"} <= set(codes),
        str(codes))
admin_row = next((row for row in rows if row["role"] == "admin"), {})
S.check("admin role is builtin wildcard", admin_row.get("is_builtin") is True, str(admin_row))
sys_row = next((row for row in rows if row["role"] == "system_admin"), {})
S.check("system_admin role carries system keys",
        "user:manage" in (sys_row.get("permissions") or [])
        and "system:upgrade" in (sys_row.get("permissions") or []),
        str(sys_row.get("permissions")))

r = client.post("/api/admin/roles", headers=H, json={
    "role": "auditor", "name": "审计员",
    "permissions": ["contract:read", "contract:export"],
})
S.check("create custom role 200", r.status_code == 200, str(S.jr(r))[:200])
r = client.post("/api/admin/roles", headers=H, json={
    "role": "auditor", "name": "重复", "permissions": ["contract:read"],
})
S.check("duplicate role code rejected 422", r.status_code == 422, str(r.status_code))
r = client.post("/api/admin/roles", headers=H, json={
    "role": "BadCode!", "name": "非法", "permissions": ["contract:read"],
})
S.check("invalid role code rejected 422", r.status_code == 422, str(r.status_code))
r = client.post("/api/admin/roles", headers=H, json={
    "role": "deny_role", "name": "禁止", "permissions": ["!contract:read"],
})
S.check("role pack rejects deny rules 422", r.status_code == 422, str(r.status_code))
r = client.post("/api/admin/roles", headers=H, json={
    "role": "legacy_role", "name": "旧键", "permissions": ["contract_read", "menu_contracts"],
})
S.check("role pack rejects old/unknown keys 422", r.status_code == 422, str(S.jr(r))[:200])
r = client.post("/api/admin/roles", headers=H, json={
    "role": "scope_role", "name": "范围", "permissions": ["data_scope_all"],
})
S.check("role pack rejects data_scope keys 422", r.status_code == 422, str(S.jr(r))[:200])
r = client.put("/api/admin/roles/admin", headers=H, json={"is_active": False})
S.check("admin role cannot be disabled 422", r.status_code == 422, str(r.status_code))
r = client.delete("/api/admin/roles/system_admin", headers=H)
S.check("built-in role cannot be deleted 409", r.status_code == 409, str(r.status_code))

print("\n[B] Multi-role user union and implication closure")
client.post("/api/admin/roles", headers=H, json={
    "role": "tag_role", "name": "标签角色", "permissions": ["tag:manage"],
})
r = client.post("/api/admin/users", headers=H, json={
    "username": "multi", "display_name": "多角色", "password": "Pass@123",
    "roles": ["auditor", "tag_role"], "gender": "", "email": "",
})
S.check("create user with two roles 200", r.status_code == 200, str(S.jr(r))[:200])
users = S.data(client.get("/api/admin/users", headers=H)).get("items") or []
row = next((u for u in users if u["username"] == "multi"), {})
S.check("user persists roles array and primary legacy role",
        set(row.get("roles") or []) == {"auditor", "tag_role"}
        and row.get("role") == "auditor", str(row)[:200])
U = S.login(client, "multi")
boot = S.data(client.get("/api/meta/bootstrap", headers=U))
keys = set((boot.get("permissions") or {}).get("keys") or [])
S.check("effective keys are union of role packs",
        {"contract:read", "contract:export", "tag:manage", "tag:read"} <= keys,
        str(sorted(keys)))
S.check("bootstrap exposes new-only keys without legacy payload",
        "menus" not in boot.get("permissions", {})
        and "menu_contracts" not in keys, str(sorted(keys)))
r = client.put("/api/admin/roles/auditor", headers=H, json={
    "name": "审计员", "permissions": ["contract:read", "contract:export", "logs:read"],
})
S.check("update role pack 200", r.status_code == 200, str(S.jr(r))[:200])
boot2 = S.data(client.get("/api/meta/bootstrap", headers=U))
S.check("role update takes effect immediately",
        "logs:read" in (boot2.get("permissions", {}).get("keys") or []))
r = client.put("/api/admin/roles/tag_role", headers=H, json={
    "name": "标签角色", "permissions": ["tag:manage"], "is_active": False,
})
S.check("disable role pack 200", r.status_code == 200, str(S.jr(r))[:200])
boot3 = S.data(client.get("/api/meta/bootstrap", headers=U))
keys3 = set((boot3.get("permissions") or {}).get("keys") or [])
S.check("disabled role stops contributing permissions",
        "tag:manage" not in keys3 and "tag:read" not in keys3, str(sorted(keys3)))

print("\n[C] Escalation guard for role packs")
client.post("/api/admin/roles", headers=H, json={
    "role": "user_manager", "name": "用户管理器",
    "permissions": ["user:manage", "role:manage", "contract:read"],
})
client.post("/api/admin/users", headers=H, json={
    "username": "role_mgr", "display_name": "角色管理员", "password": "Pass@123",
    "roles": ["user_manager"], "gender": "", "email": "",
})
UM = S.login(client, "role_mgr")
r = client.post("/api/admin/roles", headers=UM, json={
    "role": "too_powerful", "name": "越权角色", "permissions": ["contract:delete"],
})
S.check("non-admin cannot grant role key beyond own 403", r.status_code == 403, str(S.jr(r))[:200])
r = client.post("/api/admin/roles", headers=UM, json={
    "role": "own_level", "name": "同级角色", "permissions": ["contract:read", "user:read"],
})
S.check("non-admin creates role within own keys 200", r.status_code == 200, str(S.jr(r))[:200])

S.finish()
