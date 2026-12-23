"""E2E: 数据范围（功能权限与数据范围分离，部门内职位受部门数据范围掣肘）。

场景：
- 默认 viewer/business 仅本部门（+本人/被授权合同）；approver 仅审批 + 本人/被授权。
- 部门通用/部门独有职位规则不能突破部门数据范围上限（如各部门「部长」授予
  data_scope_all 仍只能看本部门合同）。
- 法务部/法律部：把 data_scope_all 授予部门（部门规则）→ 部门成员（含其部长）
  可查看全部部门合同。
- 独立于部门的职位可授予 data_scope_all（如集团法务总监）。
- 本部门及下级部门范围 data_scope_department_tree 生效；个人特例可覆盖。
"""
import json
import os
import tempfile

TMP = tempfile.mkdtemp(prefix="cm-e2e-data-scope-")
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


def login(username, password="Pass@123"):
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    return {"Authorization": "Bearer " + jr(r)["data"]["token"]}


H = login("admin", "Admin@123")


def make_dept(name, code, parent_id=None):
    r = client.post("/api/departments", headers=H, json={
        "name": name, "code": code, "parent_id": parent_id,
        "is_active": True, "permissions": [],
    })
    return (jr(r).get("data") or {}).get("id")


def update_dept(dept_id, name, code, parent_id, permissions):
    return client.put(f"/api/departments/{dept_id}", headers=H, json={
        "name": name, "code": code, "parent_id": parent_id,
        "is_active": True, "permissions": permissions,
    })


def make_position(name, code, scope, department_id=None, permissions=None):
    payload = {"name": name, "code": code, "scope": scope,
               "permissions": permissions or []}
    if department_id:
        payload["department_id"] = department_id
    return client.post("/api/positions", headers=H, json=payload)


def user_id_of(username):
    rows = (jr(client.get("/api/admin/users", headers=H)).get("data") or {}).get("items") or []
    row = next((u for u in rows if u["username"] == username), None)
    return row["id"] if row else None


def make_user(username, display, dept_id, role="viewer", position_id=None,
              permissions=None):
    r = client.post("/api/admin/users", headers=H, json={
        "username": username, "display_name": display, "password": "Pass@123",
        "role": role, "department_id": dept_id, "position_id": position_id,
        "permissions": permissions or [], "gender": "", "email": "",
    })
    return r, user_id_of(username)


def update_user(uid, display, role, dept_id, position_id=None, permissions=None):
    return client.put(f"/api/admin/users/{uid}", headers=H, json={
        "display_name": display, "role": role, "department_id": dept_id,
        "position_id": position_id, "permissions": permissions or [],
        "gender": "", "email": "",
    })


def make_contract(title, dept_name, token=None):
    r = client.post("/api/contracts", headers=token or H, json={
        "title": title, "contract_type": "服务协议",
        "counterparty": "数据范围测试公司", "currency": "CNY",
        "pricing_type": "fixed_total", "amount": "1000", "fee_items": [],
        "start_date": "2026-01-01", "signed_date": "2026-01-02",
        "end_date": "2026-12-31", "department": dept_name,
    })
    return (jr(r).get("data") or {}).get("id")


def list_ids(token):
    r = client.get("/api/contracts?page_size=100", headers=token)
    return {i["id"] for i in (jr(r).get("data") or {}).get("items", [])}


def can_view(token, cid):
    return client.get(f"/api/contracts/{cid}", headers=token).status_code == 200


D_S1 = make_dept("数据范围业务一部", "DS_S1")
D_S1C = make_dept("数据范围业务一部华东", "DS_S1C", D_S1)
D_S2 = make_dept("数据范围业务二部", "DS_S2")
D_LEGAL = make_dept("数据范围法律部", "DS_LEGAL")
D_DOC = make_dept("数据范围合同部", "DS_DOC")
check("departments created", all([D_S1, D_S1C, D_S2, D_LEGAL, D_DOC]))

c_s1 = make_contract("业务一部合同", "数据范围业务一部")
c_s1c = make_contract("业务一部华东合同", "数据范围业务一部华东")
c_s2 = make_contract("业务二部合同", "数据范围业务二部")
c_legal = make_contract("法律部合同", "数据范围法律部")
check("contracts created", all([c_s1, c_s1c, c_s2, c_legal]),
      str([c_s1, c_s1c, c_s2, c_legal]))

r, U_S1_ID = make_user("ds_s1", "业务一部员工", D_S1)
check("user s1 created", r.status_code == 200 and U_S1_ID, f"{r.status_code} {jr(r)}")
r, U_S1C_ID = make_user("ds_s1c", "业务一部华东员工", D_S1C)
check("user s1c created", r.status_code == 200 and U_S1C_ID, f"{r.status_code}")
r, U_S2_ID = make_user("ds_s2", "业务二部员工", D_S2)
check("user s2 created", r.status_code == 200 and U_S2_ID, f"{r.status_code}")
r, U_LEGAL_ID = make_user("ds_legal", "法律部员工", D_LEGAL)
check("user legal created", r.status_code == 200 and U_LEGAL_ID, f"{r.status_code}")
U_S1 = login("ds_s1")
U_S1C = login("ds_s1c")
U_S2 = login("ds_s2")
U_LEGAL = login("ds_legal")

