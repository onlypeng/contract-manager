"""E2E: permission architecture (route coverage, rule validation, unified decisions).

Covers stage 1 + 2 of the permission-system refactor:
- every /api route explicitly declares a permission decorator or a public /
  login-only / ticket marker (audited from Flask's route table);
- unknown permission keys in department / position / user rules are rejected
  with 422 instead of being silently dropped;
- meta/bootstrap permissions payload is generated from the catalog and ships
  the resolved data scope summary;
- a personal `!data_scope_all` rule can take cross-department visibility back
  from the legal role (no more hardcoded role bypass);
- contract managers cannot re-grant manager rights to others;
- detail capability flags match the backend (manager file/edit grants);
- data scope matches contracts by department_id first and department name as a
  legacy fallback;
- legacy unregistered Jinja blueprints are gone.

Run:  python tests/e2e/test_e2e_permission_architecture.py
"""
import io
import json
import os
import tempfile

TMP = tempfile.mkdtemp(prefix="cm-e2e-perm-arch-")
os.environ["DATABASE_PATH"] = os.path.join(TMP, "test.db")
os.environ["UPLOAD_FOLDER"] = os.path.join(TMP, "uploads")
os.environ["SCHEDULER_ENABLED"] = "0"
os.environ["SEED_AUTO"] = "1"
os.environ["ADMIN_PASSWORD"] = "Admin@123"

import sys  # noqa: E402
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))  # noqa: E402

from app import create_app  # noqa: E402
from app.permission_catalog import (  # noqa: E402
    CAN_PERMISSION_FIELDS, MENU_PERMISSION_FIELDS, PERMISSIONS,
)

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
    return {"Authorization": "Bearer " + jr(r)["data"]["token"]}


H = login("admin", "Admin@123")

# =====================================================================
# 1. Route coverage audit (every API route declares its access policy)
# =====================================================================
print("\n[1] 路由访问策略全覆盖")
PUBLIC_OK = {"/api/auth/login", "/api/meta/version"}
LOGIN_OK = {
    "/api/auth/me", "/api/auth/change-password", "/api/auth/preview-ticket",
    "/api/auth/logout", "/api/meta/bootstrap", "/api/settings/company",
    "/api/templates/pdf-engine",
}
unknown_access = []
unexpected_public = []
unexpected_login = []
bad_keys = []
counts = {}
for rule in app.url_map.iter_rules():
    if not rule.rule.startswith("/api/") or not rule.endpoint.startswith("api."):
        continue
    view = app.view_functions[rule.endpoint]
    access = getattr(view, "_api_access", None)
    counts[access] = counts.get(access, 0) + 1
    if access not in ("perm", "login", "ticket", "public", "role"):
        unknown_access.append((rule.rule, access))
    if access == "public" and rule.rule not in PUBLIC_OK:
        unexpected_public.append(rule.rule)
    if access == "login" and rule.rule not in LOGIN_OK:
        unexpected_login.append(rule.rule)
    for key in getattr(view, "_api_permission_keys", ()):
        if key not in PERMISSIONS:
            bad_keys.append(key)

check("every API route has explicit access marker", not unknown_access,
      str(unknown_access[:5]))
check("public routes limited to login/version", not unexpected_public,
      str(unexpected_public))
check("login-only routes limited to session/profile whitelist",
      not unexpected_login, str(unexpected_login))
check("all declared permission keys exist in catalog", not bad_keys,
      str(bad_keys[:5]))
check("route counts include permission/ticket/login/public",
      counts.get("perm", 0) > 100 and counts.get("ticket", 0) >= 3
      and counts.get("public", 0) == 2, str(counts))

# Legacy unregistered blueprint modules must no longer expose routes.
import app.contracts as legacy_contracts  # noqa: E402
import app.files as legacy_files  # noqa: E402
import app.templates as legacy_templates  # noqa: E402
import app.departments as legacy_departments  # noqa: E402
import app.groups as legacy_groups  # noqa: E402
import app.flows as legacy_flows  # noqa: E402
import app.dictionaries as legacy_dictionaries  # noqa: E402
import app.approvals as legacy_approvals  # noqa: E402
import app.admin as legacy_admin  # noqa: E402

