"""E2E: 六种计价方式（付款/收款）、合同管理人部门与细粒度权限、台账批量操作。

Run:  python tests/e2e/test_e2e_receivable_managers_bulk.py
"""
import io
import json
import os
import tempfile

TMP = tempfile.mkdtemp(prefix="cm-e2e-rmb-")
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
from app.db import get_db  # noqa: E402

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


def new_dept(name, code):
    r = client.post("/api/departments", headers=H, json={
        "name": name, "code": code, "is_active": True, "permissions": [],
    })
    return (jr(r).get("data") or {}).get("id")


def new_user(username, display_name, role, department_id, permissions=None):
    payload = {
        "username": username, "display_name": display_name,
        "password": "Pass@123", "role": role, "department_id": department_id,
        "position_id": None, "permissions": permissions or [],
        "gender": "", "email": "",
    }
    r = client.post("/api/admin/users", headers=H, json=payload)
    if r.status_code != 200:
        return None, None, r
    rows = (jr(client.get("/api/admin/users", headers=H)).get("data") or {}).get("items") or []
    row = next((u for u in rows if u["username"] == username), None)
    return (row["id"] if row else None), login(username), r


DOC_DEPT = "合同管理部"
new_dept(DOC_DEPT, "M_DOC")

BASE = {
    "contract_type": "服务协议",
    "counterparty": "计价与管理人测试公司",
    "currency": "CNY",
    "start_date": "2026-01-01",
    "signed_date": "2026-01-02",
    "end_date": "2026-12-31",
    "department": DOC_DEPT,
}
FEE = [{"item_name": "污泥", "unit_price": "800", "price_unit": "吨"}]


def create_contract(token, title, pricing_type="fixed_total", amount="10000",
                    fee_items=None, department=DOC_DEPT, **extra):
    payload = {
        **BASE, "title": title, "pricing_type": pricing_type,
        "amount": amount, "fee_items": fee_items or [], "department": department,
    }
    payload.update(extra)
    return client.post("/api/contracts", headers=token, json=payload)


def detail_of(token, cid):
    return client.get(f"/api/contracts/{cid}", headers=token)


# =====================================================================
# 1. 六种计价方式（收款类）
# =====================================================================
print("\n[1] 六种计价方式：收款 / 收款按量 / 收款+收款按量")
r = create_contract(H, "收款固定合同", "receivable_fixed", "50000", fee_items=FEE)
c_recv_fixed = (jr(r).get("data") or {}).get("id")
check("receivable_fixed creates", r.status_code in (200, 201) and bool(c_recv_fixed),
      f"{r.status_code} {str(jr(r))[:200]}")
d = detail_of(H, c_recv_fixed).get_json().get("data") or {}
check("receivable_fixed label", d.get("pricing_label") == "收款", str(d.get("pricing_label")))
check("receivable_fixed ignores fee rows", (d.get("fee_items") or []) == [], str(d.get("fee_items")))

r = create_contract(H, "收款按量合同", "receivable_unit", "", fee_items=FEE)
c_recv_unit = (jr(r).get("data") or {}).get("id")
check("receivable_unit creates", r.status_code in (200, 201) and bool(c_recv_unit),
      f"{r.status_code} {str(jr(r))[:200]}")
d = detail_of(H, c_recv_unit).get_json().get("data") or {}
check("receivable_unit label", d.get("pricing_label") == "收款按量", str(d.get("pricing_label")))
check("receivable_unit fee saved", len(d.get("fee_items") or []) == 1, str(d.get("fee_items")))
check("receivable_unit amount empty", d.get("contract", {}).get("amount") in (None, 0),
      str(d.get("contract", {}).get("amount")))

r = create_contract(H, "收款混合合同", "receivable_mixed", "12000", fee_items=FEE)
c_recv_mixed = (jr(r).get("data") or {}).get("id")
check("receivable_mixed creates", r.status_code in (200, 201) and bool(c_recv_mixed),
      f"{r.status_code} {str(jr(r))[:200]}")
