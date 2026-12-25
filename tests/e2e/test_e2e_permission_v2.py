"""E2E: v2 permission model — roles (functional) + data-scope policies + contract ACL."""
import json
import os
import sys
import tempfile

TMP = tempfile.mkdtemp(prefix="cm-e2e-perm-v2-")
os.environ["DATABASE_PATH"] = os.path.join(TMP, "test.db")
os.environ["UPLOAD_FOLDER"] = os.path.join(TMP, "uploads")
os.environ["SCHEDULER_ENABLED"] = "0"
os.environ["SEED_AUTO"] = "1"
os.environ["ADMIN_PASSWORD"] = "Admin@123"

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from app import create_app  # noqa: E402

app = create_app()
app.config["TESTING"] = True
client = app.test_client()

PASS, FAIL = [], []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name if cond else (name, detail))
    print(f"  [{'PASS' if cond else 'FAIL'}] {name}" + ("" if cond else f" :: {detail}"))


def jr(resp):
    try:
        return json.loads(resp.data)
    except Exception:
        return {"_raw": resp.data[:300].decode("utf-8", "replace")}


def data(resp):
    return jr(resp).get("data") or {}


def login(username, password="Pass@123"):
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    token = (jr(r).get("data") or {}).get("token")
    return {"Authorization": "Bearer " + token} if token else None


H = login("admin", "Admin@123")
check("admin login", H is not None)


def new_dept(name, code, parent_id=None, data_scope=None):
    payload = {"name": name, "code": code, "parent_id": parent_id, "is_active": True}
    if data_scope:
        payload["data_scope"] = data_scope
    return client.post("/api/departments", headers=H, json=payload)


def new_position(name, code, scope="shared", department_id=None, data_scope=None,
                 permissions=None):
    payload = {"name": name, "code": code, "scope": scope, "permissions": permissions or []}
    if department_id:
        payload["department_id"] = department_id
    if data_scope:
        payload["data_scope"] = data_scope
    return client.post("/api/positions", headers=H, json=payload)


def new_role(code, name, perms):
    return client.post("/api/admin/roles", headers=H,
                       json={"role": code, "name": name, "permissions": perms})


def new_user(username, roles, dept_id=None, position_id=None, data_scope=None,
             permissions=None):
    payload = {
        "username": username, "display_name": username, "password": "Pass@123",
        "roles": roles, "department_id": dept_id, "position_id": position_id,
        "gender": "", "email": "",
    }
    if data_scope:
        payload["data_scope"] = data_scope
    if permissions is not None:
        payload["permissions"] = permissions
    r = client.post("/api/admin/users", headers=H, json=payload)
    rows = data(client.get("/api/admin/users", headers=H)).get("items") or []
    row = next((u for u in rows if u["username"] == username), None)
    return (row["id"] if row else None), r


def bootstrap(token):
    return data(client.get("/api/meta/bootstrap", headers=token))


print("\n[A] Catalog and admin wildcard")
boot = bootstrap(H)
catalog_keys = [item["key"] for group in boot["permission_catalog"] for item in group["items"]]
check("catalog uses resource:action keys", all(":" in k for k in catalog_keys), catalog_keys[:5])
check("catalog has no menu_* or data_scope_* keys",
      not any(k.startswith("menu_") or k.startswith("data_scope_") for k in catalog_keys))
check("catalog groups are four functional groups",
      [g["key"] for g in boot["permission_catalog"]] == ["contract", "master", "org", "system"])
admin_keys = set(boot["permissions"]["keys"])
check("admin has every new catalog key", set(catalog_keys) <= admin_keys)
check("bootstrap exposes only new permission keys",
      "menu_contracts" not in admin_keys and "contract:read" in admin_keys)
check("bootstrap exposes data scope options",
      {o["value"] for o in boot.get("data_scope_options", [])} == {"self", "department", "department_tree", "all"})

print("\n[B] Role packs: new keys, legacy aliases, positive only")
r = new_role("reader", "只读角色", ["contract:read", "contract:export"])
check("create role with new keys 200", r.status_code == 200, str(jr(r))[:200])
r = new_role("legacy_role", "旧键角色", ["contract_edit", "menu_counterparties"])
check("role with legacy keys rejected 422", r.status_code == 422, str(jr(r))[:200])
r = new_role("core_role", "核心动作角色", ["contract:update", "counterparty:read"])
check("create role with new keys accepted", r.status_code == 200, str(jr(r))[:200])
r = new_role("deny_role", "禁止项角色", ["!contract_read"])
check("role pack rejects deny rules 422", r.status_code == 422, str(r.status_code))
r = new_role("scope_role", "范围角色", ["data_scope_all"])
check("role pack rejects data_scope keys 422", r.status_code == 422, str(jr(r))[:200])

