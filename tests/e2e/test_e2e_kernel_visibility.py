"""E2E v2: contract visibility spec (owner / scope / ACL / approval / soft-delete)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _v2_common import Suite, start  # noqa: E402

app, client = start("cm-e2e-kernel-visibility-")
S = Suite("VISIBILITY V2 E2E TEST")
H = S.login(client, "admin", "Admin@123")
S.check("admin login", H is not None)

print("\n[A] Fixtures")
d_root = S.data(client.post("/api/departments", headers=H, json={
    "name": "可见总部", "code": "V_ROOT", "is_active": True,
})).get("id")
d_a = S.data(client.post("/api/departments", headers=H, json={
    "name": "可见甲部", "code": "V_A", "parent_id": d_root, "is_active": True,
})).get("id")
d_a_child = S.data(client.post("/api/departments", headers=H, json={
    "name": "可见甲子部", "code": "V_A_CHILD", "parent_id": d_a, "is_active": True,
})).get("id")
d_b = S.data(client.post("/api/departments", headers=H, json={
    "name": "可见乙部", "code": "V_B", "parent_id": d_root, "is_active": True,
})).get("id")
pos_shared = S.data(client.post("/api/positions", headers=H, json={
    "name": "可见共享岗", "code": "V_POS", "scope": "shared",
})).get("id")
S.check("org fixtures created", all([d_a, d_a_child, d_b, pos_shared]))

client.post("/api/admin/roles", headers=H, json={
    "role": "v_read", "name": "可见只读",
    "permissions": ["contract:read", "dashboard:read"],
})


def contract(dept_id, title):
    r = client.post("/api/contracts", headers=H, json={
        "title": title, "contract_type": "服务协议", "counterparty": "可见测试方",
        "currency": "CNY", "pricing_type": "fixed_total", "amount": "100",
        "fee_items": [], "start_date": "2026-01-01", "signed_date": "2026-01-02",
        "end_date": "2026-12-31", "department_id": dept_id,
    })
    return S.data(r).get("id")


C_A = contract(d_a, "甲部合同")
C_CHILD = contract(d_a_child, "甲子部合同")
C_B = contract(d_b, "乙部合同")
S.check("contracts created", all([C_A, C_CHILD, C_B]))


def user(name, dept_id, scope=None, position_id=None):
    payload = {
        "username": name, "display_name": name, "password": "Pass@123",
        "roles": ["v_read"], "department_id": dept_id, "position_id": position_id,
        "gender": "", "email": "",
    }
    if scope:
        payload["data_scope"] = scope
    uid = S.data(client.post("/api/admin/users", headers=H, json=payload))
    rows = S.data(client.get("/api/admin/users", headers=H)).get("items") or []
    row = next((u for u in rows if u["username"] == name), {})
    return row.get("id"), S.login(client, name)


U_SELF_ID, U_SELF = user("vis_self", d_a)
U_A_ID, U_A = user("vis_dept_a", d_a, "department")
U_TREE_ID, U_TREE = user("vis_tree_a", d_a, "department_tree")
U_B_ID, U_B = user("vis_dept_b", d_b, "department")
U_ALL_ID, U_ALL = user("vis_all", d_b, "all")
U_POS_ID, U_POS = user("vis_pos", d_a, None, pos_shared)
S.check("users created and logged in",
        all([U_SELF, U_A, U_TREE, U_B, U_ALL, U_POS]))


def visible(token):
    rows = S.data(client.get("/api/contracts?page_size=100", headers=token)).get("items") or []
    return {row["title"] for row in rows}


print("\n[B] Scope matrix")
S.check("self scope sees no org contracts", visible(U_SELF) == set(), str(visible(U_SELF)))
S.check("department scope sees own department only",
        visible(U_A) == {"甲部合同"}, str(visible(U_A)))
S.check("department_tree scope sees own + descendant",
        visible(U_TREE) == {"甲部合同", "甲子部合同"}, str(visible(U_TREE)))
S.check("other department scope sees its own only",
        visible(U_B) == {"乙部合同"}, str(visible(U_B)))
S.check("all scope sees every department",
        visible(U_ALL) == {"甲部合同", "甲子部合同", "乙部合同"}, str(visible(U_ALL)))

print("\n[C] Explicit ACL grants")
grant = {"subject_type": "user", "user_id": U_B_ID,
         "permissions": {"view": True}}
r = client.put(f"/api/contracts/{C_A}/access-scopes", headers=H,
               json={"access_scopes": [grant]})
S.check("grant view ACL to out-of-scope user 200", r.status_code == 200, str(S.jr(r))[:200])
S.check("ACL view adds contract to list", "甲部合同" in visible(U_B), str(visible(U_B)))
r = client.get(f"/api/contracts/{C_A}", headers=U_B)
S.check("ACL view allows detail 200", r.status_code == 200, str(r.status_code))
r = client.put(f"/api/contracts/{C_A}", headers=U_B, json={"title": "越权"})
S.check("ACL view-only cannot edit 403", r.status_code == 403, str(r.status_code))

client.put(f"/api/contracts/{C_B}/access-scopes", headers=H, json={
    "access_scopes": [
        {"subject_type": "department", "department_id": d_a,
         "permissions": {"view": True}},
        {"subject_type": "position", "position_id": pos_shared,
         "department_id": d_a, "permissions": {"view": True}},
    ],
})
S.check("department ACL grant matches department member",
        "乙部合同" in visible(U_A), str(visible(U_A)))
S.check("anchored position ACL grant matches holder in department",
        "乙部合同" in visible(U_POS), str(visible(U_POS)))

client.post("/api/admin/roles", headers=H, json={
    "role": "v_read_edit", "name": "可见可改",
    "permissions": ["contract:read", "contract:update"],
})
client.post("/api/admin/users", headers=H, json={
    "username": "vis_edit", "display_name": "可见可改", "password": "Pass@123",
    "roles": ["v_read_edit"], "department_id": d_b, "gender": "", "email": "",
})
U_EDIT = S.login(client, "vis_edit")
client.put(f"/api/contracts/{C_A}/access-scopes", headers=H, json={
    "access_scopes": [
        {"subject_type": "user", "user_id": U_B_ID, "permissions": {"view": True}},
    ],
})
# Global role path applies only inside org scope; B dept user with edit role
# still cannot edit contract A without an ACL edit grant (view-only ACL is authoritative for granted users).
r = client.put(f"/api/contracts/{C_A}", headers=U_B, json={"title": "越权"})
S.check("view-only ACL remains read-only", r.status_code == 403, str(r.status_code))

print("\n[D] List / detail / direct predicate agreement")
with app.app_context():
    from app.db import get_db
    from app.visibility import can_view_contract, is_contract_visible

    db = get_db()
    users = {row["username"]: row for row in db.execute("SELECT * FROM user").fetchall()}
    contracts = {row["id"]: dict(row) for row in db.execute("SELECT * FROM contract").fetchall()}
    predicates = {}
    for username in ("vis_self", "vis_dept_a", "vis_tree_a", "vis_dept_b", "vis_all"):
        for cid, crow in contracts.items():
            if crow["deleted_at"]:
                continue
            predicates[(username, cid)] = (
                is_contract_visible(users[username], cid),
                can_view_contract(users[username], crow),
            )
pairs = [
    ("vis_self", U_SELF), ("vis_dept_a", U_A), ("vis_tree_a", U_TREE),
    ("vis_dept_b", U_B), ("vis_all", U_ALL),
]
mismatch = []
for username, token in pairs:
    listed = visible(token)
    for cid, crow in contracts.items():
        if crow["deleted_at"]:
            continue
        detail_ok = client.get(f"/api/contracts/{cid}", headers=token).status_code == 200
        pred_ok, can_ok = predicates[(username, cid)]
        by_list = crow["title"] in listed
        if not (detail_ok == pred_ok == can_ok == by_list):
            mismatch.append((username, cid, detail_ok, pred_ok, can_ok, by_list))
S.check("list/detail/is_contract_visible/can_view_contract agree for all users",
        not mismatch, str(mismatch[:5]))

print("\n[E] Soft delete hides contract from every view")
r = client.delete(f"/api/contracts/{C_B}", headers=H,
                  json={"reason": "可见性测试删除"})
S.check("admin deletes contract", r.status_code == 200, str(S.jr(r))[:200])
S.check("deleted contract absent from all scope",
        "乙部合同" not in visible(U_ALL)
        and client.get(f"/api/contracts/{C_B}", headers=U_ALL).status_code == 404,
        str(visible(U_ALL)))

S.finish()