d = detail_of(H, c_recv_mixed).get_json().get("data") or {}
check("receivable_mixed label", d.get("pricing_label") == "收款+收款按量",
      str(d.get("pricing_label")))
check("receivable_mixed amount kept", float(d.get("contract", {}).get("amount") or 0) == 12000,
      str(d.get("contract", {}).get("amount")))

# 校验与付款类一致
bad = create_contract(H, "收款按量带金额", "receivable_unit", "100", fee_items=FEE)
check("receivable_unit rejects amount", bad.status_code == 422, f"{bad.status_code}")
bad = create_contract(H, "收款按量缺明细", "receivable_unit", "", fee_items=[])
check("receivable_unit requires fees", bad.status_code == 422, f"{bad.status_code}")
bad = create_contract(H, "收款混合缺金额", "receivable_mixed", "", fee_items=FEE)
check("receivable_mixed requires amount", bad.status_code == 422, f"{bad.status_code}")
bad = create_contract(H, "收款混合缺明细", "receivable_mixed", "1000", fee_items=[])
check("receivable_mixed requires fees", bad.status_code == 422, f"{bad.status_code}")
bad = create_contract(H, "收款固定缺金额", "receivable_fixed", "", fee_items=[])
check("receivable_fixed requires amount", bad.status_code == 422, f"{bad.status_code}")

# 字典标签下发 + 筛选
meta = (jr(client.get("/api/meta/bootstrap", headers=H)).get("data") or {})
labels = {x["value"]: x["label"] for x in (meta.get("dicts", {}).get("pricing_type") or [])}
check("six pricing labels", labels == {
    "fixed_total": "付款", "unit_price": "付款按量", "mixed": "付款+付款按量",
    "receivable_fixed": "收款", "receivable_unit": "收款按量",
    "receivable_mixed": "收款+收款按量",
}, str(labels))

r = client.get("/api/contracts?pricing_type=receivable_fixed,receivable_unit&page_size=50", headers=H)
ids = {item["id"] for item in (jr(r).get("data") or {}).get("items", [])}
check("filter receivable modes", {c_recv_fixed, c_recv_unit} <= ids and c_recv_mixed not in ids,
      str(ids))
r = client.get("/api/contracts?pricing_type=payment&page_size=50", headers=H)
ids = {item["id"] for item in (jr(r).get("data") or {}).get("items", [])}
check("legacy payment token excludes receivable",
      c_recv_fixed not in ids and c_recv_unit not in ids and c_recv_mixed not in ids, str(ids))

# 工作台按计价分布统计（收款金额与付款金额分开可算）
dash = (jr(client.get("/api/dashboard/stats", headers=H)).get("data") or {})
by_pricing = {row["key"]: row for row in dash.get("by_pricing", [])}
check("dashboard by_pricing includes receivable_fixed",
      by_pricing.get("receivable_fixed", {}).get("label") == "收款"
      and float(by_pricing.get("receivable_fixed", {}).get("amount") or 0) >= 50000,
      str(by_pricing.get("receivable_fixed")))
check("dashboard receivable_unit amount 0",
      float(by_pricing.get("receivable_unit", {}).get("amount") or 0) == 0,
      str(by_pricing.get("receivable_unit")))

# =====================================================================
# 2. 合同管理人：部门授权 + 细粒度权限
# =====================================================================
print("\n[2] 合同管理人：部门授权与查看/修改/文件/删除权限")
D1 = new_dept("管理人测试部A", "M_D1")
D2 = new_dept("管理人测试部B", "M_D2")
check("manager test departments", bool(D1 and D2), f"{D1} {D2}")
u1_id, U1, r1 = new_user("mgr_u1", "管理人甲", "viewer", D1)
u2_id, U2, r2 = new_user("mgr_u2", "管理人乙", "viewer", D2)
check("manager test users", bool(u1_id and u2_id and U1 and U2),
      f"{r1.status_code} {r2.status_code}")

