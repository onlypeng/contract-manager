"""E2E: unified contract access scopes (department/position/user, per-object flags)."""
import json
import os
import tempfile

TMP = tempfile.mkdtemp(prefix="cm-e2e-scopes-")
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
    if cond:
        PASS.append(name)
        print(f"  [PASS] {name}")
    else:
        FAIL.append((name, detail))
        print(f"  [FAIL] {name} :: {detail}")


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


def new_dept(name, code, parent_id=None):
    payload = {"name": name, "code": code, "parent_id": parent_id,
               "is_active": True, "permissions": []}
    r = client.post("/api/departments", headers=H, json=payload)
    return data(r).get("id")


def new_position(name, code, scope, department_id=None):
    payload = {"name": name, "code": code, "scope": scope, "permissions": []}
    if department_id is not None:
        payload["department_id"] = department_id
    r = client.post("/api/positions", headers=H, json=payload)
    return data(r).get("id")


_SCOPE_KEY_LEVELS = {
    "data_scope_all": "all",
    "data_scope_department_tree": "department_tree",
    "data_scope_department": "department",
}


def new_user(username, display, dept_id=None, position_id=None, permissions=None):
    """Create a viewer-role user plus an extra role for the requested keys."""
    from app.permission_migration import LEGACY_KEY_MAP

    functional, scope_level = [], None
    for entry in permissions or []:
        text = str(entry or "").strip()
        if not text or text.startswith("!"):
            continue
        if text in _SCOPE_KEY_LEVELS:
            scope_level = _SCOPE_KEY_LEVELS[text]
            continue
        mapped = LEGACY_KEY_MAP.get(text, text)
        if mapped and mapped not in functional:
            functional.append(mapped)
    roles = ["viewer"]
    if functional:
        code = f"extra_{username}"
        client.post("/api/admin/roles", headers=H, json={
            "role": code, "name": f"附加角色 {username}", "permissions": functional,
        })
        roles.append(code)
    payload = {
        "username": username, "display_name": display, "password": "Pass@123",
        "roles": roles, "department_id": dept_id, "position_id": position_id,
        "gender": "", "email": "",
    }
    if scope_level:
        payload["data_scope"] = scope_level
    r = client.post("/api/admin/users", headers=H, json=payload)
    rows = data(client.get("/api/admin/users", headers=H)).get("items") or []
    row = next((u for u in rows if u["username"] == username), None)
    return (row["id"] if row else None), login(username), r


def contract_payload(title, dept_id, scopes=None):
    return {
        "title": title, "contract_type": "服务协议",
        "counterparty": "授权范围测试公司", "currency": "CNY",
        "pricing_type": "fixed_total", "amount": "1000", "fee_items": [],
        "start_date": "2026-01-01", "signed_date": "2026-01-02",
        "end_date": "2026-12-31", "department_id": dept_id,
        "access_scopes": scopes if scopes is not None else [],
    }


def create_contract(token, title, dept_id, scopes=None):
    return client.post("/api/contracts", headers=token,
                       json=contract_payload(title, dept_id, scopes))


def view_status(token, cid):
    return client.get(f"/api/contracts/{cid}", headers=token).status_code


def list_ids(token):
    r = client.get("/api/contracts?page_size=200", headers=token)
    return {i["id"] for i in (data(r).get("items") or [])}


def grant_rows(cid):
    from app.db import get_db
    with app.app_context():
        return [dict(row) for row in get_db().execute(
            "SELECT * FROM contract_manager WHERE contract_id = ? ORDER BY id", (cid,)
        ).fetchall()]


def flags(view=1, edit=0, files=0, delete=0):
    return {"view": view, "edit": edit, "files": files, "delete": delete}


HQ = new_dept("权限总部", "SCOPE_HQ")
SALES = new_dept("权限销售部", "SCOPE_SALES", HQ)
OPS = new_dept("权限运营部", "SCOPE_OPS", HQ)
OTHER = new_dept("权限外部部", "SCOPE_OTHER")
POS_MGR = new_position("销售经理", "SCOPE_MGR", "department", SALES)
POS_OPS = new_position("运营专员", "SCOPE_OPS_POS", "department", OPS)
POS_SAFETY = new_position("安全员", "SCOPE_SAFETY", "shared", None)
POS_HEAD = new_position("法务总监", "SCOPE_HEAD", "independent", None)
check("org fixtures created", all([HQ, SALES, OPS, OTHER, POS_MGR, POS_OPS,
                                  POS_SAFETY, POS_HEAD]))

