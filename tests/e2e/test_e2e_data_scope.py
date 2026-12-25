"""E2E v2: data-scope policies (department / position / user, precedence and ceiling)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _v2_common import Suite, start  # noqa: E402

app, client = start("cm-e2e-data-scope-")
S = Suite("DATA SCOPE POLICY V2 E2E TEST")
H = S.login(client, "admin", "Admin@123")
S.check("admin login", H is not None)


def dept(name, code, parent=None, scope=None):
    payload = {"name": name, "code": code, "parent_id": parent, "is_active": True}
    if scope:
        payload["data_scope"] = scope
    return S.data(client.post("/api/departments", headers=H, json=payload)).get("id")


D_ROOT = dept("范围总部", "DS_ROOT")
D_A = dept("范围甲部", "DS_A", D_ROOT)
D_A_CHILD = dept("范围甲子部", "DS_A_CHILD", D_A)
D_B = dept("范围乙部", "DS_B", D_ROOT)
S.check("org tree created", all([D_ROOT, D_A, D_A_CHILD, D_B]))

client.post("/api/admin/roles", headers=H, json={
    "role": "ds_reader", "name": "范围观察员", "permissions": ["contract:read"],
})


def make_contract(dept_id, title):
    return S.data(client.post("/api/contracts", headers=H, json={
        "title": title, "contract_type": "服务协议", "counterparty": "范围相对方",
        "currency": "CNY", "pricing_type": "fixed_total", "amount": "10",
        "fee_items": [], "start_date": "2026-01-01", "signed_date": "2026-01-02",
        "end_date": "2026-12-31", "department_id": dept_id,
    })).get("id")


C_A = make_contract(D_A, "范围甲合同")
C_CHILD = make_contract(D_A_CHILD, "范围甲子合同")
C_B = make_contract(D_B, "范围乙合同")
S.check("contracts created", all([C_A, C_CHILD, C_B]))


def user(name, dept_id, scope=None, position_id=None):
    payload = {
        "username": name, "display_name": name, "password": "Pass@123",
        "roles": ["ds_reader"], "department_id": dept_id, "position_id": position_id,
        "gender": "", "email": "",
    }
    if scope:
        payload["data_scope"] = scope
    r = client.post("/api/admin/users", headers=H, json=payload)
    rows = S.data(client.get("/api/admin/users", headers=H)).get("items") or []
    row = next((u for u in rows if u["username"] == name), {})
    return row.get("id"), S.login(client, name), r


def visible(token):
    rows = S.data(client.get("/api/contracts?page_size=100", headers=token)).get("items") or []
    return {row["title"] for row in rows}


_, U_SELF, _ = user("ds_self", D_A)
_, U_DEPT, _ = user("ds_dept", D_A, "department")
_, U_TREE, _ = user("ds_tree", D_A, "department_tree")
uid_b, U_B, _ = user("ds_b", D_B, "department")
_, U_ALL, _ = user("ds_all", D_A_CHILD, "all")
S.check("users created and logged in", all([U_SELF, U_DEPT, U_TREE, U_B, U_ALL]))
S.check("default scope is self", visible(U_SELF) == set(), str(visible(U_SELF)))
S.check("department scope", visible(U_DEPT) == {"范围甲合同"}, str(visible(U_DEPT)))
S.check("department_tree scope",
        visible(U_TREE) == {"范围甲合同", "范围甲子合同"}, str(visible(U_TREE)))
S.check("sibling department scope", visible(U_B) == {"范围乙合同"}, str(visible(U_B)))
S.check("all scope", visible(U_ALL) == {"范围甲合同", "范围甲子合同", "范围乙合同"},
        str(visible(U_ALL)))

print("\n[A] Policy sources and precedence")
# Position policy applies to holder.
pos = S.data(client.post("/api/positions", headers=H, json={
    "name": "范围主管", "code": "DS_MGR", "scope": "department",
    "department_id": D_A, "data_scope": "department_tree",
})).get("id")
uid_pos, U_POS, r = user("ds_pos", D_A, None, pos)
S.check("position with data_scope created", r.status_code == 200 and visible(U_POS) == {"范围甲合同", "范围甲子合同"},
        str(S.jr(r))[:200] + " " + str(visible(U_POS)))

# Department policy applies to members; setting it via department update works.
r = client.put(f"/api/departments/{D_B}", headers=H, json={
    "name": "范围乙部", "code": "DS_B", "parent_id": D_ROOT,
    "is_active": True, "data_scope": "all",
})
S.check("department data_scope update 200", r.status_code == 200, str(S.jr(r))[:200])
S.check("department policy grants all to member",
        visible(U_B) == {"范围甲合同", "范围甲子合同", "范围乙合同"}, str(visible(U_B)))
# User self override cannot downgrade a higher department policy (max semantics).
r = client.put(f"/api/admin/users/{uid_b}", headers=H, json={
    "username": "ds_b", "display_name": "ds_b", "roles": ["ds_reader"],
    "department_id": D_B, "data_scope": "self", "gender": "", "email": "",
})
S.check("user policy self cannot downgrade department all policy",
        r.status_code == 200 and len(visible(U_B)) == 3,
        str(r.status_code) + " " + str(S.jr(r))[:150] + " " + str(visible(U_B)))

# Position policy + user policy take max.
uid_max, U_MAX, _ = user("ds_max", D_A, "self", pos)
S.check("position policy still applies when user requests self",
        visible(U_MAX) == {"范围甲合同", "范围甲子合同"}, str(visible(U_MAX)))
client.put("/api/admin/scope-policies", headers=H, json={
    "subject_type": "user", "subject_id": uid_max, "scope_level": "all",
})
S.check("user policy all overrides position tree (max)",
        len(visible(U_MAX)) == 3, str(visible(U_MAX)))

print("\n[B] Scope policy API and ceiling")
pol = S.data(client.get("/api/admin/scope-policies", headers=H)).get("items") or []
S.check("policy list includes position and department entries",
        any(p["subject_type"] == "position" and p["subject_id"] == pos for p in pol)
        and any(p["subject_type"] == "department" and p["subject_id"] == D_B for p in pol))
r = client.put("/api/admin/scope-policies", headers=H, json={
    "subject_type": "user", "subject_id": uid_max, "scope_level": "self",
})
S.check("reset user policy to self 200", r.status_code == 200, str(r.status_code))
S.check("reset falls back to position policy",
        visible(U_MAX) == {"范围甲合同", "范围甲子合同"}, str(visible(U_MAX)))
r = client.put("/api/admin/scope-policies", headers=H, json={
    "subject_type": "position", "subject_id": 999999, "scope_level": "all",
})
S.check("policy target not found 404", r.status_code == 404, str(r.status_code))
r = client.put("/api/admin/scope-policies", headers=H, json={
    "subject_type": "position", "subject_id": pos, "scope_level": "bad",
})
S.check("invalid scope level 422", r.status_code == 422, str(r.status_code))

# Non-admin cannot assign a data scope wider than their own.
client.post("/api/admin/roles", headers=H, json={
    "role": "user_mgr_dept", "name": "部门内用户管理",
    "permissions": ["user:manage", "user:read"],
})
r = client.post("/api/admin/users", headers=H, json={
    "username": "dept_mgr", "display_name": "部门管理员", "password": "Pass@123",
    "roles": ["user_mgr_dept"], "department_id": D_A,
    "data_scope": "department", "gender": "", "email": "",
})
DM = S.login(client, "dept_mgr")
S.check("department-scope manager logs in", DM is not None)
r = client.put("/api/admin/scope-policies", headers=DM, json={
    "subject_type": "user", "subject_id": uid_pos, "scope_level": "all",
})
S.check("restricted manager cannot set wider scope 403", r.status_code == 403, str(S.jr(r))[:200])
r = client.put("/api/admin/scope-policies", headers=DM, json={
    "subject_type": "user", "subject_id": uid_pos, "scope_level": "department",
})
S.check("restricted manager may set equal scope 200", r.status_code == 200, str(S.jr(r))[:200])

print("\n[C] Position data_scope input validation")
r = client.post("/api/positions", headers=H, json={
    "name": "非法范围岗", "code": "BAD_SCOPE", "scope": "shared",
    "data_scope": "not_a_scope",
})
S.check("invalid position data_scope rejected 422", r.status_code == 422, str(S.jr(r))[:200])

S.finish()
