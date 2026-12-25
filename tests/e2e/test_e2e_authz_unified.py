"""E2E: 统一授权架构（用户/部门/职位 + 职位三种归属）与固定金额允许为 0。

覆盖：
- 固定金额模式（付款/收款）及混合模式金额可为 0，空值/负数仍拒绝
- 职位三种归属：部门通用 / 部门独有（含下级）/ 独立于部门；分配校验与归属变更
- 合同管理人授权对象支持用户 / 部门（含下级）/ 职位，查看/修改/文件/删除粒度生效
- 职位删除清理合同授权；部门授权覆盖下级部门
"""
import io
import json
import os
import tempfile

TMP = tempfile.mkdtemp(prefix="cm-e2e-authz-unified-")
os.environ["DATABASE_PATH"] = os.path.join(TMP, "test.db")
os.environ["UPLOAD_FOLDER"] = os.path.join(TMP, "uploads")
os.environ["SCHEDULER_ENABLED"] = "0"
os.environ["SEED_AUTO"] = "1"
os.environ["ADMIN_PASSWORD"] = "Admin@123"
os.environ["PDF_CONVERTER"] = "builtin"

import sys  # noqa: E402
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))  # noqa: E402

from app import create_app  # noqa: E402
from _legacy_roles import seed_legacy_roles  # noqa: E402

app = create_app()
app.config["TESTING"] = True
seed_legacy_roles(app)
client = app.test_client()
PASS, FAIL = [], []
PDF = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF\n"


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


def make_position(name, code, scope=None, department_id=None, permissions=None):
    payload = {"name": name, "code": code, "permissions": permissions or []}
    if scope is not None:
        payload["scope"] = scope
    if department_id is not None:
        payload["department_id"] = department_id
    return client.post("/api/positions", headers=H, json=payload)


def make_user(username, display, dept_id, role="viewer", position_id=None):
    r = client.post("/api/admin/users", headers=H, json={
        "username": username, "display_name": display, "password": "Pass@123",
        "role": role, "department_id": dept_id, "position_id": position_id,
        "permissions": [], "gender": "", "email": "",
    })
    return r


def contract_payload(title, pricing_type="fixed_total", amount="10000",
                     department="权限架构合同部", fee_items=None):
    return {
        "title": title, "contract_type": "服务协议",
        "counterparty": "授权架构测试公司", "currency": "CNY",
        "pricing_type": pricing_type, "amount": amount,
        "fee_items": fee_items or [],
        "start_date": "2026-01-01", "signed_date": "2026-01-02",
        "end_date": "2026-12-31", "department": department,
    }


DOC_DEPT = "权限架构合同部"
make_dept(DOC_DEPT, "UA_DOC")
FEE = [{"item_name": "污泥", "unit_price": "800", "price_unit": "吨"}]

# =====================================================================
# 1. 固定金额允许等于 0
# =====================================================================
print("\n[1] 固定金额允许为 0")
r = client.post("/api/contracts", headers=H,
                json=contract_payload("零金额付款合同", "fixed_total", "0"))
c_zero = (jr(r).get("data") or {}).get("id")
check("fixed_total accepts 0", r.status_code in (200, 201) and bool(c_zero),
      f"{r.status_code} {str(jr(r))[:200]}")
if c_zero:
    d = jr(client.get(f"/api/contracts/{c_zero}", headers=H)).get("data") or {}
    check("zero amount persisted", float((d.get("contract") or {}).get("amount") or 0) == 0,
          str((d.get("contract") or {}).get("amount")))

r = client.post("/api/contracts", headers=H,
                json=contract_payload("零金额收款合同", "receivable_fixed", "0.00"))
c_zero_recv = (jr(r).get("data") or {}).get("id")
check("receivable_fixed accepts 0", r.status_code in (200, 201) and bool(c_zero_recv),
      f"{r.status_code} {str(jr(r))[:200]}")

r = client.post("/api/contracts", headers=H,
                json=contract_payload("零金额混合合同", "mixed", "0", fee_items=FEE))
c_zero_mixed = (jr(r).get("data") or {}).get("id")
check("mixed accepts 0 amount with fee rows", r.status_code in (200, 201) and bool(c_zero_mixed),
      f"{r.status_code} {str(jr(r))[:200]}")

r = client.post("/api/contracts", headers=H,
                json=contract_payload("空金额付款合同", "fixed_total", ""))
check("fixed_total still rejects empty amount", r.status_code == 422, str(r.status_code))
r = client.post("/api/contracts", headers=H,
                json=contract_payload("负金额付款合同", "fixed_total", "-1"))