BASE_RULES = ["menu_contracts", "menu_dashboard", "menu_approvals"]
OWNER_RULES = BASE_RULES + [
    "contract_create", "contract_grant", "contract_edit",
    "contract_manage_files", "data_scope_department",
]
UID_SALES, U_SALES_MEMBER, _ = new_user(
    "scope_sales_member", "销售成员", SALES, None,
    BASE_RULES + ["data_scope_department"],
)
UID_MGR, U_SALES_MGR, _ = new_user(
    "scope_sales_mgr", "销售经理甲", SALES, POS_MGR, BASE_RULES,
)
UID_SAFETY_S, U_SAFETY_SALES, _ = new_user(
    "scope_safety_sales", "安全员甲", SALES, POS_SAFETY, BASE_RULES,
)
UID_SAFETY_O, U_SAFETY_OPS, _ = new_user(
    "scope_safety_ops", "安全员乙", OPS, POS_SAFETY, BASE_RULES,
)
UID_OWNER, U_OWNER, _ = new_user(
    "scope_owner", "受限发起人", SALES, None, OWNER_RULES,
)
UID_NO_DEPT, U_NO_DEPT, _ = new_user(
    "scope_nodept", "无部门人员", None, None, BASE_RULES,
)
UID_HQ_BOSS, U_HQ_BOSS, _ = new_user(
    "scope_hq_boss", "总部负责人", HQ, None,
    BASE_RULES + ["data_scope_department_tree", "contract_edit"],
)
UID_HQ_PEER, U_HQ_PEER, _ = new_user(
    "scope_hq_peer", "总部成员", HQ, None,
    BASE_RULES + ["data_scope_department"],
)
UID_OPS_BOSS, U_OPS_BOSS, _ = new_user(
    "scope_ops_boss", "运营负责人", OPS, None,
    BASE_RULES + ["data_scope_department_tree"],
)
UID_LIMITED, U_LIMITED, _ = new_user(
    "scope_limited", "只读授权人", SALES, None, BASE_RULES,
)
check("users created", all([UID_SALES, UID_MGR, UID_SAFETY_S, UID_SAFETY_O,
                           UID_OWNER, UID_NO_DEPT, UID_HQ_BOSS, UID_HQ_PEER,
                           UID_OPS_BOSS, UID_LIMITED]))


print("\n[A] Multi-object access scopes with per-object permission flags")
r = create_contract(H, "多对象逐项权限合同", OTHER, [
    {"subject_type": "department", "department_id": SALES,
     "permissions": flags(1)},
    {"subject_type": "position", "department_id": SALES,
     "position_id": POS_MGR, "permissions": flags(1, 1, 1, 0)},
    {"subject_type": "user", "user_id": UID_LIMITED,
     "permissions": flags(1, 0, 0, 0)},
    {"subject_type": "user", "user_id": UID_SALES,
     "permissions": flags(1, 1, 1, 0)},
])
CID1 = data(r).get("id")
check("create contract with per-object scopes 200", r.status_code == 200 and CID1,
      f"{r.status_code} {jr(r)}")
rows = grant_rows(CID1)
check("four atomic scope rows persisted", len(rows) == 4, str(rows))
row_dept = next((x for x in rows if x["subject_type"] == "department"), None)
row_pos = next((x for x in rows if x["subject_type"] == "position"), None)
row_lim = next((x for x in rows if x["subject_type"] == "user"
                and x["user_id"] == UID_LIMITED), None)
row_mem = next((x for x in rows if x["subject_type"] == "user"
                and x["user_id"] == UID_SALES), None)
check("department row flags view-only",
      row_dept and row_dept["department_id"] == SALES and row_dept["can_view"] == 1
      and row_dept["can_edit"] == 0 and row_dept["can_delete"] == 0, str(row_dept))
check("position row anchored in selected department with own flags",
      row_pos and row_pos["department_id"] == SALES
      and row_pos["position_id"] == POS_MGR and row_pos["can_edit"] == 1
      and row_pos["can_manage_files"] == 1, str(row_pos))
