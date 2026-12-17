"""Org hierarchy E2E: department permission cascade, positions down the tree, manager fallback."""
import json
import os
import tempfile

TMP = tempfile.mkdtemp(prefix="cm-e2e-hier-")
os.environ["DATABASE_PATH"] = os.path.join(TMP, "test.db")
os.environ["UPLOAD_FOLDER"] = os.path.join(TMP, "uploads")
os.environ["SCHEDULER_ENABLED"] = "0"
os.environ["SEED_AUTO"] = "1"
os.environ["ADMIN_PASSWORD"] = "Admin@123"

import sys  # noqa: E402
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))  # noqa: E402

from app import create_app  # noqa: E402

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
    return jr(client.get("/api/meta/bootstrap", headers=token)).get("data", {})


def make_dept(name, code, parent_id=None, permissions=None):
    payload = {"name": name, "code": code, "parent_id": parent_id, "is_active": True}
    if permissions is not None:
        payload["permissions"] = permissions
    r = client.post("/api/departments", headers=H, json=payload)
    return jr(r).get("data", {}).get("id"), r.status_code


def make_user(username, dept_id, position_id=None, role="viewer", display=None):
    return client.post("/api/admin/users", headers=H, json={
        "username": username, "display_name": display or username, "password": "Pass@123",
        "role": role, "department_id": dept_id, "position_id": position_id,
    })


H = login("admin", "Admin@123")

print("=" * 70)
print("ORG HIERARCHY E2E TEST")
print("=" * 70)

# ---------------------------------------------------------------- [A] department tree cascade
print("\n[A] Department rules cascade from ancestor to descendant")
hq_id, _ = make_dept("集团总部", "HIER_HQ", None,
                     ["contract_create", "menu_dictionaries", "dict_manage", "!contract_export"])
check("root department created", bool(hq_id))
mid_id, _ = make_dept("华东大区", "HIER_MID", hq_id,
                      ["!contract_create", "menu_groups", "group_manage"])
check("mid department created", bool(mid_id))
leaf_id, _ = make_dept("上海办事处", "HIER_LEAF", mid_id)
check("leaf department created", bool(leaf_id))
other_id, _ = make_dept("外部部门", "HIER_OTHER", None)
check("unrelated department created", bool(other_id))

# Department list is returned in tree order with depth for UI indentation.
r = client.get("/api/departments", headers=H)
depts = jr(r).get("data", {}).get("items") or []
ids = [d["id"] for d in depts]
dmap = {d["id"]: d for d in depts}
check("department list ordered root → mid → leaf",
      ids.index(hq_id) < ids.index(mid_id) < ids.index(leaf_id), str(ids[:10]))
check("department list exposes depth",
      dmap.get(hq_id, {}).get("depth") == 0 and dmap.get(mid_id, {}).get("depth") == 1
      and dmap.get(leaf_id, {}).get("depth") == 2,
      str((dmap.get(hq_id, {}).get("depth"), dmap.get(mid_id, {}).get("depth"),
           dmap.get(leaf_id, {}).get("depth"))))

for uname, did in (("hquser", hq_id), ("miduser", mid_id), ("leafuser", leaf_id)):
    r = make_user(uname, did)
    check(f"create {uname} 200", r.status_code == 200, str(r.status_code) + str(jr(r))[:160])

HQ_U = login("hquser", "Pass@123")
MID_U = login("miduser", "Pass@123")
LEAF_U = login("leafuser", "Pass@123")

p_hq = boot(HQ_U)["permissions"]
p_mid = boot(MID_U)["permissions"]
p_leaf = boot(LEAF_U)["permissions"]
check("root user gets own allow (contract_create)",
      p_hq.get("can_create_contract") is True, str(p_hq.get("can_create_contract")))
check("root user own deny works (contract_export false)",
      p_hq.get("can_export_contracts") is False, str(p_hq.get("can_export_contracts")))
check("mid user inherits root deny & own deny (contract_create false)",
      p_mid.get("can_create_contract") is False, str(p_mid.get("can_create_contract")))
check("mid user gets own allow (group menu)",
      p_mid.get("menus", {}).get("groups") is True, str(p_mid.get("menus")))
check("leaf user inherits mid deny (contract_create false)",
      p_leaf.get("can_create_contract") is False, str(p_leaf.get("can_create_contract")))
check("leaf user inherits mid allow (group menu + group_manage)",
      p_leaf.get("menus", {}).get("groups") is True and p_leaf.get("can_manage_groups") is True,
      str((p_leaf.get("menus", {}).get("groups"), p_leaf.get("can_manage_groups"))))