print("\n[C] Position / department / personal layers retired")
r = new_position("带权限岗位", "P_WITH_PERM", permissions=["contract_edit"])
check("position with functional permissions rejected 422", r.status_code == 422, str(jr(r))[:200])
r = new_dept("带权限部门", "D_WITH_PERM")
dept_id = data(r).get("id")
r = client.put(f"/api/departments/{dept_id}", headers=H, json={
    "name": "带权限部门", "code": "D_WITH_PERM", "is_active": True,
    "permissions": ["contract_edit"],
})
check("department with functional permissions rejected 422", r.status_code == 422, str(jr(r))[:200])

uid_deny, r = new_user("deny_user", ["viewer"], permissions=["!contract:read"])
check("personal rule input rejected 422", r.status_code == 422, str(jr(r))[:200])
uid_legacy, r = new_user("legacy_user_perm", ["viewer"], permissions=["payment_manage"])
check("legacy personal positive permissions also rejected 422", r.status_code == 422, str(jr(r))[:200])

print("\n[D] Data-scope policies")
D_ROOT = data(new_dept("权限根部门", "V2_ROOT")).get("id")
D_PARENT = data(new_dept("权限父部门", "V2_PARENT", D_ROOT)).get("id")
D_CHILD = data(new_dept("权限子部门", "V2_CHILD", D_PARENT)).get("id")
D_OTHER = data(new_dept("权限旁部门", "V2_OTHER", D_ROOT)).get("id")
check("org departments created", all([D_ROOT, D_PARENT, D_CHILD, D_OTHER]))

POS_TREE = data(new_position("父部门总管", "V2_MGR", "department", D_PARENT,
                             data_scope="department_tree")).get("id")
POS_SELF = data(new_position("普通专员", "V2_STAFF", "shared")).get("id")
r = new_position("越权岗位", "V2_BAD", "shared", data_scope="not_a_scope")
check("invalid data_scope rejected 422", r.status_code == 422, str(r.status_code))

# Contracts owned by admin, one in parent, one in child.
def contract_in(dept_id, title):
    r = client.post("/api/contracts", headers=H, json={
        "title": title, "contract_type": "服务协议", "counterparty": "V2 相对方",
        "currency": "CNY", "pricing_type": "fixed_total", "amount": "100",
        "fee_items": [], "start_date": "2026-01-01", "signed_date": "2026-01-02",
        "end_date": "2026-12-31", "department_id": dept_id,
    })
    return data(r).get("id")

C_PARENT = contract_in(D_PARENT, "父部门合同")
C_CHILD = contract_in(D_CHILD, "子部门合同")
C_OTHER = contract_in(D_OTHER, "旁部门合同")
check("contracts created", all([C_PARENT, C_CHILD, C_OTHER]))

new_role("reader2", "合同只读", ["contract:read"])
uid_parent_self, _ = new_user("v2_parent_self", ["reader2"], D_PARENT)
uid_parent_dept, _ = new_user("v2_parent_dept", ["reader2"], D_PARENT, data_scope="department")
uid_parent_tree, _ = new_user("v2_parent_tree", ["reader2"], D_PARENT, data_scope="department_tree")
uid_child_tree, _ = new_user("v2_child_tree", ["reader2"], D_CHILD, data_scope="department_tree")
uid_all, _ = new_user("v2_all", ["reader2"], D_CHILD, data_scope="all")
uid_pos_tree, _ = new_user("v2_pos_tree", ["reader2"], D_PARENT, POS_TREE)
uid_dept_policy, _ = new_user("v2_dept_policy", ["reader2"], D_PARENT)


def visible_titles(token):
    rows = data(client.get("/api/contracts?page_size=100", headers=token)).get("items") or []
    return {row["title"] for row in rows}


check("self scope sees none of admin's contracts",
      visible_titles(login("v2_parent_self")) == set())
check("department scope sees own department contract only",
      visible_titles(login("v2_parent_dept")) == {"父部门合同"})
check("user department_tree sees own + descendants",
      visible_titles(login("v2_parent_tree")) == {"父部门合同", "子部门合同"})
check("child department_tree sees only child subtree",
      visible_titles(login("v2_child_tree")) == {"子部门合同"})
check("user all scope sees every department",
      visible_titles(login("v2_all")) == {"父部门合同", "子部门合同", "旁部门合同"})