r = create_contract(H, "管理人权限测试合同", "fixed_total", "20000")
c_mgr = (jr(r).get("data") or {}).get("id")
check("manager test contract created", bool(c_mgr), f"{r.status_code} {str(jr(r))[:150]}")

# 未授权：不可查看
check("no grant cannot view", detail_of(U1, c_mgr).status_code == 403,
      str(detail_of(U1, c_mgr).status_code))

# 授权用户仅查看
r = client.post(f"/api/contracts/{c_mgr}/managers", headers=H, json={
    "username": "mgr_u1", "permissions": {"view": True, "edit": False, "files": False, "delete": False},
})
check("grant view-only user", r.status_code == 200, f"{r.status_code} {jr(r)}")
check("view-only can view", detail_of(U1, c_mgr).status_code == 200,
      str(detail_of(U1, c_mgr).status_code))
d = detail_of(U1, c_mgr).get_json().get("data") or {}
check("view-only permissions flags",
      d.get("permissions", {}).get("can_edit") is False
      and d.get("permissions", {}).get("can_write_files") is False
      and d.get("permissions", {}).get("can_delete") is False,
      str(d.get("permissions")))
lst = client.get("/api/contracts?page_size=100", headers=U1).get_json().get("data") or {}
check("view-only sees contract in list", c_mgr in {i["id"] for i in lst.get("items", [])},
      str(len(lst.get("items", []))))

edit_payload = {
    **BASE, "title": "管理人甲改标题", "pricing_type": "fixed_total", "amount": "20000",
}
check("view-only cannot edit", client.put(f"/api/contracts/{c_mgr}", headers=U1, json=edit_payload).status_code == 403,
      str(client.put(f"/api/contracts/{c_mgr}", headers=U1, json=edit_payload).status_code))
upload = client.post(
    f"/api/contracts/{c_mgr}/files", headers=U1,
    data={"file_category": "attachment", "file": (io.BytesIO(PDF), "a.pdf")},
    content_type="multipart/form-data",
)
check("view-only cannot upload file", upload.status_code == 403, str(upload.status_code))
check("view-only cannot delete", client.delete(f"/api/contracts/{c_mgr}", headers=U1, json={}).status_code == 403,
      str(client.delete(f"/api/contracts/{c_mgr}", headers=U1, json={}).status_code))

# 重复授权
r = client.post(f"/api/contracts/{c_mgr}/managers", headers=H, json={"username": "mgr_u1"})
check("duplicate user grant conflicts", r.status_code == 409, str(r.status_code))
# 空权限拒绝
r = client.post(f"/api/contracts/{c_mgr}/managers", headers=H, json={
    "username": "mgr_u2",
    "permissions": {"view": False, "edit": False, "files": False, "delete": False},
})
check("all-false permissions rejected", r.status_code == 422, str(r.status_code))

# 更新权限：修改 + 文件
row = next((m for m in d.get("managers", []) if m.get("username") == "mgr_u1"), None)
check("manager row returned with id/flags", bool(row and row.get("id")),
      str(d.get("managers")))
r = client.put(f"/api/contracts/{c_mgr}/managers/{row['id']}", headers=H, json={
    "permissions": {"view": True, "edit": True, "files": True, "delete": False},
})
check("update manager flags", r.status_code == 200, f"{r.status_code} {jr(r)}")
r = client.put(f"/api/contracts/{c_mgr}", headers=U1, json=edit_payload)
check("edit grant allows edit", r.status_code == 200, f"{r.status_code} {str(jr(r))[:200]}")
upload = client.post(
    f"/api/contracts/{c_mgr}/files", headers=U1,
    data={"file_category": "attachment", "file": (io.BytesIO(PDF), "a.pdf")},
    content_type="multipart/form-data",
)
check("files grant allows upload", upload.status_code == 200, f"{upload.status_code} {str(jr(upload))[:150]}")
check("edit+files grant still cannot delete", client.delete(f"/api/contracts/{c_mgr}", headers=U1, json={}).status_code == 403,
      "delete should still be denied")

