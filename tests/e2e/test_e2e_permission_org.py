"""E2E v2: permission preview/explain and org relations."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _v2_common import Suite, start  # noqa: E402

app, client = start("cm-e2e-perm-org-")
S = Suite("PERMISSION ORG & PREVIEW V2 E2E TEST")
H = S.login(client, "admin", "Admin@123")
S.check("admin login", H is not None)

print("\n[A] Org fixtures")
root = S.data(client.post("/api/departments", headers=H, json={
    "name": "总部", "code": "HQ", "is_active": True, "data_scope": "department_tree",
})).get("id")
child = S.data(client.post("/api/departments", headers=H, json={
    "name": "子部门", "code": "SUB", "parent_id": root, "is_active": True,
})).get("id")
pos = S.data(client.post("/api/positions", headers=H, json={
    "name": "法务专员", "code": "LEGAL_STAFF", "scope": "department",
    "department_id": root, "data_scope": "all", "data_scope": "all",
})).get("id")
S.check("departments and position created", all([root, child, pos]), str((root, child, pos)))

print("\n[B] Preview endpoint (roles + data scope only)")
r = client.post("/api/admin/permissions/preview", headers=H, json={
    "roles": ["legal"], "department_id": root, "position_id": pos,
    "data_scope": "department",
})
exp = S.data(r)
S.check("preview endpoint 200", r.status_code == 200, str(S.jr(r))[:200])
keys = set(exp.get("effective_keys") or [])
S.check("preview effective keys use new catalog keys",
        "contract:read" in keys and "contract:update" in keys, str(sorted(keys))[:200])
S.check("preview items cover whole new catalog",
        len(exp.get("items") or []) == exp.get("total") and exp.get("total") > 30,
        str(exp.get("total")))
S.check("preview reports requested data_scope",
        exp.get("data_scope") == "department", str(exp.get("data_scope")))
S.check("preview includes department path",
        (exp.get("department_path") or [])[-1:] == ["总部"], str(exp.get("department_path")))
S.check("preview has no legacy legacy_keys payload", "legacy_keys" not in exp)

r = client.post("/api/admin/permissions/preview", headers=H, json={
    "roles": ["business"], "department_id": child,
})
exp2 = S.data(r)
S.check("preview without explicit scope resolves department policy",
        exp2.get("data_scope") == "department_tree"
        and exp2.get("data_scope_source") == "部门数据范围",
        str((exp2.get("data_scope"), exp2.get("data_scope_source"))))

r = client.post("/api/admin/permissions/preview", headers=H, json={
    "roles": ["viewer"], "data_scope": "invalid",
})
S.check("preview invalid data_scope 422", r.status_code == 422, str(r.status_code))
r = client.post("/api/admin/permissions/preview", headers=H, json={
    "roles": ["viewer"], "permissions": ["contract:create"],
})
S.check("preview rejects legacy rule fields 422", r.status_code == 422, str(S.jr(r))[:200])

print("\n[C] User permission explanation")
client.post("/api/admin/roles", headers=H, json={
    "role": "reader_org", "name": "组织只读",
    "permissions": ["contract:read", "user:read"],
})
r = client.post("/api/admin/users", headers=H, json={
    "username": "org_user", "display_name": "组织用户", "password": "Pass@123",
    "roles": ["reader_org"], "department_id": child, "position_id": pos,
    "data_scope": "all", "gender": "", "email": "",
})
S.check("create user with dept/position/scope 200", r.status_code == 200, str(S.jr(r))[:200])
users = S.data(client.get("/api/admin/users", headers=H)).get("items") or []
uid = next((u["id"] for u in users if u["username"] == "org_user"), None)
r = client.get(f"/api/admin/users/{uid}/permissions", headers=H)
exp_user = S.data(r)
S.check("user permission explain 200", r.status_code == 200, str(S.jr(r))[:200])
S.check("explain lists roles and user data scope",
        exp_user.get("roles") == ["reader_org"]
        and exp_user.get("data_scope") == "all"
        and "contract:read" in (exp_user.get("effective_keys") or []),
        str({k: exp_user.get(k) for k in ("roles", "data_scope")}))
S.check("explain source is role-layer only",
        all(item["source"] in ("角色", "未授予") for item in (exp_user.get("items") or [])),
        str({item["source"] for item in (exp_user.get("items") or [])}))

r = client.get(f"/api/admin/users/{uid}", headers=H)
detail = S.data(r).get("user") or {}
S.check("user detail exposes data_scope and empty personal permissions",
        detail.get("data_scope") == "all" and detail.get("permissions") == [],
        str((detail.get("data_scope"), detail.get("permissions"))))
r = client.get("/api/admin/scope-policies", headers=H)
items = S.data(r).get("items") or []
S.check("scope policies list contains dept/pos/user policies",
        {i["subject_type"] for i in items} >= {"department", "position", "user"},
        str({i["subject_type"] for i in items}))
S.check("scope policies list resolves target names",
        all(item.get("target_name") for item in items), str(items)[:200])

S.finish()