check("position data_scope applies to holder",
      visible_titles(login("v2_pos_tree")) == {"父部门合同", "子部门合同"})

# Department policy applies to members (and cascades down ancestors matching).
r = client.put(f"/api/departments/{D_PARENT}", headers=H, json={
    "name": "权限父部门", "code": "V2_PARENT", "parent_id": D_ROOT,
    "is_active": True, "data_scope": "department_tree",
})
check("set department data_scope 200", r.status_code == 200, str(jr(r))[:200])
check("department policy grants scope to member",
      visible_titles(login("v2_dept_policy")) == {"父部门合同", "子部门合同"})

# Scope policy API
pol = data(client.get("/api/admin/scope-policies", headers=H))
check("scope policies list returns configured items",
      any(p["subject_type"] == "position" and p["subject_id"] == POS_TREE for p in pol.get("items", [])))
r = client.put("/api/admin/scope-policies", headers=H, json={
    "subject_type": "user", "subject_id": uid_parent_self, "scope_level": "all",
})
check("scope policy API sets user scope 200", r.status_code == 200, str(jr(r))[:200])
check("user policy takes effect immediately",
      visible_titles(login("v2_parent_self")) == {"父部门合同", "子部门合同", "旁部门合同"})
r = client.put(f"/api/admin/scope-policies", headers=H, json={
    "subject_type": "user", "subject_id": uid_parent_self, "scope_level": "self",
})
check("scope policy API clears to self (department policy still applies)",
      r.status_code == 200
      and visible_titles(login("v2_parent_self")) == {"父部门合同", "子部门合同"},
      str(r.status_code) + " " + str(visible_titles(login("v2_parent_self"))))

print("\n[E] Contract ACL (explicit share is authoritative)")
new_role("creator", "可建合同不可改", ["contract:read", "contract:create", "contract:grant"])
uid_owner, _ = new_user("v2_owner", ["creator"], D_PARENT)
O = login("v2_owner")
r = client.post("/api/contracts", headers=O, json={
    "title": "自建合同", "contract_type": "服务协议", "counterparty": "V2 相对方",
    "currency": "CNY", "pricing_type": "fixed_total", "amount": "100",
    "fee_items": [], "start_date": "2026-01-01", "signed_date": "2026-01-02",
    "end_date": "2026-12-31", "department_id": D_PARENT,
})
check("owner without contract:update creates contract 200", r.status_code == 200, str(jr(r))[:200])
OWN_CID = data(r).get("id")
d = data(client.get(f"/api/contracts/{OWN_CID}", headers=O)).get("permissions") or {}
check("owner has local edit capability without role key", d.get("can_edit") is True, str(d))

new_role("editor", "可编辑合同", ["contract:read", "contract:update", "contract:create"])
uid_acl_edit, _ = new_user("v2_acl_edit", ["editor"], D_PARENT)
uid_acl_view, _ = new_user("v2_acl_view", ["viewer"], D_PARENT)
r = client.put(f"/api/contracts/{OWN_CID}/access-scopes", headers=H, json={
    "access_scopes": [
        {"subject_type": "user", "user_id": uid_acl_edit,
         "permissions": {"view": True, "edit": True}},
        {"subject_type": "user", "user_id": uid_acl_view,
         "permissions": {"view": True}},
    ],
})
check("admin grants explicit contract ACL 200", r.status_code == 200, str(jr(r))[:200])
d_edit = data(client.get(f"/api/contracts/{OWN_CID}", headers=login("v2_acl_edit"))).get("permissions") or {}
check("ACL edit grants edit to user without role update key", d_edit.get("can_edit") is True, str(d_edit))
d_view = data(client.get(f"/api/contracts/{OWN_CID}", headers=login("v2_acl_view"))).get("permissions") or {}
check("explicit view-only grant stays read only", d_view.get("can_edit") is False, str(d_view))
r = client.put(f"/api/contracts/{OWN_CID}", headers=login("v2_acl_view"), json={"title": "越权修改"})
check("explicit view-only grant cannot PUT", r.status_code == 403, str(r.status_code))