# 授予删除权限，删除成功
r = client.put(f"/api/contracts/{c_mgr}/managers/{row['id']}", headers=H, json={
    "permissions": {"view": True, "edit": True, "files": True, "delete": True},
})
check("grant delete flag", r.status_code == 200, f"{r.status_code} {jr(r)}")
d = detail_of(U1, c_mgr).get_json().get("data") or {}
check("detail shows can_delete for grant", d.get("permissions", {}).get("can_delete") is True,
      str(d.get("permissions")))
r = client.delete(f"/api/contracts/{c_mgr}", headers=U1, json={"reason": "管理人删除"})
check("delete grant allows delete", r.status_code == 200, f"{r.status_code} {str(jr(r))[:150]}")
check("deleted contract hidden", detail_of(U1, c_mgr).status_code in (403, 404),
      str(detail_of(U1, c_mgr).status_code))

# 部门授权：D1 全体成员可查看，D2 成员不可看
r = create_contract(H, "部门授权测试合同", "fixed_total", "8000")
c_dept = (jr(r).get("data") or {}).get("id")
r = client.post(f"/api/contracts/{c_dept}/managers", headers=H, json={
    "department_id": D1, "permissions": {"view": True},
})
check("grant department manager", r.status_code == 200, f"{r.status_code} {jr(r)}")
check("department member can view", detail_of(U1, c_dept).status_code == 200,
      str(detail_of(U1, c_dept).status_code))
check("other department member cannot view", detail_of(U2, c_dept).status_code == 403,
      str(detail_of(U2, c_dept).status_code))
lst = client.get("/api/contracts?page_size=100", headers=U1).get_json().get("data") or {}
check("department manager contract in member list",
      c_dept in {i["id"] for i in lst.get("items", [])}, str(len(lst.get("items", []))))
r = client.post(f"/api/contracts/{c_dept}/managers", headers=H, json={
    "department_id": D1, "permissions": {"view": True},
})
check("duplicate department grant conflicts", r.status_code == 409, str(r.status_code))
r = client.post(f"/api/contracts/{c_dept}/managers", headers=H, json={
    "department_id": 999999, "permissions": {"view": True},
})
check("missing department rejected", r.status_code == 404, str(r.status_code))
d = detail_of(H, c_dept).get_json().get("data") or {}
dept_row = next((m for m in d.get("managers", []) if m.get("department_id") == D1), None)
check("department row in detail", bool(dept_row and dept_row.get("department_name")),
      str(d.get("managers")))
check("departments list in detail",
      any(x.get("id") == D1 for x in d.get("departments", [])), str(d.get("departments")))
# 行级删除部门授权
r = client.delete(f"/api/contracts/{c_dept}/managers/row/{dept_row['id']}", headers=H)
check("delete department manager row", r.status_code == 200, f"{r.status_code} {jr(r)}")
check("department member loses access after removal", detail_of(U1, c_dept).status_code == 403,
      str(detail_of(U1, c_dept).status_code))
# 旧版按 user_id 移除兼容
client.post(f"/api/contracts/{c_dept}/managers", headers=H, json={"username": "mgr_u2"})
r = client.delete(f"/api/contracts/{c_dept}/managers/{u2_id}", headers=H)
check("legacy user-id manager removal works", r.status_code == 200, f"{r.status_code} {jr(r)}")

# =====================================================================
# 3. 台账多选批量操作
# =====================================================================
print("\n[3] 合同台账批量操作")
r = client.post("/api/groups", headers=H, json={"name": "批量分组测试"})
check("bulk test group created", r.status_code in (200, 201), f"{r.status_code} {jr(r)}")
for tag in ("批量标签A", "批量标签B"):
    r = client.post("/api/tags", headers=H, json={"name": tag, "group_name": ""})
    check(f"bulk test tag {tag} created", r.status_code in (200, 201), f"{r.status_code} {jr(r)}")

ids_bulk = []
for title in ("批量合同一", "批量合同二", "批量合同三", "批量合同四"):
    r = create_contract(H, title, "fixed_total", "3000")
    ids_bulk.append((jr(r).get("data") or {}).get("id"))