check("limited user row view-only",
      row_lim and row_lim["can_view"] == 1 and row_lim["can_edit"] == 0
      and row_lim["can_manage_files"] == 0, str(row_lim))
check("member user row edit+files",
      row_mem and row_mem["can_edit"] == 1 and row_mem["can_manage_files"] == 1,
      str(row_mem))

d_lim = data(client.get(f"/api/contracts/{CID1}", headers=U_LIMITED)).get("permissions") or {}
check("view-only user sees contract but cannot edit/files",
      view_status(U_LIMITED, CID1) == 200 and d_lim.get("can_edit") is False
      and d_lim.get("can_write_files") is False and d_lim.get("can_delete") is False,
      str(d_lim))
d_mem = data(client.get(f"/api/contracts/{CID1}", headers=U_SALES_MEMBER)).get("permissions") or {}
check("user with edit+files gets matching capabilities",
      view_status(U_SALES_MEMBER, CID1) == 200 and d_mem.get("can_edit") is True
      and d_mem.get("can_write_files") is True and d_mem.get("can_delete") is False,
      str(d_mem))
d_mgr = data(client.get(f"/api/contracts/{CID1}", headers=U_SALES_MGR)).get("permissions") or {}
check("position holder gets position row flags",
      view_status(U_SALES_MGR, CID1) == 200 and d_mgr.get("can_edit") is True
      and d_mgr.get("can_write_files") is True, str(d_mgr))
d_sales = data(client.get(f"/api/contracts/{CID1}", headers=U_SAFETY_SALES)).get("permissions") or {}
check("department grant gives view only to dept members",
      view_status(U_SAFETY_SALES, CID1) == 200 and d_sales.get("can_edit") is False,
      str(d_sales))

print("\n[B] Data-scope containment (含授权对象的用户可查看)")
check("tree-scope parent manager sees contract via grant anchor containment",
      view_status(U_HQ_BOSS, CID1) == 200 and CID1 in list_ids(U_HQ_BOSS),
      f"{view_status(U_HQ_BOSS, CID1)} {list_ids(U_HQ_BOSS)}")
d_boss = data(client.get(f"/api/contracts/{CID1}", headers=U_HQ_BOSS)).get("permissions") or {}
check("containment grants view, not edit",
      d_boss.get("can_edit") is False, str(d_boss))
r = client.put(f"/api/contracts/{CID1}", headers=U_HQ_BOSS,
               json=contract_payload("越权编辑", OTHER))
check("containment viewer cannot edit via PUT", r.status_code == 403,
      f"{r.status_code} {str(jr(r))[:160]}")
check("own-department scope cannot see unrelated primary dept via containment",
      view_status(U_HQ_PEER, CID1) == 403 and CID1 not in list_ids(U_HQ_PEER),
      f"{view_status(U_HQ_PEER, CID1)}")
check("unrelated department-tree scope cannot see",
      view_status(U_OPS_BOSS, CID1) == 403 and CID1 not in list_ids(U_OPS_BOSS),
      f"{view_status(U_OPS_BOSS, CID1)}")
admin_detail = data(client.get(f"/api/contracts/{CID1}", headers=H))
managers_view = admin_detail.get("managers") or []
check("detail exposes subject_type and anchor department",
      any(m.get("subject_type") == "position" and m.get("department_id") == SALES
          and m.get("department_name") == "权限销售部" for m in managers_view),
      str(managers_view))


print("\n[C] Department-less positions and users")
r = create_contract(H, "无部门职位授权合同", OTHER, [
    {"subject_type": "position", "position_id": POS_SAFETY,
     "permissions": flags(1, 0, 0, 0)},
])
CID2 = data(r).get("id")
check("grant department-less shared position 200", r.status_code == 200 and CID2,
      f"{r.status_code} {jr(r)}")
prow = next((x for x in grant_rows(CID2)
             if x["subject_type"] == "position"), None)
check("no-department position row has null anchor",
      prow and prow["department_id"] is None and prow["position_id"] == POS_SAFETY,
      str(prow))
check("both holders of shared position can view",
      view_status(U_SAFETY_SALES, CID2) == 200
      and view_status(U_SAFETY_OPS, CID2) == 200,
      f"{view_status(U_SAFETY_SALES, CID2)} {view_status(U_SAFETY_OPS, CID2)}")