# A role editor with global scope + explicit view-only grant: ACL is authoritative.
uid_acl_view_editor, _ = new_user("v2_acl_view_editor", ["editor"], D_PARENT, data_scope="all")
r = client.put(f"/api/contracts/{OWN_CID}/access-scopes", headers=H, json={
    "access_scopes": [
        {"subject_type": "user", "user_id": uid_acl_edit,
         "permissions": {"view": True, "edit": True}},
        {"subject_type": "user", "user_id": uid_acl_view,
         "permissions": {"view": True}},
        {"subject_type": "user", "user_id": uid_acl_view_editor,
         "permissions": {"view": True}},
    ],
})
check("add view-only ACL for role editor 200", r.status_code == 200, str(jr(r))[:200])
d_ve = data(client.get(f"/api/contracts/{OWN_CID}",
                       headers=login("v2_acl_view_editor"))).get("permissions") or {}
check("explicit ACL grant is authoritative over role edit", d_ve.get("can_edit") is False, str(d_ve))

print("\n[F] Legacy keys stored in old role rows are no longer honoured")
from app.db import get_db  # noqa: E402
with app.app_context():
    db = get_db()
    db.execute(
        "UPDATE role_permission SET permissions = ? WHERE role = 'reader'",
        (json.dumps(["menu_contracts", "contract_read", "data_scope_all"]),),
    )
    db.commit()
uid_legacy_role, _ = new_user("v2_legacy_role", ["reader"], D_CHILD)
b_leg = bootstrap(login("v2_legacy_role"))
check("stored legacy keys do not grant new permissions",
      "contract:read" not in b_leg["permissions"]["keys"],
      str(b_leg["permissions"]["keys"]))
check("legacy data_scope role keys do not grant scope",
      b_leg["permissions"]["data_scope"] != "all",
      str(b_leg["permissions"].get("data_scope")))

print("\n[G] Scoped administrators: scope-policy and assignment guards")
new_role("user_admin", "用户管理员", ["user:read", "user:manage", "contract:read"])
uid_mgr, _ = new_user("v2_user_admin", ["user_admin"], D_PARENT,
                      data_scope="department_tree")
M = login("v2_user_admin")
check("scoped user admin created", bool(uid_mgr) and M is not None)
r = client.put("/api/admin/scope-policies", headers=M, json={
    "subject_type": "user", "subject_id": uid_child_tree, "scope_level": "all",
})
check("non-admin cannot set scope above own", r.status_code == 403,
      f"{r.status_code} {jr(r)}")
r = client.put("/api/admin/scope-policies", headers=M, json={
    "subject_type": "department", "subject_id": D_OTHER,
    "scope_level": "department",
})
check("non-admin cannot set policy for out-of-scope department",
      r.status_code == 403, f"{r.status_code} {jr(r)}")
r = client.put("/api/admin/scope-policies", headers=M, json={
    "subject_type": "position", "subject_id": POS_SELF,
    "scope_level": "department",
})
check("non-admin cannot set policy for shared position",
      r.status_code == 403, f"{r.status_code} {jr(r)}")
r = client.put("/api/admin/scope-policies", headers=M, json={
    "subject_type": "user", "subject_id": uid_parent_self,
    "scope_level": "department",
})
check("scoped admin can set policy inside own range", r.status_code == 200,
      f"{r.status_code} {jr(r)}")
users_payload = data(client.get("/api/admin/users", headers=M))
role_reader = next((item for item in users_payload.get("roles", [])
                    if item["value"] == "reader2"), {})
check("role options expose permission metadata",
      role_reader.get("permission_count", 0) >= 1
      and "contract:read" in (role_reader.get("permissions") or []),
      str(role_reader)[:200])
r = client.put("/api/admin/scope-policies", headers=H, json={
    "subject_type": "department", "subject_id": D_CHILD,
    "scope_level": "all",
})
check("admin sets child department data scope all", r.status_code == 200,
      f"{r.status_code} {jr(r)}")
r = client.post("/api/admin/users", headers=M, json={
    "username": "v2_escalate", "display_name": "越权继承", "password": "Pass@123",
    "roles": ["reader2"], "department_id": D_CHILD, "gender": "", "email": "",
})
check("scoped admin cannot create user inheriting higher department scope",
      r.status_code == 403, f"{r.status_code} {jr(r)}")
r = client.post("/api/admin/users", headers=M, json={
    "username": "v2_scoped_ok", "display_name": "范围内新建",
    "password": "Pass@123", "roles": ["reader2"],
    "department_id": D_PARENT, "gender": "", "email": "",
})
check("scoped admin can create user within own scope", r.status_code == 200,
      f"{r.status_code} {jr(r)}")

print("\n" + "=" * 70)
print(f"RESULT: {len(PASS)} passed, {len(FAIL)} failed")
if FAIL:
    for item in FAIL:
        print("  FAILED:", item)
    sys.exit(1)