# =====================================================================
# 1. 默认数据范围：本部门（+本人/被授权）
# =====================================================================
print("\n[1] 默认数据范围（viewer/business 本部门）")
check("default viewer sees own department only",
      list_ids(U_S1) == {c_s1}, str(list_ids(U_S1)))
check("default viewer cannot view other department detail",
      not can_view(U_S1, c_s2) and not can_view(U_S1, c_legal), "")
check("default legal-dept member sees only legal dept contract",
      list_ids(U_LEGAL) == {c_legal}, str(list_ids(U_LEGAL)))

boot = jr(client.get("/api/meta/bootstrap", headers=U_S1)).get("data") or {}
keys = set((boot.get("permissions") or {}).get("keys") or [])
check("default viewer has department scope key",
      "data_scope_department" in keys and "data_scope_all" not in keys, str(keys & {
          "data_scope_department", "data_scope_department_tree", "data_scope_all"}))

# =====================================================================
# 2. 部门通用职位「部长」授予 data_scope_all → 受部门范围掣肘
# =====================================================================
print("\n[2] 部门内职位受部门数据范围掣肘（各部门部长）")
r = make_position("数据范围部长", "DS_MINISTER", "shared",
                  permissions=["menu_contracts", "data_scope_all",
                               "data_scope_department_tree"])
pos_minister = (jr(r).get("data") or {}).get("id")
check("shared minister position created", r.status_code == 200 and pos_minister,
      f"{r.status_code} {jr(r)}")
r = update_user(U_S1_ID, "业务一部员工", "viewer", D_S1, pos_minister)
check("assign shared minister position to s1", r.status_code == 200, f"{r.status_code} {jr(r)}")
r = update_user(U_LEGAL_ID, "法律部员工", "viewer", D_LEGAL, pos_minister)
check("assign shared minister position to legal", r.status_code == 200, f"{r.status_code}")
U_S1 = login("ds_s1")
U_LEGAL = login("ds_legal")

check("minister in sales1 still limited to own department",
      list_ids(U_S1) == {c_s1} and not can_view(U_S1, c_s2)
      and not can_view(U_S1, c_legal), str(list_ids(U_S1)))
check("minister in legal dept still limited before department grant",
      list_ids(U_LEGAL) == {c_legal}, str(list_ids(U_LEGAL)))

boot = jr(client.get("/api/meta/bootstrap", headers=U_S1)).get("data") or {}
keys = set((boot.get("permissions") or {}).get("keys") or [])
check("position data_scope_all clamped by department cap",
      "data_scope_all" not in keys and "data_scope_department_tree" not in keys
      and "data_scope_department" in keys,
      str(keys & {"data_scope_department", "data_scope_department_tree", "data_scope_all"}))

exp = jr(client.get(f"/api/admin/users/{U_S1_ID}/permissions", headers=H)).get("data") or {}
by_key = {i["key"]: i for i in (exp.get("items") or [])}
check("explain marks position data_scope_all restricted",
      by_key.get("data_scope_all", {}).get("effective") is False
      and by_key.get("data_scope_all", {}).get("position_restricted") is True,
      str(by_key.get("data_scope_all")))
check("explain resolved data_scope is department",
      exp.get("data_scope") == "department", str(exp.get("data_scope")))

# =====================================================================
# 3. 法律部授予部门级 data_scope_all → 可见全部部门合同
# =====================================================================
print("\n[3] 法律部部门规则授予 data_scope_all → 跨部门可见")
r = update_dept(D_LEGAL, "数据范围法律部", "DS_LEGAL", None, ["data_scope_all"])
check("grant data_scope_all to legal department", r.status_code == 200,
      f"{r.status_code} {jr(r)}")
U_LEGAL = login("ds_legal")
all_ids = {c_s1, c_s1c, c_s2, c_legal}
check("legal department member sees all contracts",
      list_ids(U_LEGAL) == all_ids and can_view(U_LEGAL, c_s1)
      and can_view(U_LEGAL, c_s2), str(list_ids(U_LEGAL)))
boot = jr(client.get("/api/meta/bootstrap", headers=U_LEGAL)).get("data") or {}
keys = set((boot.get("permissions") or {}).get("keys") or [])
check("legal department member gets data_scope_all key", "data_scope_all" in keys,
      str(keys & {"data_scope_all"}))
exp = jr(client.get(f"/api/admin/users/{U_LEGAL_ID}/permissions", headers=H)).get("data") or {}
by_key = {i["key"]: i for i in (exp.get("items") or [])}
check("explain source of data_scope_all is department allow",
      by_key.get("data_scope_all", {}).get("effective") is True
      and by_key.get("data_scope_all", {}).get("department_rule") == "allow",
      str(by_key.get("data_scope_all")))

