"""E2E v2: system_admin role and organisational SYS_ADMIN position."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _v2_common import Suite, start  # noqa: E402

app, client = start("cm-e2e-system-pos-")
S = Suite("SYSTEM ADMIN ROLE & POSITION V2 E2E TEST")
H = S.login(client, "admin", "Admin@123")
S.check("admin login", H is not None)

print("\n[A] Built-in system_admin role")
r = client.get("/api/admin/roles", headers=H)
rows = S.data(r).get("items") or []
sys_role = next((row for row in rows if row["role"] == "system_admin"), None)
S.check("system_admin role exists and is builtin",
        sys_role is not None and sys_role.get("is_builtin") is True, str(sys_role)[:200])
perms = set((sys_role or {}).get("permissions") or [])
S.check("system_admin role carries system maintenance keys",
        {"user:manage", "role:manage", "department:manage", "position:manage",
         "flow:manage", "dictionary:manage", "company:manage", "email:manage",
         "logs:read", "system:upgrade"} <= perms, str(sorted(perms)))

print("\n[B] SYS_ADMIN position is org-only")
positions = S.data(client.get("/api/positions", headers=H)).get("items") or []
sys_pos = next((p for p in positions if p.get("code") == "SYS_ADMIN"), None)
S.check("SYS_ADMIN position seeded as independent",
        sys_pos is not None and sys_pos.get("scope") == "independent", str(sys_pos)[:200])
S.check("SYS_ADMIN position carries no functional permissions",
        sys_pos is not None and (sys_pos.get("permissions") or []) == [],
        str((sys_pos or {}).get("permissions")))
S.check("position list exposes data_scope field",
        sys_pos is not None and "data_scope" in sys_pos, str((sys_pos or {}).keys()))

print("\n[C] Functional access follows roles, not position")
r = client.post("/api/admin/users", headers=H, json={
    "username": "sysops", "display_name": "系统运维", "password": "Pass@123",
    "roles": ["system_admin"], "position_id": (sys_pos or {}).get("id"),
    "gender": "", "email": "",
})
S.check("create user with system_admin role 200", r.status_code == 200, str(S.jr(r))[:200])
SO = S.login(client, "sysops")
boot = S.data(client.get("/api/meta/bootstrap", headers=SO))
keys = set((boot.get("permissions") or {}).get("keys") or [])
S.check("system_admin user bootstrap has system keys but no business admin keys",
        "user:manage" in keys and "contract:create" not in keys, str(sorted(keys))[:200])
S.check("system_admin user can query users", client.get("/api/admin/users", headers=SO).status_code == 200)
S.check("system_admin user can query flows", client.get("/api/flows", headers=SO).status_code == 200)
S.check("system_admin user can query dictionaries",
        client.get("/api/dictionaries", headers=SO).status_code == 200)
S.check("system_admin user cannot create contracts",
        client.post("/api/contracts", headers=SO, json={}).status_code == 403)

# Holding the SYS_ADMIN position alone grants nothing.
client.post("/api/admin/users", headers=H, json={
    "username": "pos_only", "display_name": "仅岗位", "password": "Pass@123",
    "roles": ["viewer"], "position_id": (sys_pos or {}).get("id"),
    "gender": "", "email": "",
})
PO = S.login(client, "pos_only")
r = client.get("/api/admin/users", headers=PO)
S.check("position without role grants no system permissions", r.status_code == 403, str(r.status_code))

print("\n[D] Admin remains wildcard")
admin_boot = S.data(client.get("/api/meta/bootstrap", headers=H))
admin_keys = set((admin_boot.get("permissions") or {}).get("keys") or [])
S.check("admin owns both system and business keys",
        {"user:manage", "contract:manage_all", "system:upgrade"} <= admin_keys)
S.check("admin has all data scope", admin_boot["permissions"].get("data_scope") == "all")

S.finish()