check("leaf user inherits root allow two levels up (dict menu + dict_manage)",
      p_leaf.get("menus", {}).get("dictionaries") is True
      and p_leaf.get("can_manage_dicts") is True,
      str((p_leaf.get("menus", {}).get("dictionaries"), p_leaf.get("can_manage_dicts"))))
check("leaf user inherits root deny (contract_export false)",
      p_leaf.get("can_export_contracts") is False,
      str(p_leaf.get("can_export_contracts")))

# explain API shows which department level decided
r = client.get("/api/admin/users", headers=H)
leaf_row = next((u for u in (jr(r).get("data", {}).get("items") or [])
                 if u["username"] == "leafuser"), None)
r = client.get(f"/api/admin/users/{leaf_row['id']}/permissions", headers=H)
exp = jr(r).get("data", {})
by_key = {item["key"]: item for item in (exp.get("items") or [])}
check("explain department_path lists root → mid → leaf",
      exp.get("department_path") == ["集团总部", "华东大区", "上海办事处"],
      str(exp.get("department_path")))
check("explain inherited deny source is 上级部门禁止",
      by_key.get("contract_create", {}).get("source") == "上级部门禁止"
      and by_key.get("contract_create", {}).get("effective") is False,
      str(by_key.get("contract_create")))
check("explain inherited allow source is 上级部门允许",
      by_key.get("menu_dictionaries", {}).get("source") == "上级部门允许"
      and by_key.get("menu_dictionaries", {}).get("effective") is True,
      str(by_key.get("menu_dictionaries")))
check("explain role baseline source stays 角色默认",
      by_key.get("menu_notifications", {}).get("source") == "角色默认",
      str(by_key.get("menu_notifications")))

# preview API resolves the department chain, and unsaved leaf rules override ancestors
r = client.post("/api/admin/permissions/preview", headers=H,
                json={"role": "viewer", "department_id": leaf_id})
prev = jr(r).get("data", {})
pby = {item["key"]: item for item in (prev.get("items") or [])}
check("preview with leaf department inherits chain",
      prev.get("department_path") == ["集团总部", "华东大区", "上海办事处"]
      and pby.get("contract_create", {}).get("effective") is False
      and pby.get("menu_groups", {}).get("effective") is True
      and pby.get("menu_dictionaries", {}).get("effective") is True,
      str(prev.get("department_path")))
r = client.post("/api/admin/permissions/preview", headers=H,
                json={"role": "viewer", "department_id": leaf_id,
                      "department_permissions": ["contract_create"]})
prev2 = jr(r).get("data", {})
pby2 = {item["key"]: item for item in (prev2.get("items") or [])}
check("preview unsaved leaf allow overrides inherited deny",
      pby2.get("contract_create", {}).get("effective") is True
      and pby2.get("contract_create", {}).get("source") == "部门允许",
      str(pby2.get("contract_create")))
check("preview unsaved leaf rules keep ancestor grants",
      pby2.get("menu_groups", {}).get("effective") is True
      and pby2.get("menu_dictionaries", {}).get("source") == "上级部门允许",
      str(pby2.get("menu_dictionaries")))

# ---------------------------------------------------------------- [B] position applicability
print("\n[B] Department-owned positions apply to descendant departments")
r = client.post("/api/positions", headers=H, json={
    "name": "总部合同专员", "code": "HIER_HQ_SPEC", "department_id": hq_id,
    "permissions": ["menu_counterparties", "counterparty_manage"],
})
pos_hq = jr(r).get("data", {}).get("id")
check("position owned by HQ created", r.status_code == 200, str(r.status_code))

r = client.post("/api/positions", headers=H, json={
    "name": "上海办事处专属岗", "code": "HIER_LEAF_SPEC", "department_id": leaf_id,
})
pos_leaf = jr(r).get("data", {}).get("id")

r = make_user("leaf_pos_user", leaf_id, pos_hq)
check("HQ position assignable to grandchild department user 200",
      r.status_code == 200, str(r.status_code) + str(jr(r))[:200])
r = make_user("mid_pos_user", mid_id, pos_hq)
check("HQ position assignable to child department user 200",
      r.status_code == 200, str(r.status_code) + str(jr(r))[:200])
r = make_user("mid_leaf_pos", mid_id, pos_leaf)
check("leaf-owned position rejected for parent department user 422",
      r.status_code == 422, str(r.status_code) + str(jr(r))[:200])
r = make_user("other_pos_user", other_id, pos_hq)
check("HQ position rejected for unrelated department user 422",
      r.status_code == 422, str(r.status_code) + str(jr(r))[:200])

LPU = login("leaf_pos_user", "Pass@123")
p_lpu = boot(LPU)["permissions"]
check("descendant user receives position permissions",
      p_lpu.get("menus", {}).get("counterparties") is True
      and p_lpu.get("can_manage_counterparties") is True,
      str((p_lpu.get("menus", {}).get("counterparties"), p_lpu.get("can_manage_counterparties"))))