check("bulk test contracts created", all(ids_bulk), str(ids_bulk))
b1, b2, b3, b4 = ids_bulk

# 批量设置分组
r = client.post("/api/contracts/bulk", headers=H, json={
    "action": "set_group", "ids": [b1, b2], "group_name": "批量分组测试",
})
d = jr(r).get("data") or {}
check("bulk set_group succeeds", r.status_code == 200 and d.get("succeeded") == 2,
      f"{r.status_code} {jr(r)}")
r = client.get("/api/contracts?group_name=批量分组测试&page_size=50", headers=H)
listed = {i["id"] for i in (jr(r).get("data") or {}).get("items", [])}
check("bulk group applied in list", listed == {b1, b2}, str(listed))

# 批量添加 / 移除标签
r = client.post("/api/contracts/bulk", headers=H, json={
    "action": "add_tags", "ids": [b1, b2], "tags": ["批量标签A", "批量标签B"],
})
check("bulk add_tags succeeds", r.status_code == 200 and (jr(r).get("data") or {}).get("succeeded") == 2,
      f"{r.status_code} {jr(r)}")
d1 = detail_of(H, b1).get_json().get("data") or {}
d2 = detail_of(H, b2).get_json().get("data") or {}
check("bulk tags added", set(d1.get("tags") or []) == {"批量标签A", "批量标签B"}
      and set(d2.get("tags") or []) == {"批量标签A", "批量标签B"},
      f"{d1.get('tags')} {d2.get('tags')}")
r = client.post("/api/contracts/bulk", headers=H, json={
    "action": "add_tags", "ids": [b1], "tags": ["批量标签A"],
})
check("bulk add existing tag idempotent", r.status_code == 200
      and set((detail_of(H, b1).get_json().get("data") or {}).get("tags") or []) == {"批量标签A", "批量标签B"},
      str(jr(r)))
r = client.post("/api/contracts/bulk", headers=H, json={
    "action": "remove_tags", "ids": [b1, b2], "tags": ["批量标签A"],
})
check("bulk remove_tags succeeds", r.status_code == 200 and (jr(r).get("data") or {}).get("succeeded") == 2,
      f"{r.status_code} {jr(r)}")
check("bulk tag removed",
      (detail_of(H, b1).get_json().get("data") or {}).get("tags") == ["批量标签B"],
      str((detail_of(H, b1).get_json().get("data") or {}).get("tags")))

# 非法参数
check("bulk rejects empty ids",
      client.post("/api/contracts/bulk", headers=H, json={"action": "archive", "ids": []}).status_code == 422,
      "empty ids")
check("bulk rejects unknown action",
      client.post("/api/contracts/bulk", headers=H, json={"action": "explode", "ids": [b1]}).status_code == 422,
      "unknown action")
check("bulk rejects invalid group",
      client.post("/api/contracts/bulk", headers=H, json={
          "action": "set_group", "ids": [b1], "group_name": "不存在的分组",
      }).status_code == 422, "invalid group")
check("bulk rejects unknown tag",
      client.post("/api/contracts/bulk", headers=H, json={
          "action": "add_tags", "ids": [b1], "tags": ["不存在的标签"],
      }).status_code == 422, "invalid tag")

# 批量归档：一份已签署、一份草稿 → 部分成功
with app.app_context():
    db = get_db()
    db.execute("UPDATE contract SET status = 'signed', signed_date = '2026-02-01' WHERE id = ?", (b1,))
    db.commit()
r = client.post("/api/contracts/bulk", headers=H, json={"action": "archive", "ids": [b1, b2]})
d = jr(r).get("data") or {}
check("bulk archive partial success",
      r.status_code == 200 and d.get("succeeded") == 1 and len(d.get("failed") or []) == 1,
      f"{r.status_code} {jr(r)}")
check("bulk archive applied", (detail_of(H, b1).get_json().get("data") or {}).get("contract", {}).get("status") == "archived",
      "b1 archived")
check("bulk archive skipped draft", (detail_of(H, b2).get_json().get("data") or {}).get("contract", {}).get("status") == "draft",
      "b2 still draft")