legacy_bps = [
    legacy_contracts, legacy_files, legacy_templates, legacy_departments,
    legacy_groups, legacy_flows, legacy_dictionaries, legacy_approvals,
    legacy_admin,
]
check("legacy Jinja blueprints removed",
      all(not hasattr(mod, name) for mod, name in (
          (legacy_contracts, "contracts_bp"),
          (legacy_files, "files_bp"),
          (legacy_templates, "templates_bp"),
          (legacy_departments, "departments_bp"),
          (legacy_groups, "groups_bp"),
          (legacy_flows, "flows_bp"),
          (legacy_dictionaries, "dictionaries_bp"),
          (legacy_approvals, "approvals_bp"),
          (legacy_admin, "admin_bp"),
      )))


# =====================================================================
# 2. Unknown permission keys are rejected with 422
# =====================================================================
print("\n[2] 未知权限标识校验（422）")
r = client.post("/api/positions", headers=H, json={
    "name": "未知键岗位", "code": "BAD_KEY_POS", "permissions": ["no_such_key"],
})
check("position unknown key rejected 422", r.status_code == 422,
      f"{r.status_code} {jr(r)}")
r = client.post("/api/departments", headers=H, json={
    "name": "未知键部门", "code": "BAD_KEY_DEPT", "is_active": True,
    "permissions": ["!no_such_key"],
})
check("department unknown key rejected 422", r.status_code == 422,
      f"{r.status_code} {jr(r)}")
r = client.post("/api/admin/users", headers=H, json={
    "username": "badkey_user", "display_name": "坏权限键", "password": "Pass@123",
    "role": "viewer", "permissions": ["bogus_permission"], "gender": "",
    "email": "",
})
check("user unknown key rejected 422", r.status_code == 422,
      f"{r.status_code} {jr(r)}")
r = client.post("/api/admin/permissions/preview", headers=H, json={
    "role": "viewer", "permissions": ["bogus_permission"],
})
check("permission preview unknown key rejected 422", r.status_code == 422,
      f"{r.status_code} {jr(r)}")
r = client.post("/api/positions", headers=H, json={
    "name": "合法键岗位", "code": "GOOD_KEY_POS",
    "permissions": ["menu_contracts", "!contract_create"],
})
check("valid rule keys still accepted", r.status_code == 200,
      f"{r.status_code} {jr(r)}")

# =====================================================================
# 3. Bootstrap permissions payload is catalog-driven and exposes data_scope
# =====================================================================
print("\n[3] bootstrap 权限载荷（字典驱动 + 数据范围摘要）")
boot = data(client.get("/api/meta/bootstrap", headers=H))
perms = boot.get("permissions") or {}
keys = set(perms.get("keys") or [])
check("payload carries resolved data scope",
      perms.get("data_scope") == "all"
      and perms.get("data_scope_label") == "全部部门合同",
      str({k: perms.get(k) for k in ("data_scope", "data_scope_label")}))
check("menu aliases generated for every menu field",
      len(perms.get("menus") or {}) == len(MENU_PERMISSION_FIELDS)
      and all(isinstance(v, bool) for v in (perms.get("menus") or {}).values()),
      str(len(perms.get("menus") or {})))
for field, key in CAN_PERMISSION_FIELDS:
    if perms.get(field) != (key in keys):
        check("can alias mirrors catalog key", False, f"{field} vs {key}")
        break
else:
    check("every can_* alias mirrors its catalog key", True)
check("keys list matches catalog membership",
      all(key in PERMISSIONS for key in keys) and len(keys) == len(PERMISSIONS),
      str(len(keys)))

# =====================================================================
# 4. Legal role personal deny of data_scope_all takes cross-dept view back
# =====================================================================
print("\n[4] 去除 legal 角色硬编码：个人 !data_scope_all 可收回全量可见")