# explain shows the position layer decided that key
r = client.get("/api/admin/users", headers=H)
lpu_row = next((u for u in (jr(r).get("data", {}).get("items") or [])
                if u["username"] == "leaf_pos_user"), None)
r = client.get(f"/api/admin/users/{lpu_row['id']}/permissions", headers=H)
lpu_expl = {i["key"]: i for i in (jr(r).get("data", {}).get("items") or [])}
check("explain position source is 岗位允许",
      lpu_expl.get("menu_counterparties", {}).get("source") == "岗位允许",
      str(lpu_expl.get("menu_counterparties")))

# changing the owning department must not orphan users outside the new subtree
r = client.put(f"/api/positions/{pos_hq}", headers=H, json={
    "name": "总部合同专员", "code": "HIER_HQ_SPEC", "department_id": other_id,
    "permissions": ["menu_counterparties", "counterparty_manage"],
})
check("moving position to unrelated department blocked with users outside subtree 422",
      r.status_code == 422, str(r.status_code) + str(jr(r))[:200])
r = client.put(f"/api/positions/{pos_hq}", headers=H, json={
    "name": "总部合同专员", "code": "HIER_HQ_SPEC", "department_id": hq_id,
    "permissions": ["menu_counterparties", "counterparty_manage"],
})
check("re-saving position under same owner department 200", r.status_code == 200, str(r.status_code))

# ---------------------------------------------------------------- [C] position overrides dept chain
print("\n[C] Position rules override inherited department rules")
r = client.post("/api/positions", headers=H, json={
    "name": "导出专员", "code": "HIER_EXPORT", "department_id": hq_id,
    "permissions": ["contract_export"],
})
pos_export = jr(r).get("data", {}).get("id")
r = make_user("leaf_export_user", leaf_id, pos_export)
check("create leaf user with export position 200", r.status_code == 200, str(r.status_code))
LEU = login("leaf_export_user", "Pass@123")
p_leu = boot(LEU)["permissions"]
check("position allow overrides ancestor department deny (export true)",
      p_leu.get("can_export_contracts") is True, str(p_leu.get("can_export_contracts")))
r = client.get("/api/admin/users", headers=H)
leu_row = next((u for u in (jr(r).get("data", {}).get("items") or [])
                if u["username"] == "leaf_export_user"), None)
r = client.get(f"/api/admin/users/{leu_row['id']}/permissions", headers=H)
leu_expl = {i["key"]: i for i in (jr(r).get("data", {}).get("items") or [])}
check("explain export source is 岗位允许",
      leu_expl.get("contract_export", {}).get("source") == "岗位允许",
      str(leu_expl.get("contract_export")))
# still inherits the rest of the chain
check("export user still inherits group menu from mid department",
      p_leu.get("menus", {}).get("groups") is True, str(p_leu.get("menus")))

# ---------------------------------------------------------------- [D] department manager fallback
print("\n[D] Department manager approval walks up the org tree")
r = client.get("/api/admin/users", headers=H)
admin_row = next((u for u in (jr(r).get("data", {}).get("items") or [])
                  if u["username"] == "admin"), None)
# Set HQ manager = admin, leave mid without a manager, then resolve for leaf.
r = client.put(f"/api/departments/{hq_id}", headers=H, json={
    "name": "集团总部", "code": "HIER_HQ", "parent_id": None,
    "manager_id": admin_row["id"], "is_active": True,
    "permissions": ["contract_create", "menu_dictionaries", "dict_manage", "!contract_export"],
})
check("set HQ manager 200", r.status_code == 200, str(r.status_code) + str(jr(r))[:160])
with app.app_context():
    from app.db import get_db
    from app.flow_rules import resolve_approvers
    from app.utils import resolve_approver
    db = get_db()
    ids_leaf = resolve_approvers({"approver_type": "department_manager"}, db, {"department_id": leaf_id})
    ids_mid = resolve_approvers({"approver_type": "department_manager"}, db, {"department_id": mid_id})
    single = resolve_approver({"approver_type": "department_manager"}, db, {"department_id": leaf_id})
check("resolve_approvers falls back to ancestor manager (leaf)",
      ids_leaf == [admin_row["id"]], str(ids_leaf))
check("resolve_approvers falls back to ancestor manager (mid)",
      ids_mid == [admin_row["id"]], str(ids_mid))
check("resolve_approver single also walks up the tree",
      single == admin_row["id"], str(single))

print("\n" + "=" * 70)
print(f"RESULT: {len(PASS)} passed, {len(FAIL)} failed")
if FAIL:
    for name in FAIL:
        print("  FAILED:", name)
print("=" * 70)
raise SystemExit(1 if FAIL else 0)
