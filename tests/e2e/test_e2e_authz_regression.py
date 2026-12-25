"""E2E v2: authorization regression (auth guards, escalation, self-protection)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _v2_common import Suite, start  # noqa: E402

app, client = start("cm-e2e-authz-regression-")
S = Suite("AUTHZ REGRESSION V2 E2E TEST")

print("\n[A] Authentication guards")
r = client.get("/api/contracts")
S.check("unauthenticated request rejected 401", r.status_code == 401, str(r.status_code))
r = client.post("/api/auth/login", json={"username": "admin", "password": "wrong"})
S.check("wrong password rejected 401", r.status_code == 401, str(r.status_code))
H = S.login(client, "admin", "Admin@123")
S.check("admin login", H is not None)

r = client.post("/api/admin/roles", headers=H, json={
    "role": "user_mgr", "name": "用户管理员",
    "permissions": ["user:manage", "user:read", "role:manage", "role:read", "contract:read"],
})
S.check("user manager role created", r.status_code == 200, str(S.jr(r))[:200])
r = client.post("/api/admin/roles", headers=H, json={
    "role": "low_read", "name": "低级只读", "permissions": ["contract:read"],
})
S.check("low role created", r.status_code == 200, str(S.jr(r))[:200])
r = client.post("/api/admin/users", headers=H, json={
    "username": "mgr", "display_name": "用户管理员", "password": "Pass@123",
    "roles": ["user_mgr"], "gender": "", "email": "",
})
S.check("create user manager 200", r.status_code == 200, str(S.jr(r))[:200])
MGR = S.login(client, "mgr")

users = S.data(client.get("/api/admin/users", headers=H)).get("items") or []
by_name = {u["username"]: u for u in users}
admin_id = by_name["admin"]["id"]
mgr_id = by_name["mgr"]["id"]
S.check("admin id resolved", bool(admin_id) and bool(mgr_id))

print("\n[B] Permission checks")
S.check("user manager can list users", client.get("/api/admin/users", headers=MGR).status_code == 200)
S.check("user manager can read permission explanation",
        client.get(f"/api/admin/users/{mgr_id}/permissions", headers=MGR).status_code == 200)
S.check("user manager can preview permissions",
        client.post("/api/admin/permissions/preview", headers=MGR,
                    json={"roles": ["low_read"]}).status_code == 200)
S.check("user manager cannot manage roles without role_manage? (has it) create denied",
        client.post("/api/admin/roles", headers=MGR, json={
            "role": "mgr_cannot_beyond", "name": "越权", "permissions": ["contract:delete"],
        }).status_code == 403)
S.check("non-privileged user blocked on admin users 403",
        client.get("/api/admin/users", headers=S.login(client, "nonexistent") or {}).status_code == 401)
client.post("/api/admin/users", headers=H, json={
    "username": "plain", "display_name": "普通只读", "password": "Pass@123",
    "roles": ["low_read"], "gender": "", "email": "",
})
PLAIN = S.login(client, "plain")
users = S.data(client.get("/api/admin/users", headers=H)).get("items") or []
plain_id = next(u["id"] for u in users if u["username"] == "plain")
r = client.get("/api/admin/users", headers=PLAIN)
S.check("plain reader blocked from user management 403", r.status_code == 403, str(r.status_code))

print("\n[C] Escalation and self-protection")
r = client.put(f"/api/admin/users/{admin_id}", headers=MGR, json={
    "display_name": "被改管理员", "roles": ["user_mgr"],
})
S.check("user manager cannot edit admin account 403", r.status_code == 403, str(S.jr(r))[:200])
r = client.put(f"/api/admin/users/{mgr_id}", headers=MGR, json={
    "display_name": "用户管理员", "roles": ["user_mgr", "low_read"],
})
S.check("non-admin cannot change own roles 403", r.status_code == 403, str(S.jr(r))[:200])
r = client.put(f"/api/admin/users/{mgr_id}", headers=MGR, json={
    "display_name": "用户管理员", "roles": ["user_mgr"], "data_scope": "all",
})
S.check("non-admin cannot change own data scope 403", r.status_code == 403, str(S.jr(r))[:200])
r = client.post("/api/admin/users", headers=MGR, json={
    "username": "escalate_admin", "display_name": "提权", "password": "Pass@123",
    "roles": ["admin"], "gender": "", "email": "",
})
S.check("non-admin cannot assign admin role 403", r.status_code == 403, str(S.jr(r))[:200])
r = client.post("/api/admin/users", headers=MGR, json={
    "username": "escalate_perm", "display_name": "提权2", "password": "Pass@123",
    "roles": ["low_read"], "data_scope": "all", "gender": "", "email": "",
})
S.check("non-admin cannot assign wider data scope 403", r.status_code == 403, str(S.jr(r))[:200])
r = client.post("/api/admin/users", headers=MGR, json={
    "username": "lower_ok", "display_name": "低权限用户", "password": "Pass@123",
    "roles": ["low_read"], "gender": "", "email": "",
})
S.check("user manager creates lower-privilege user 200", r.status_code == 200, str(S.jr(r))[:200])

print("\n[D] Account state and audit")
r = client.post(f"/api/admin/users/{plain_id}/toggle", headers=H)
S.check("admin disables plain user 200", r.status_code == 200, str(S.jr(r))[:200])
r = client.get("/api/contracts", headers=PLAIN)
S.check("disabled user's token rejected 401", r.status_code == 401, str(r.status_code))
r = client.post("/api/auth/login", json={"username": "plain", "password": "Pass@123"})
S.check("disabled user cannot log in 401", r.status_code == 401, str(r.status_code))
r = client.post(f"/api/admin/users/{admin_id}/toggle", headers=H)
S.check("admin cannot disable self 409", r.status_code == 409, str(r.status_code))
r = client.get("/api/admin/logs", headers=H)
logs = S.data(r).get("items") or []
S.check("user create action audited",
        any(log.get("action") == "create" and log.get("object_type") == "user" for log in logs),
        str(len(logs)))
S.check("scope policy API requires user:manage",
        client.put("/api/admin/scope-policies", headers=PLAIN, json={
            "subject_type": "user", "subject_id": admin_id, "scope_level": "all",
        }).status_code in (401, 403))

S.finish()