def new_dept(name, code):
    r = client.post("/api/departments", headers=H, json={
        "name": name, "code": code, "is_active": True, "permissions": [],
    })
    return data(r).get("id")


def new_user(username, display, role, dept_id, permissions=None):
    r = client.post("/api/admin/users", headers=H, json={
        "username": username, "display_name": display, "password": "Pass@123",
        "role": role, "department_id": dept_id,
        "permissions": permissions or [], "gender": "", "email": "",
    })
    return r


def user_id(username):
    rows = (data(client.get("/api/admin/users", headers=H)) or {}).get("items") or []
    row = next((u for u in rows if u["username"] == username), None)
    return row["id"] if row else None


def create_contract(token, title, dept):
    r = client.post("/api/contracts", headers=token, json={
        "title": title, "contract_type": "服务协议",
        "counterparty": "权限架构测试公司", "currency": "CNY",
        "pricing_type": "fixed_total", "amount": "1000", "fee_items": [],
        "start_date": "2026-01-01", "signed_date": "2026-01-02",
        "end_date": "2026-12-31", "department": dept,
    })
    return data(r).get("id")


def list_ids(token):
    r = client.get("/api/contracts?page_size=100", headers=token)
    return {i["id"] for i in (data(r) or {}).get("items", [])}


D_LEGAL = new_dept("架构权限法律部", "ARCH_LEGAL")
D_OTHER = new_dept("架构权限业务部", "ARCH_BIZ")
D_OWN = new_dept("架构权限本部", "ARCH_OWN")
r = new_user("arch_legal", "法务用户", "legal", D_LEGAL)
check("legal user created", r.status_code == 200, f"{r.status_code} {jr(r)}")
LEGAL_ID = user_id("arch_legal")
U_LEGAL = login("arch_legal")
c_other = create_contract(H, "业务部合同", "架构权限业务部")
check("contract created in other department", bool(c_other), str(c_other))
check("legal sees all departments by default",
      c_other in list_ids(U_LEGAL)
      and client.get(f"/api/contracts/{c_other}", headers=U_LEGAL).status_code == 200,
      str(list_ids(U_LEGAL)))
r = client.put(f"/api/admin/users/{LEGAL_ID}", headers=H, json={
    "display_name": "法务用户", "role": "legal", "department_id": D_LEGAL,
    "position_id": None, "permissions": ["!data_scope_all"],
    "gender": "", "email": "",
})
check("admin sets personal deny data_scope_all", r.status_code == 200,
      f"{r.status_code} {jr(r)}")
U_LEGAL = login("arch_legal")
boot_legal = data(client.get("/api/meta/bootstrap", headers=U_LEGAL))
legal_perms = boot_legal.get("permissions") or {}
check("legal data_scope becomes self after personal deny",
      legal_perms.get("data_scope") == "self", str(legal_perms.get("data_scope")))
check("legal no longer sees other department contracts",
      c_other not in list_ids(U_LEGAL)
      and client.get(f"/api/contracts/{c_other}", headers=U_LEGAL).status_code == 403,
      str(list_ids(U_LEGAL)))

# =====================================================================
# 5. Data scope matches department_id first, legacy name as fallback
# =====================================================================
print("\n[5] 数据范围按 department_id 优先 + 名称回退")
r = new_user("arch_viewer", "本部只读", "viewer", D_OWN)
check("viewer created", r.status_code == 200, f"{r.status_code} {jr(r)}")
U_VIEW = login("arch_viewer")
c_own = create_contract(H, "本部合同（有部门ID）", "架构权限本部")
with app.app_context():
    from app.db import get_db
    db = get_db()
    db.execute(
        "UPDATE contract SET department_id = NULL WHERE id = ?", (c_own,)
    )
    db.commit()
check("department name fallback keeps legacy contract visible",
      c_own in list_ids(U_VIEW)
      and client.get(f"/api/contracts/{c_own}", headers=U_VIEW).status_code == 200,
      str(list_ids(U_VIEW)))