check("bulk archive failed item reported",
      (d.get("failed") or [{}])[0].get("id") == b2
      and "已签署" in ((d.get("failed") or [{}])[0].get("message") or ""),
      str(d.get("failed")))

# 无 contract_archive 权限（viewer）批量归档直接 403
r = client.post("/api/contracts/bulk", headers=U1, json={"action": "archive", "ids": [b2]})
check("bulk archive needs permission key", r.status_code == 403, str(r.status_code))

# 批量删除（管理员）与已删除行不可见
r = client.post("/api/contracts/bulk", headers=H, json={
    "action": "delete", "ids": [b3, b4], "reason": "批量清理",
})
d = jr(r).get("data") or {}
check("bulk delete succeeds", r.status_code == 200 and d.get("succeeded") == 2,
      f"{r.status_code} {jr(r)}")
check("bulk deleted hidden", detail_of(H, b3).status_code == 404 and detail_of(H, b4).status_code == 404,
      f"{detail_of(H, b3).status_code} {detail_of(H, b4).status_code}")
r = client.post("/api/contracts/bulk", headers=H, json={"action": "delete", "ids": [b1]})
check("bulk delete archived allowed for admin", r.status_code == 200
      and (jr(r).get("data") or {}).get("succeeded") == 1, f"{r.status_code} {jr(r)}")

# 无权限用户批量修改 → 逐条失败
r = create_contract(H, "无权批量修改合同", "fixed_total", "1000")
c_deny = (jr(r).get("data") or {}).get("id")
r = client.post("/api/contracts/bulk", headers=U1, json={
    "action": "set_group", "ids": [c_deny], "group_name": "",
})
d = jr(r).get("data") or {}
check("bulk edit denied reports failure",
      r.status_code == 200 and d.get("succeeded") == 0 and len(d.get("failed") or []) == 1,
      f"{r.status_code} {jr(r)}")

# 管理人删除授权可用于批量删除
r = client.post(f"/api/contracts/{c_deny}/managers", headers=H, json={
    "username": "mgr_u1",
    "permissions": {"view": True, "edit": False, "files": False, "delete": True},
})
check("grant delete manager for bulk", r.status_code == 200, f"{r.status_code} {jr(r)}")
r = client.post("/api/contracts/bulk", headers=U1, json={
    "action": "delete", "ids": [c_deny], "reason": "管理人批量删除",
})
check("manager delete grant works in bulk", r.status_code == 200
      and (jr(r).get("data") or {}).get("succeeded") == 1, f"{r.status_code} {jr(r)}")

# 导出所选：只导出勾选的合同
r = create_contract(H, "导出合同甲", "fixed_total", "1111")
e1 = (jr(r).get("data") or {}).get("id")
r = create_contract(H, "导出合同乙", "fixed_total", "2222")
e2 = (jr(r).get("data") or {}).get("id")
r = create_contract(H, "导出合同丙", "fixed_total", "3333")
e3 = (jr(r).get("data") or {}).get("id")
resp = client.get(f"/api/contracts/export?ids={e1},{e2}", headers=H)
check("export selected returns xlsx", resp.status_code == 200
      and "spreadsheetml" in (resp.headers.get("Content-Type") or ""), str(resp.status_code))
if resp.status_code == 200:
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(resp.data))
    ws = wb.active
    titles = [row[1] for row in ws.iter_rows(min_row=2, values_only=True)]
    check("export selected only chosen contracts",
          set(titles) == {"导出合同甲", "导出合同乙"}, str(titles))
check("export rejects bad ids",
      client.get("/api/contracts/export?ids=abc", headers=H).status_code == 422,
      str(client.get("/api/contracts/export?ids=abc", headers=H).status_code))

print("\n" + "=" * 72)
print(f"RESULT: {len(PASS)} passed, {len(FAIL)} failed")
if FAIL:
    for name, detail in FAIL:
        print(f"  FAILED: {name} :: {detail}")
    sys.exit(1)