check("fixed_total rejects negative", r.status_code == 422, str(r.status_code))
r = client.post("/api/contracts", headers=H,
                json=contract_payload("空金额混合合同", "mixed", "", fee_items=FEE))
check("mixed still rejects empty amount", r.status_code == 422, str(r.status_code))

# =====================================================================
# 2. 职位三种归属
# =====================================================================
print("\n[2] 职位归属：部门通用 / 部门独有 / 独立于部门")
HQ = make_dept("架构总部", "UA_HQ")
CHILD = make_dept("架构子部门", "UA_CHILD", HQ)
OTHER = make_dept("架构其他部门", "UA_OTHER")
check("org departments created", all([HQ, CHILD, OTHER]), f"{HQ} {CHILD} {OTHER}")

# 部门通用职位
r = make_position("架构通用岗", "UA_SHARED", "shared")
pos_shared = (jr(r).get("data") or {}).get("id")
check("create shared position", r.status_code == 200 and bool(pos_shared),
      f"{r.status_code} {str(jr(r))[:160]}")

# 部门独有职位（总部）
r = make_position("架构总部专岗", "UA_DEPT", "department", HQ)
pos_dept = (jr(r).get("data") or {}).get("id")
check("create department position", r.status_code == 200 and bool(pos_dept),
      f"{r.status_code} {str(jr(r))[:160]}")
r = make_position("缺部门独有岗", "UA_DEPT_BAD", "department", None)
check("department scope requires department", r.status_code == 422, str(r.status_code))

# 独立于部门职位
r = make_position("架构独立岗", "UA_INDEP", "independent", OTHER)
pos_indep = (jr(r).get("data") or {}).get("id")
check("create independent position", r.status_code == 200 and bool(pos_indep),
      f"{r.status_code} {str(jr(r))[:160]}")
r = make_position("非法归属岗", "UA_BAD", "unknown")
check("invalid scope rejected", r.status_code == 422, str(r.status_code))

# 列表与归属信息
items = (jr(client.get("/api/positions", headers=H)).get("data") or {}).get("items") or []
pmap = {p["id"]: p for p in items}
check("list exposes position scopes",
      pmap.get(pos_shared, {}).get("scope") == "shared"
      and pmap.get(pos_dept, {}).get("scope") == "department"
      and pmap.get(pos_dept, {}).get("department_id") == HQ
      and pmap.get(pos_indep, {}).get("scope") == "independent"
      and pmap.get(pos_indep, {}).get("department_id") is None,
      str((pmap.get(pos_shared), pmap.get(pos_dept), pmap.get(pos_indep))))

# 创建用户测试三种归属的分配
r = make_user("ua_hq", "总部用户", HQ, "viewer", pos_dept)
u_hq = next((u["id"] for u in (jr(client.get("/api/admin/users", headers=H)).get("data") or {}).get("items", [])
             if u["username"] == "ua_hq"), None)
check("dept position assignable in owning department", r.status_code == 200, str(r.status_code))
r = make_user("ua_child", "子部门用户", CHILD, "viewer", pos_dept)
check("dept position assignable in descendant department", r.status_code == 200, str(r.status_code))
r = make_user("ua_other_dept", "其他部门用户", OTHER, "viewer", pos_dept)
check("dept position rejected in unrelated department", r.status_code == 422, str(r.status_code))
r = make_user("ua_other_shared", "通用岗用户", OTHER, "viewer", pos_shared)
check("shared position assignable anywhere", r.status_code == 200, str(r.status_code))
r = make_user("ua_other_indep", "独立岗用户", OTHER, "viewer", pos_indep)
check("independent position assignable anywhere", r.status_code == 200, str(r.status_code))
r = make_user("ua_no_dept_shared", "无部门通用岗用户", None, "viewer", pos_shared)
check("shared position assignable without department", r.status_code == 200, str(r.status_code))

# 归属变更：部门独有 → 部门通用（清空部门），再改回部门独有时校验用户不匹配
r = client.put(f"/api/positions/{pos_dept}", headers=H, json={
    "name": "架构总部专岗", "code": "UA_DEPT", "scope": "shared",
    "permissions": [],
})
check("change department position to shared", r.status_code == 200, f"{r.status_code} {jr(r)}")
items = (jr(client.get("/api/positions", headers=H)).get("data") or {}).get("items") or []
p_dept_now = next((p for p in items if p["id"] == pos_dept), None)
check("shared scope clears department",
      p_dept_now and p_dept_now.get("scope") == "shared" and p_dept_now.get("department_id") is None,
      str(p_dept_now))
r = client.put(f"/api/positions/{pos_dept}", headers=H, json={
    "name": "架构总部专岗", "code": "UA_DEPT", "scope": "department",
    "department_id": OTHER, "permissions": [],
})
check("re-binding dept blocked when users outside new subtree",
      r.status_code == 422, f"{r.status_code} {str(jr(r))[:200]}")
