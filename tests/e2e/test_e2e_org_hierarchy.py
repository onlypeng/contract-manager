"""E2E v2: org hierarchy, position applicability and department manager lookup."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _v2_common import Suite, start  # noqa: E402

app, client = start("cm-e2e-org-hierarchy-")
S = Suite("ORG HIERARCHY V2 E2E TEST")
H = S.login(client, "admin", "Admin@123")
S.check("admin login", H is not None)


def dept(name, code, parent=None, scope=None):
    payload = {"name": name, "code": code, "parent_id": parent, "is_active": True}
    if scope:
        payload["data_scope"] = scope
    return client.post("/api/departments", headers=H, json=payload)


r_hq = dept("层级总部", "OH_HQ")
r_mid = dept("层级中层", "OH_MID", S.data(r_hq).get("id"))
r_leaf = dept("层级叶子", "OH_LEAF", S.data(r_mid).get("id"))
r_other = dept("层级其他", "OH_OTHER")
hq = S.data(r_hq).get("id")
mid = S.data(r_mid).get("id")
leaf = S.data(r_leaf).get("id")
other = S.data(r_other).get("id")
S.check("org departments created", all([hq, mid, leaf, other]))

print("\n[A] Tree order, cycle guard and rename sync")
r = client.get("/api/departments", headers=H)
items = S.data(r).get("items") or []
ids = [d["id"] for d in items]
S.check("departments listed in tree order",
        ids.index(hq) < ids.index(mid) < ids.index(leaf), str(ids[:12]))
depths = {d["id"]: d["depth"] for d in items}
S.check("departments include depth", depths[hq] < depths[mid] < depths[leaf])
r = client.put(f"/api/departments/{hq}", headers=H, json={
    "name": "层级总部", "code": "OH_HQ", "parent_id": leaf, "is_active": True,
})
S.check("reparent to descendant rejected 422", r.status_code == 422, str(S.jr(r))[:200])

r = client.put(f"/api/departments/{mid}", headers=H, json={
    "name": "层级中层改名", "code": "OH_MID", "parent_id": hq, "is_active": True,
    "sync_names": True,
})
S.check("department rename with sync 200", r.status_code == 200, str(S.jr(r))[:200])

print("\n[B] Positions and organisational applicability")
r = client.post("/api/positions", headers=H, json={
    "name": "层级专有岗", "code": "OH_OWNED", "scope": "department",
    "department_id": mid,
})
pos_owned = S.data(r).get("id")
S.check("department-owned position created", bool(pos_owned), str(S.jr(r))[:200])
r = client.post("/api/positions", headers=H, json={
    "name": "层级独有缺部门", "code": "OH_BAD", "scope": "department",
})
S.check("department-owned position requires department 422", r.status_code == 422, str(S.jr(r))[:200])
r = client.post("/api/positions", headers=H, json={
    "name": "层级通用岗", "code": "OH_SHARED", "scope": "shared",
})
pos_shared = S.data(r).get("id")
S.check("shared position created", bool(pos_shared))

r = client.post("/api/admin/users", headers=H, json={
    "username": "oh_leaf_user", "display_name": "叶子用户", "password": "Pass@123",
    "roles": ["viewer"], "department_id": leaf, "position_id": pos_owned,
    "gender": "", "email": "",
})
S.check("user in descendant department may hold department-owned position",
        r.status_code == 200, str(S.jr(r))[:200])
r = client.post("/api/admin/users", headers=H, json={
    "username": "oh_other_user", "display_name": "其他用户", "password": "Pass@123",
    "roles": ["viewer"], "department_id": other, "position_id": pos_owned,
    "gender": "", "email": "",
})
S.check("user in unrelated department rejected for position 422",
        r.status_code == 422, str(S.jr(r))[:200])
r = client.post("/api/admin/users", headers=H, json={
    "username": "oh_shared_user", "display_name": "通用用户", "password": "Pass@123",
    "roles": ["viewer"], "department_id": other, "position_id": pos_shared,
    "gender": "", "email": "",
})
S.check("shared position usable in any department", r.status_code == 200, str(S.jr(r))[:200])

print("\n[C] Department manager resolution walks up")
with app.app_context():
    from app.db import get_db
    from app.org_hierarchy import department_manager_ids

    db = get_db()
    users = {row["username"]: row for row in db.execute("SELECT * FROM user").fetchall()}
    db.execute("UPDATE department SET manager_id = NULL")
    db.execute("UPDATE department SET manager_id = ? WHERE id = ?", (users["admin"]["id"], hq))
    db.commit()
    S.check("leaf department resolves manager from ancestor",
            department_manager_ids(db, leaf) == [users["admin"]["id"]],
            str(department_manager_ids(db, leaf)))
    S.check("unrelated department has no manager",
            department_manager_ids(db, other) == [],
            str(department_manager_ids(db, other)))

print("\n[D] Data scope inherited through department tree")
r = client.post("/api/admin/roles", headers=H, json={
    "role": "oh_reader", "name": "层级只读", "permissions": ["contract:read"],
})
client.post("/api/admin/users", headers=H, json={
    "username": "oh_tree_user", "display_name": "树范围用户", "password": "Pass@123",
    "roles": ["oh_reader"], "department_id": mid, "data_scope": "department_tree",
    "gender": "", "email": "",
})
r = client.post("/api/contracts", headers=H, json={
    "title": "叶子合同", "contract_type": "服务协议", "counterparty": "层级相对方",
    "currency": "CNY", "pricing_type": "fixed_total", "amount": "1",
    "fee_items": [], "start_date": "2026-01-01", "signed_date": "2026-01-02",
    "end_date": "2026-12-31", "department_id": leaf,
})
leaf_cid = S.data(r).get("id")
r = client.post("/api/contracts", headers=H, json={
    "title": "其他合同", "contract_type": "服务协议", "counterparty": "层级相对方",
    "currency": "CNY", "pricing_type": "fixed_total", "amount": "1",
    "fee_items": [], "start_date": "2026-01-01", "signed_date": "2026-01-02",
    "end_date": "2026-12-31", "department_id": other,
})
other_cid = S.data(r).get("id")
TREE = S.login(client, "oh_tree_user")
rows = S.data(client.get("/api/contracts?page_size=100", headers=TREE)).get("items") or []
titles = {row["title"] for row in rows}
S.check("department_tree user sees descendant contract only",
        titles == {"叶子合同"}, str(titles))
S.check("department_tree user detail blocked for unrelated contract",
        client.get(f"/api/contracts/{other_cid}", headers=TREE).status_code in (403, 404))

print("\n[E] Delete department migrates references")
r = client.delete(f"/api/departments/{other}", headers=H, json={"migrate_to": str(hq)})
S.check("delete department with migration 200", r.status_code == 200, str(S.jr(r))[:200])
r = client.get("/api/departments", headers=H)
remaining = [d["id"] for d in (S.data(r).get("items") or [])]
S.check("deleted department absent", other not in remaining)

S.finish()