# 普通部门（业务一部）仍只可见本部门，不受法律部规则影响
check("sales1 still limited after legal department change",
      list_ids(U_S1) == {c_s1}, str(list_ids(U_S1)))

# =====================================================================
# 4. 独立于部门的职位授予 data_scope_all → 跨部门可见
# =====================================================================
print("\n[4] 独立于部门的职位可授予跨部门数据范围")
r = make_position("数据范围集团法务总监", "DS_GROUP_LEGAL", "independent",
                  permissions=["menu_contracts", "data_scope_all"])
pos_indep = (jr(r).get("data") or {}).get("id")
check("independent legal position created", r.status_code == 200 and pos_indep,
      f"{r.status_code} {jr(r)}")
r = update_user(U_S2_ID, "业务二部员工", "viewer", D_S2, pos_indep)
check("assign independent position to s2", r.status_code == 200, f"{r.status_code} {jr(r)}")
U_S2 = login("ds_s2")
check("independent position holder sees all contracts",
      list_ids(U_S2) == all_ids and can_view(U_S2, c_s1)
      and can_view(U_S2, c_legal), str(list_ids(U_S2)))
exp = jr(client.get(f"/api/admin/users/{U_S2_ID}/permissions", headers=H)).get("data") or {}
by_key = {i["key"]: i for i in (exp.get("items") or [])}
check("independent position data_scope_all effective",
      by_key.get("data_scope_all", {}).get("effective") is True
      and by_key.get("data_scope_all", {}).get("source") == "岗位允许",
      str(by_key.get("data_scope_all")))

# =====================================================================
# 5. 本部门及下级部门范围 + 个人特例
# =====================================================================
print("\n[5] 本部门及下级部门范围 / 个人特例")
# 先移除业务一部员工的部长职位，便于验证部门规则
update_user(U_S1_ID, "业务一部员工", "viewer", D_S1, None)
r = update_dept(D_S1, "数据范围业务一部", "DS_S1", None,
                ["data_scope_department_tree"])
check("grant department_tree to sales1", r.status_code == 200, f"{r.status_code} {jr(r)}")
U_S1 = login("ds_s1")
check("parent department user sees own + descendant contracts",
      list_ids(U_S1) == {c_s1, c_s1c}
      and can_view(U_S1, c_s1c) and not can_view(U_S1, c_s2),
      str(list_ids(U_S1)))
U_S1C = login("ds_s1c")
check("descendant department user sees only own subtree",
      list_ids(U_S1C) == {c_s1c} and not can_view(U_S1C, c_s1),
      str(list_ids(U_S1C)))

# 个人特例可授予跨部门范围（最高优先级）
r, U_P_ID = make_user("ds_personal", "个人特例用户", D_S2, "viewer",
                      None, ["data_scope_all"])
check("personal override user created", r.status_code == 200 and U_P_ID, f"{r.status_code}")
U_P = login("ds_personal")
check("personal rule grants cross-department scope",
      list_ids(U_P) == all_ids and can_view(U_P, c_s1), str(list_ids(U_P)))

# 部门规则可禁止默认范围（降为仅本人/被授权）
r = update_dept(D_S2, "数据范围业务二部", "DS_S2", None,
                ["!data_scope_department"])
check("deny department scope on sales2", r.status_code == 200, f"{r.status_code} {jr(r)}")
r, U_SELF_ID = make_user("ds_self", "仅本人用户", D_S2, "viewer")
check("self-only user created", r.status_code == 200 and U_SELF_ID, f"{r.status_code}")
U_SELF = login("ds_self")
check("denied department scope leaves no contract visibility",
      list_ids(U_SELF) == set() and not can_view(U_SELF, c_s2),
      str(list_ids(U_SELF)))

# approver 默认仅审批合同与本人/被授权合同，不吃部门数据范围
# （选一个未配置数据范围规则的部门，避免部门规则本身授予范围）
r, U_APPR_ID = make_user("ds_approver", "审批人", D_DOC, "approver")
check("approver user created", r.status_code == 200 and U_APPR_ID, f"{r.status_code}")
U_APPR = login("ds_approver")
boot = jr(client.get("/api/meta/bootstrap", headers=U_APPR)).get("data") or {}
keys = set((boot.get("permissions") or {}).get("keys") or [])
check("approver default has no department data scope",
      "data_scope_department" not in keys and "data_scope_all" not in keys,
      str(keys & {"data_scope_department", "data_scope_department_tree", "data_scope_all"}))
check("approver cannot see department contracts without approval",
      list_ids(U_APPR) == set() and not can_view(U_APPR, c_s1), str(list_ids(U_APPR)))

print("\n" + "=" * 72)
print(f"RESULT: {len(PASS)} passed, {len(FAIL)} failed")
if FAIL:
    for name, detail in FAIL:
        print(f"  FAILED: {name} :: {detail}")
    sys.exit(1)