check("scope containing a holder dept also views (inclusion via holder)",
      view_status(U_OPS_BOSS, CID2) == 200, str(view_status(U_OPS_BOSS, CID2)))
check("unrelated scope does not view no-anchor position grant",
      view_status(U_HQ_PEER, CID2) == 403, str(view_status(U_HQ_PEER, CID2)))

r = create_contract(H, "无部门人员授权合同", OTHER, [
    {"subject_type": "user", "user_id": UID_NO_DEPT,
     "permissions": flags(1, 0, 0, 0)},
])
CID3 = data(r).get("id")
check("grant user without department 200", r.status_code == 200 and CID3,
      f"{r.status_code} {jr(r)}")
check("no-department user can view own grant",
      view_status(U_NO_DEPT, CID3) == 200, str(view_status(U_NO_DEPT, CID3)))
check("department scopes cannot include no-department user",
      view_status(U_OPS_BOSS, CID3) == 403
      and view_status(U_HQ_BOSS, CID3) == 403,
      f"{view_status(U_OPS_BOSS, CID3)} {view_status(U_HQ_BOSS, CID3)}")


print("\n[D] Assignable scope, candidates and flag ceiling")
opt = data(client.get("/api/contracts/access-options", headers=U_OWNER))
dept_ids = {d["id"] for d in opt.get("departments") or []}
pos_ids = {p["id"] for p in opt.get("positions") or []}
user_ids = {u["id"] for u in opt.get("users") or []}
check("department-scope actor sees only own department",
      dept_ids == {SALES}, str(dept_ids))
check("positions filtered by applicability to allowed departments",
      POS_MGR in pos_ids and POS_SAFETY in pos_ids and POS_HEAD in pos_ids
      and POS_OPS not in pos_ids, str(pos_ids))
check("users filtered to allowed department subtree",
      UID_SALES in user_ids and UID_MGR in user_ids and UID_LIMITED in user_ids
      and UID_SAFETY_O not in user_ids and UID_NO_DEPT not in user_ids,
      str(user_ids))
ceil = opt.get("flag_ceiling") or {}
check("flag ceiling reflects actor keys",
      ceil.get("view") is True and ceil.get("edit") is True
      and ceil.get("files") is True and ceil.get("delete") is False, str(ceil))
scope_info = opt.get("assign_scope") or {}
check("assign scope metadata",
      scope_info.get("scope") == "department"
      and scope_info.get("can_grant_departments") is True
      and scope_info.get("allow_ungrouped_positions") is False,
      str(scope_info))

r = create_contract(U_OWNER, "越界部门", SALES, [
    {"subject_type": "department", "department_id": OPS, "permissions": flags(1)},
])
check("actor cannot grant department outside scope", r.status_code == 422,
      f"{r.status_code} {jr(r)}")
r = create_contract(U_OWNER, "越界人员", SALES, [
    {"subject_type": "user", "user_id": UID_SAFETY_O, "permissions": flags(1)},
])
check("actor cannot grant user outside scope", r.status_code == 422,
      f"{r.status_code} {jr(r)}")
r = create_contract(U_OWNER, "越界无部门人员", SALES, [
    {"subject_type": "user", "user_id": UID_NO_DEPT, "permissions": flags(1)},
])
check("department-scope actor cannot grant no-department user", r.status_code == 422,
      f"{r.status_code} {jr(r)}")
r = create_contract(U_OWNER, "共享职位缺少部门锚点", SALES, [
    {"subject_type": "position", "position_id": POS_SAFETY,
     "permissions": flags(1)},
])
check("restricted actor must anchor shared position to a department",
      r.status_code == 422, f"{r.status_code} {jr(r)}")
r = create_contract(U_OWNER, "负责人授予四项本地能力", SALES, [
    {"subject_type": "department", "department_id": SALES,
     "permissions": flags(1, 1, 1, 1)},
])
check("owner can grant all four contract-local capabilities", r.status_code == 200,
      f"{r.status_code} {jr(r)}")

r = create_contract(U_OWNER, "受限发起人授权合同", SALES, [
    {"subject_type": "department", "department_id": SALES,
     "permissions": flags(1, 0, 0, 0)},
    {"subject_type": "position", "department_id": SALES,
     "position_id": POS_MGR, "permissions": flags(1, 1, 1, 0)},
    {"subject_type": "user", "user_id": UID_LIMITED,
     "permissions": flags(1, 1, 1, 0)},
])
CID4 = data(r).get("id")
check("owner creates scoped contract inside allowed range", r.status_code == 200 and CID4,
      f"{r.status_code} {jr(r)}")