with app.app_context():
    from app.db import get_db
    db = get_db()
    db.execute(
        "UPDATE contract SET department_id = (SELECT id FROM department WHERE name = ?) "
        "WHERE id = ?", ("架构权限业务部", c_own),
    )
    db.commit()
check("department_id takes precedence over stale department name",
      c_own not in list_ids(U_VIEW)
      and client.get(f"/api/contracts/{c_own}", headers=U_VIEW).status_code == 403,
      str(list_ids(U_VIEW)))

# =====================================================================
# 6. Contract managers cannot re-grant manager rights
# =====================================================================
print("\n[6] 禁止管理人转授权，详情能力与后端一致")
r = new_user("arch_owner", "合同发起人", "business", D_OWN)
r2 = new_user("arch_mgr", "合同管理人", "viewer", D_OWN)
r3 = new_user("arch_mgr2", "待授权人", "viewer", D_OWN)
check("owner/manager users created",
      all(x.status_code == 200 for x in (r, r2, r3)),
      f"{r.status_code} {r2.status_code} {r3.status_code}")
U_OWNER = login("arch_owner")
U_MGR = login("arch_mgr")
c_mgr = create_contract(U_OWNER, "管理人权限合同", "架构权限本部")
check("owner creates contract", bool(c_mgr), str(c_mgr))
r = client.post(f"/api/contracts/{c_mgr}/managers", headers=U_OWNER, json={
    "username": "arch_mgr",
    "permissions": {"view": True, "edit": True, "files": True, "delete": False},
})
check("owner grants manager edit/files", r.status_code == 200,
      f"{r.status_code} {jr(r)}")
d_mgr = data(client.get(f"/api/contracts/{c_mgr}", headers=U_MGR))
mgr_perms = d_mgr.get("permissions") or {}
check("manager detail flags: edit/files true, grant/delete false",
      mgr_perms.get("can_edit") is True
      and mgr_perms.get("can_write_files") is True
      and mgr_perms.get("can_grant") is False
      and mgr_perms.get("can_delete") is False,
      str(mgr_perms))
r = client.post(f"/api/contracts/{c_mgr}/managers", headers=U_MGR, json={
    "username": "arch_mgr2", "permissions": {"view": True},
})
check("manager with edit grant cannot add another manager 403",
      r.status_code == 403, f"{r.status_code} {jr(r)}")
row = next((m for m in d_mgr.get("managers", []) if m.get("username") == "arch_mgr"), None)
r = client.put(f"/api/contracts/{c_mgr}/managers/{row['id']}", headers=U_MGR,
               json={"permissions": {"view": True, "delete": True}})
check("manager cannot escalate own grant via update 403",
      r.status_code == 403, f"{r.status_code} {jr(r)}")
r = client.delete(f"/api/contracts/{c_mgr}/managers/{row['id']}", headers=U_MGR)
check("manager cannot remove manager 403", r.status_code == 403, str(r.status_code))
# Backend upload must work with manager files grant (no global key) and detail
# flag matches; viewer role has no contract_manage_files by default.
upload = client.post(
    f"/api/contracts/{c_mgr}/files", headers=U_MGR,
    data={"file_category": "attachment", "file": (io.BytesIO(b"%PDF-1.4\n%%EOF\n"), "a.pdf")},
    content_type="multipart/form-data",
)
check("manager files grant can upload and detail flag matches",
      upload.status_code == 200, f"{upload.status_code} {jr(upload)}")
r = client.delete(f"/api/contracts/{c_mgr}", headers=U_MGR, json={"reason": "try"})
check("manager without delete grant cannot delete 403", r.status_code == 403,
      str(r.status_code))

print("\n" + "=" * 72)
print(f"RESULT: {len(PASS)} passed, {len(FAIL)} failed")
if FAIL:
    for name, detail in FAIL:
        print(f"  FAILED: {name} :: {detail}")
    sys.exit(1)