r = client.put(f"/api/positions/{pos_dept}", headers=H, json={
    "name": "架构总部专岗", "code": "UA_DEPT", "scope": "department",
    "department_id": HQ, "permissions": [],
})
check("re-binding dept to matching subtree succeeds", r.status_code == 200,
      f"{r.status_code} {str(jr(r))[:200]}")

# =====================================================================
# 3. 合同管理人授权对象：用户 / 部门（含下级）/ 职位
# =====================================================================
print("\n[3] 合同管理人授权对象：用户 / 部门 / 职位")
r = client.post("/api/contracts", headers=H, json=contract_payload("职位授权测试合同"))
c_pos = (jr(r).get("data") or {}).get("id")
check("position grant contract created", bool(c_pos), f"{r.status_code} {str(jr(r))[:160]}")

U_CHILD = login("ua_child")     # 子部门用户，持有部门独有职位
U_INDEP = login("ua_other_indep")  # 其他部门用户，持有独立职位

check("no grant cannot view position contract",
      client.get(f"/api/contracts/{c_pos}", headers=U_CHILD).status_code == 403,
      str(client.get(f"/api/contracts/{c_pos}", headers=U_CHILD).status_code))

# 职位授权（仅查看）：pos_dept 当前绑定 HQ
r = client.post(f"/api/contracts/{c_pos}/managers", headers=H, json={
    "position_id": pos_dept,
    "permissions": {"view": True, "edit": False, "files": False, "delete": False},
})
check("grant position view-only", r.status_code == 200, f"{r.status_code} {jr(r)}")
check("position holder can view", client.get(f"/api/contracts/{c_pos}", headers=U_CHILD).status_code == 200,
      str(client.get(f"/api/contracts/{c_pos}", headers=U_CHILD).status_code))
check("other position holder cannot view",
      client.get(f"/api/contracts/{c_pos}", headers=U_INDEP).status_code == 403,
      str(client.get(f"/api/contracts/{c_pos}", headers=U_INDEP).status_code))
lst = jr(client.get("/api/contracts?page_size=100", headers=U_CHILD)).get("data") or {}
check("position grant visible in ledger list",
      c_pos in {i["id"] for i in lst.get("items", [])}, str(len(lst.get("items", []))))

r = client.post(f"/api/contracts/{c_pos}/managers", headers=H, json={
    "position_id": pos_dept, "permissions": {"view": True},
})
check("duplicate position grant conflicts", r.status_code == 409, str(r.status_code))
r = client.post(f"/api/contracts/{c_pos}/managers", headers=H, json={
    "position_id": 999999, "permissions": {"view": True},
})
check("missing position rejected", r.status_code == 404, str(r.status_code))
r = client.post(f"/api/contracts/{c_pos}/managers", headers=H, json={
    "position_id": pos_indep,
    "permissions": {"view": False, "edit": False, "files": False, "delete": False},
})
check("position grant all-false rejected", r.status_code == 422, str(r.status_code))

detail_admin = jr(client.get(f"/api/contracts/{c_pos}", headers=H)).get("data") or {}
pos_row = next((m for m in detail_admin.get("managers", []) if m.get("position_id") == pos_dept), None)
check("detail manager row carries position info",
      bool(pos_row and pos_row.get("position_name") == "架构总部专岗"),
      str(detail_admin.get("managers")))
check("detail exposes positions with scope",
      any(p.get("id") == pos_dept and p.get("scope") == "department"
          for p in detail_admin.get("positions", [])),
      str(detail_admin.get("positions")))

# 修改职位授权：允许修改 + 管理文件
r = client.put(f"/api/contracts/{c_pos}/managers/{pos_row['id']}", headers=H, json={
    "permissions": {"view": True, "edit": True, "files": True, "delete": False},
})
check("update position grant flags", r.status_code == 200, f"{r.status_code} {jr(r)}")
edit_payload = contract_payload("职位授权测试合同（已修改）")
r = client.put(f"/api/contracts/{c_pos}", headers=U_CHILD, json=edit_payload)
check("position grant edit works", r.status_code == 200, f"{r.status_code} {str(jr(r))[:200]}")
upload = client.post(
    f"/api/contracts/{c_pos}/files", headers=U_CHILD,
    data={"file_category": "attachment", "file": (io.BytesIO(PDF), "a.pdf")},
    content_type="multipart/form-data",
)
check("position grant files works", upload.status_code == 200,
      f"{upload.status_code} {str(jr(upload))[:160]}")