if CID4:
    rows4 = grant_rows(CID4)
    check("owner contract persisted 3 scoped rows", len(rows4) == 3, str(rows4))
    check("owner contract anchored to own department",
          data(client.get(f"/api/contracts/{CID4}", headers=H))
          .get("contract", {}).get("department_id") == SALES)


print("\n[E] Multi-select departments / positions and duplicate merge")
r = create_contract(H, "多部门多选合同", HQ, [
    {"subject_type": "department", "department_id": SALES,
     "permissions": flags(1, 0, 0, 0)},
    {"subject_type": "department", "department_id": SALES,
     "permissions": flags(0, 1, 1, 0)},
    {"subject_type": "department", "department_id": OPS,
     "permissions": flags(0, 0, 0, 1)},
])
CID5 = data(r).get("id")
check("create multi-department scoped contract 200", r.status_code == 200 and CID5,
      f"{r.status_code} {jr(r)}")
if CID5:
    rows5 = grant_rows(CID5)
    by_dept = {row["department_id"]: row for row in rows5}
    check("duplicate department merged flags (union)",
          len(rows5) == 2 and by_dept[SALES]["can_view"] == 1
          and by_dept[SALES]["can_edit"] == 1
          and by_dept[SALES]["can_manage_files"] == 1, str(rows5))
    check("sibling department keeps its own distinct flags",
          by_dept[OPS]["can_view"] == 1 and by_dept[OPS]["can_delete"] == 1
          and by_dept[OPS]["can_edit"] == 0, str(by_dept.get(OPS)))
    check("member of delete-granted department gets delete capability",
          (data(client.get(f"/api/contracts/{CID5}", headers=U_SAFETY_OPS))
           .get("permissions") or {}).get("can_delete") is True,
          str(data(client.get(f"/api/contracts/{CID5}", headers=U_SAFETY_OPS))))

r = create_contract(H, "多职位多选合同", OTHER, [
    {"subject_type": "position", "position_id": POS_SAFETY,
     "permissions": flags(1, 0, 0, 0)},
    {"subject_type": "position", "position_id": POS_HEAD,
     "permissions": flags(1, 1, 0, 0)},
])
CID6 = data(r).get("id")
check("create multi-position scoped contract 200", r.status_code == 200 and CID6,
      f"{r.status_code} {jr(r)}")
if CID6:
    rows6 = grant_rows(CID6)
    pos_flags = {row["position_id"]: row for row in rows6}
    check("each department-less position keeps its own flags",
          len(rows6) == 2 and pos_flags[POS_SAFETY]["can_edit"] == 0
          and pos_flags[POS_HEAD]["can_edit"] == 1
          and all(row["department_id"] is None for row in rows6), str(rows6))


print("\n[F] Sync unified access scopes on existing contract")
r = client.put(f"/api/contracts/{CID1}/access-scopes", headers=H, json={
    "access_scopes": [
        {"subject_type": "department", "department_id": SALES,
         "permissions": flags(1, 0, 0, 0)},
        {"subject_type": "user", "user_id": UID_LIMITED,
         "permissions": flags(1, 1, 0, 0)},
    ],
})
check("sync access scopes 200", r.status_code == 200, f"{r.status_code} {jr(r)}")
rows_sync = grant_rows(CID1)
check("sync replaces previous scope rows", len(rows_sync) == 2, str(rows_sync))
d_lim2 = data(client.get(f"/api/contracts/{CID1}", headers=U_LIMITED)).get("permissions") or {}
check("synced permission applies immediately", d_lim2.get("can_edit") is True,
      str(d_lim2))
r = client.put(f"/api/contracts/{CID1}/access-scopes", headers=H, json={
    "access_scopes": "not-json",
})
check("invalid sync payload rejected 422", r.status_code == 422,
      f"{r.status_code} {jr(r)}")

print("\n" + "=" * 72)
print(f"RESULT: {len(PASS)} passed, {len(FAIL)} failed")
print("=" * 72)
if FAIL:
    for name, detail in FAIL:
        print(f"  FAILED: {name} :: {detail}")
    sys.exit(1)
