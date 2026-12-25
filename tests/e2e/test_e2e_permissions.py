"""E2E v2: functional permission enforcement (roles only, no old rule layers)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _v2_common import Suite, start  # noqa: E402

app, client = start("cm-e2e-perm-")
S = Suite("PERMISSIONS V2 E2E TEST")
H = S.login(client, "admin", "Admin@123")
S.check("admin login", H is not None)

print("\n[A] Catalog and bootstrap")
boot = S.data(client.get("/api/meta/bootstrap", headers=H))
catalog = boot.get("permission_catalog") or []
catalog_keys = [item["key"] for g in catalog for item in g["items"]]
S.check("catalog has four functional groups",
        [g["key"] for g in catalog] == ["contract", "master", "org", "system"],
        str([g["key"] for g in catalog]))
S.check("catalog keys use resource:action",
        catalog_keys and all(":" in key for key in catalog_keys), str(catalog_keys[:5]))
S.check("catalog contains no menu/data_scope keys",
        not any(k.startswith("menu_") or k.startswith("data_scope_") for k in catalog_keys))
admin_keys = set((boot.get("permissions") or {}).get("keys") or [])
S.check("admin holds all catalog keys", set(catalog_keys) <= admin_keys)
S.check("bootstrap drops legacy permission aliases",
        "menus" not in boot.get("permissions", {}) and "menu_contracts" not in admin_keys)

print("\n[B] Role-based endpoint enforcement")
dept = S.data(client.post("/api/departments", headers=H, json={
    "name": "权限测试部", "code": "PERM_DEPT", "is_active": True,
})).get("id")
S.check("department created without permission rules", bool(dept))

# A user with viewer role cannot create contracts.
client.post("/api/admin/users", headers=H, json={
    "username": "viewer1", "display_name": "只读用户", "password": "Pass@123",
    "roles": ["viewer"], "department_id": dept, "gender": "", "email": "",
})
V = S.login(client, "viewer1")
S.check("viewer role has contract:read",
        "contract:read" in (S.data(client.get("/api/meta/bootstrap", headers=V))
                            .get("permissions", {}).get("keys") or []))
r = client.post("/api/contracts", headers=V, json={})
S.check("viewer without contract:create blocked 403", r.status_code == 403, str(r.status_code))

client.post("/api/admin/roles", headers=H, json={
    "role": "creator", "name": "合同创建者",
    "permissions": ["contract:read", "contract:create"],
})
client.post("/api/admin/users", headers=H, json={
    "username": "creator1", "display_name": "创建者", "password": "Pass@123",
    "roles": ["creator"], "department_id": dept, "gender": "", "email": "",
})
C = S.login(client, "creator1")
r = client.post("/api/contracts", headers=C, json={
    "title": "权限测试合同", "contract_type": "服务协议", "counterparty": "测试相对方",
    "currency": "CNY", "pricing_type": "fixed_total", "amount": "100",
    "fee_items": [], "start_date": "2026-01-01", "signed_date": "2026-01-02",
    "end_date": "2026-12-31", "department_id": dept,
})
S.check("creator with contract:create succeeds 200", r.status_code == 200, str(S.jr(r))[:200])
cid = S.data(r).get("id")


def contract_body(title, dept_id):
    return {
        "title": title, "contract_type": "服务协议", "counterparty": "测试相对方",
        "currency": "CNY", "pricing_type": "fixed_total", "amount": "100",
        "fee_items": [], "start_date": "2026-01-01", "signed_date": "2026-01-02",
        "end_date": "2026-12-31", "department_id": dept_id,
    }


# Owner has local capabilities without needing contract:update in the role.
r = client.put(f"/api/contracts/{cid}", headers=C, json=contract_body("改名", dept))
S.check("owner can edit own draft without contract:update role key",
        r.status_code == 200, str(S.jr(r))[:200])

# Global role path: another contract inside the user's org scope.
r = client.post("/api/contracts", headers=H, json=contract_body("部门合同", dept))
dept_cid = S.data(r).get("id")
users = S.data(client.get("/api/admin/users", headers=H)).get("items") or []
creator_id = next(u["id"] for u in users if u["username"] == "creator1")
r = client.put(f"/api/admin/users/{creator_id}", headers=H, json={
    "username": "creator1", "display_name": "创建者", "roles": ["creator"],
    "department_id": dept, "data_scope": "department", "gender": "", "email": "",
})
S.check("set creator data_scope department 200", r.status_code == 200, str(S.jr(r))[:200])
r = client.put(f"/api/contracts/{dept_cid}", headers=C, json=contract_body("越权改", dept))
S.check("department-scope editor without contract:update blocked 403",
        r.status_code == 403, str(r.status_code))

# Granting contract:update to the role takes effect immediately.
r = client.put("/api/admin/roles/creator", headers=H, json={
    "name": "合同创建者",
    "permissions": ["contract:read", "contract:create", "contract:update"],
})
S.check("add contract:update to role 200", r.status_code == 200, str(S.jr(r))[:200])
r = client.put(f"/api/contracts/{dept_cid}", headers=C, json=contract_body("改名成功", dept))
S.check("role update unlocks update endpoint immediately", r.status_code == 200, str(S.jr(r))[:200])

print("\n[C] Legacy rule layers removed")
r = client.post("/api/positions", headers=H, json={
    "name": "带权限岗位", "code": "P1", "scope": "shared",
    "permissions": ["contract:create"],
})
S.check("position functional permission rejected 422", r.status_code == 422, str(S.jr(r))[:200])
r = client.post("/api/departments", headers=H, json={
    "name": "带权限部门", "code": "D1", "permissions": ["group:manage"],
})
S.check("department functional permission rejected 422", r.status_code == 422, str(S.jr(r))[:200])
r = client.post("/api/admin/users", headers=H, json={
    "username": "extra_perm", "display_name": "个人权限", "password": "Pass@123",
    "roles": ["viewer"], "permissions": ["contract:create"],
})
S.check("personal permission input rejected 422", r.status_code == 422, str(S.jr(r))[:200])
r = client.post("/api/admin/roles", headers=H, json={
    "role": "legacy_keys", "name": "旧键", "permissions": ["contract_create"],
})
S.check("old permission key rejected 422", r.status_code == 422, str(S.jr(r))[:200])

print("\n[D] Data scope enforcement")
admin_dept = S.data(client.post("/api/departments", headers=H, json={
    "name": "可见部门", "code": "VIS_DEPT", "is_active": True,
})).get("id")
r = client.post("/api/contracts", headers=H, json={
    "title": "管理员合同", "contract_type": "服务协议", "counterparty": "测试相对方",
    "currency": "CNY", "pricing_type": "fixed_total", "amount": "100",
    "fee_items": [], "start_date": "2026-01-01", "signed_date": "2026-01-02",
    "end_date": "2026-12-31", "department_id": admin_dept,
})
admin_cid = S.data(r).get("id")
S.check("admin contract created", bool(admin_cid), str(S.jr(r))[:200])
r = client.get(f"/api/contracts/{admin_cid}", headers=C)
S.check("department-scope user cannot view other department contract",
        r.status_code in (403, 404), str(r.status_code))

r = client.put(f"/api/admin/users/{creator_id}", headers=H, json={
    "username": "creator1", "display_name": "创建者", "roles": ["creator"],
    "department_id": dept, "data_scope": "all", "gender": "", "email": "",
})
S.check("set user data_scope=all 200", r.status_code == 200, str(S.jr(r))[:200])
r = client.get(f"/api/contracts/{admin_cid}", headers=C)
S.check("data_scope=all allows viewing any department contract",
        r.status_code == 200, str(r.status_code))
boot_all = S.data(client.get("/api/meta/bootstrap", headers=C))
S.check("bootstrap reports data_scope all",
        (boot_all.get("permissions") or {}).get("data_scope") == "all",
        str((boot_all.get("permissions") or {}).get("data_scope")))

S.finish()