check("position grant without delete cannot delete",
      client.delete(f"/api/contracts/{c_pos}", headers=U_CHILD, json={}).status_code == 403,
      "delete should be denied")
r = client.put(f"/api/contracts/{c_pos}/managers/{pos_row['id']}", headers=H, json={
    "permissions": {"view": True, "edit": True, "files": True, "delete": True},
})
check("grant delete to position", r.status_code == 200, f"{r.status_code} {jr(r)}")
r = client.delete(f"/api/contracts/{c_pos}", headers=U_CHILD, json={"reason": "职位授权删除"})
check("position grant delete works", r.status_code == 200, f"{r.status_code} {str(jr(r))[:160]}")

# 部门授权覆盖下级部门
r = client.post("/api/contracts", headers=H, json=contract_payload("部门授权继承测试合同"))
c_dept = (jr(r).get("data") or {}).get("id")
r = client.post(f"/api/contracts/{c_dept}/managers", headers=H, json={
    "department_id": HQ, "permissions": {"view": True},
})
check("grant parent department manager", r.status_code == 200, f"{r.status_code} {jr(r)}")
check("descendant department user inherits department grant",
      client.get(f"/api/contracts/{c_dept}", headers=U_CHILD).status_code == 200,
      str(client.get(f"/api/contracts/{c_dept}", headers=U_CHILD).status_code))
check("unrelated department user not covered",
      client.get(f"/api/contracts/{c_dept}", headers=U_INDEP).status_code == 403,
      str(client.get(f"/api/contracts/{c_dept}", headers=U_INDEP).status_code))
lst = jr(client.get("/api/contracts?page_size=100", headers=U_CHILD)).get("data") or {}
check("inherited department contract in ledger list",
      c_dept in {i["id"] for i in lst.get("items", [])}, str(len(lst.get("items", []))))

# 删除职位时清理其合同授权
r = make_position("待删除授权岗", "UA_TEMP", "shared")
pos_temp = (jr(r).get("data") or {}).get("id")
r = client.post("/api/contracts", headers=H, json=contract_payload("职位清理测试合同"))
c_temp = (jr(r).get("data") or {}).get("id")
r = client.post(f"/api/contracts/{c_temp}/managers", headers=H, json={
    "position_id": pos_temp, "permissions": {"view": True},
})
check("grant temporary position", r.status_code == 200, f"{r.status_code} {jr(r)}")
r = client.delete(f"/api/positions/{pos_temp}", headers=H)
check("deleting position removes its contract grants",
      r.status_code == 200 and (jr(r).get("data") or {}).get("removed_grants") == 1,
      f"{r.status_code} {jr(r)}")
detail_temp = jr(client.get(f"/api/contracts/{c_temp}", headers=H)).get("data") or {}
check("position manager row removed after position deletion",
      not any(m.get("position_id") == pos_temp for m in detail_temp.get("managers", [])),
      str(detail_temp.get("managers")))

# 部门删除（无迁移目标）时，合同部门授权一并清理、职位转为部门通用
r = make_dept("待删除架构部门", "UA_DEL")
del_dept = next((d["id"] for d in (jr(client.get("/api/departments", headers=H)).get("data") or {}).get("items", [])
                 if d["code"] == "UA_DEL"), None)
r = make_position("待删除部门岗", "UA_DEL_POS", "department", del_dept)
del_pos = (jr(r).get("data") or {}).get("id")
r = client.post("/api/contracts", headers=H, json=contract_payload("部门清理测试合同"))
c_del = (jr(r).get("data") or {}).get("id")
client.post(f"/api/contracts/{c_del}/managers", headers=H, json={
    "department_id": del_dept, "permissions": {"view": True},
})
r = client.delete(f"/api/departments/{del_dept}", headers=H, json={"migrate_to": "__none__"})
check("delete department with position succeeds", r.status_code == 200, f"{r.status_code} {jr(r)}")
items = (jr(client.get("/api/positions", headers=H)).get("data") or {}).get("items") or []
p_del = next((p for p in items if p["id"] == del_pos), None)
check("orphan position becomes shared after department removal",
      p_del and p_del.get("scope") == "shared" and p_del.get("department_id") is None,
      str(p_del))
d_del = jr(client.get(f"/api/contracts/{c_del}", headers=H)).get("data") or {}
check("department contract grant cleared with department",
      not any(m.get("department_id") == del_dept for m in d_del.get("managers", [])),
      str(d_del.get("managers")))

print("\n" + "=" * 72)
print(f"RESULT: {len(PASS)} passed, {len(FAIL)} failed")
if FAIL:
    for name, detail in FAIL:
        print(f"  FAILED: {name} :: {detail}")
    sys.exit(1)
