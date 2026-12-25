"""E2E: single authority for contract-local capabilities and grantable ceiling.

``actor_flag_ceiling`` (used by access options and ACL writes) must always equal
``contract_manager_flags`` (used by detail APIs and write endpoints) for the
same actor and contract.
"""
import json
import os
import tempfile

TMP = tempfile.mkdtemp(prefix="cm-e2e-ceiling-")
os.environ["DATABASE_PATH"] = os.path.join(TMP, "test.db")
os.environ["UPLOAD_FOLDER"] = os.path.join(TMP, "uploads")
os.environ["SCHEDULER_ENABLED"] = "0"
os.environ["SEED_AUTO"] = "1"
os.environ["ADMIN_PASSWORD"] = "Admin@123"

import sys  # noqa: E402
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))  # noqa: E402

from app import create_app  # noqa: E402
from app.access_scopes import actor_flag_ceiling  # noqa: E402
from app.db import get_db  # noqa: E402
from app.permissions import contract_capability_ceiling, contract_manager_flags  # noqa: E402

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


H_ADMIN = login("admin", "Admin@123")
check("admin login", H_ADMIN is not None)


def new_role(code, keys):
    r = client.post("/api/admin/roles", headers=H_ADMIN, json={
        "role": code, "name": f"角色 {code}", "permissions": list(keys),
    })
    check(f"create role {code}", r.status_code in (200, 201), str(jr(r))[:200])


def new_user(username, role, data_scope="all", dept_id=None):
    payload = {
        "username": username, "display_name": username, "password": "Pass@123",
        "roles": [role], "data_scope": data_scope, "department_id": dept_id,
        "position_id": None, "gender": "", "email": "",
    }
    r = client.post("/api/admin/users", headers=H_ADMIN, json=payload)
    check(f"create user {username}", r.status_code in (200, 201), str(jr(r))[:200])
    rows = data(client.get("/api/admin/users", headers=H_ADMIN)).get("items") or []
    row = next((u for u in rows if u["username"] == username), None)
    return (row["id"] if row else None), login(username)


def create_contract(title, scopes=None, token=None):
    payload = {
        "title": title, "contract_type": "服务协议",
        "counterparty": "能力上限测试公司", "currency": "CNY",
        "pricing_type": "fixed_total", "amount": "1000", "fee_items": [],
        "start_date": "2026-01-01", "signed_date": "2026-01-02",
        "end_date": "2026-12-31", "access_scopes": scopes if scopes is not None else [],
    }
    r = client.post("/api/contracts", headers=token or H_ADMIN, json=payload)
    check(f"create contract {title}", r.status_code in (200, 201), str(jr(r))[:200])
    return data(r).get("id")


def ceiling_from_api(token, cid):
    r = client.get(f"/api/contracts/access-options?contract_id={cid}", headers=token)
    return (r.status_code, (data(r).get("flag_ceiling") or {}))


def perms_from_api(token, cid):
    r = client.get(f"/api/contracts/{cid}", headers=token)
    return (r.status_code, (data(r).get("permissions") or {}))


def all_true(flags):
    return all(flags.get(k) for k in ("view", "edit", "files", "delete"))


def as_ceiling(flags):
    return {
        "view": bool(flags["view"]), "edit": bool(flags["edit"]),
        "files": bool(flags["files"]), "delete": bool(flags["delete"]),
    }


def flags_tuple(view=1, edit=0, files=0, delete=0):
    return {"view": view, "edit": edit, "files": files, "delete": delete}


def user_scope_item(uid, **flags):
    return {
        "subject_type": "user", "user_id": uid,
        "view": flags.get("view", 1), "edit": flags.get("edit", 0),
        "files": flags.get("files", 0), "delete": flags.get("delete", 0),
    }


print("\n[A] Role-level ceiling and diagnostics")
new_role("overseer", ["contract:read", "contract:manage_all", "contract:grant"])
new_role("overseer_del", ["contract:read", "contract:manage_all",
                          "contract:grant", "contract:delete"])
new_role("editor_only", ["contract:read", "contract:update",
                         "contract_file:manage", "contract:delete"])

UID_OVERSEER, H_OVERSEER = new_user("overseer_u", "overseer")
UID_OVERSEER_DEL, H_OVERSEER_DEL = new_user("overseer_del_u", "overseer_del")
UID_EDITOR, H_EDITOR = new_user("editor_u", "editor_only")

with app.app_context():
    db = get_db()
    admin_row = db.execute("SELECT * FROM user WHERE username = 'admin'").fetchone()
    overseer_row = db.execute("SELECT * FROM user WHERE id = ?", (UID_OVERSEER,)).fetchone()
    overseer_del_row = db.execute("SELECT * FROM user WHERE id = ?", (UID_OVERSEER_DEL,)).fetchone()
    editor_row = db.execute("SELECT * FROM user WHERE id = ?", (UID_EDITOR,)).fetchone()

    check("admin role-level ceiling is all four",
          all_true(contract_capability_ceiling(db, admin_row)))
    check("oversight role ceiling excludes delete",
          as_ceiling(contract_capability_ceiling(db, overseer_row))
          == {"view": True, "edit": True, "files": True, "delete": False})
    check("oversight+delete role ceiling includes delete",
          all_true(contract_capability_ceiling(db, overseer_del_row)))
    check("editor role ceiling matches role keys",
          as_ceiling(contract_capability_ceiling(db, editor_row))
          == {"view": True, "edit": True, "files": True, "delete": True})
    check("no-contract actor ceiling equals role-level ceiling",
          actor_flag_ceiling(db, overseer_row)
          == contract_capability_ceiling(db, overseer_row))

diag = data(client.get(f"/api/admin/users/{UID_OVERSEER}/permissions", headers=H_ADMIN))
check("diagnostics expose contract capability ceiling",
      diag.get("contract_capability_ceiling")
      == {"view": True, "edit": True, "files": True, "delete": False},
      str(diag.get("contract_capability_ceiling")))
check("diagnostics explain ceiling vs contract ACL",
      "ACL" in (diag.get("contract_capability_note") or ""))

print("\n[B] Owner / admin / oversight ceilings agree with local capabilities")
CID_OWNER = create_contract("负责人上限合同")
CID_OVERSEER_DEL = create_contract("跨经办人删除角色合同", scopes=[])
CID_EXPLICIT_DEL = create_contract("显式删除授权合同", scopes=[
    user_scope_item(UID_OVERSEER, delete=1),
])
CID_PLAIN = create_contract("普通跨经办人合同", scopes=[])

with app.app_context():
    db = get_db()
    admin_row = db.execute("SELECT * FROM user WHERE username = 'admin'").fetchone()
    overseer_row = db.execute("SELECT * FROM user WHERE id = ?", (UID_OVERSEER,)).fetchone()
    overseer_del_row = db.execute("SELECT * FROM user WHERE id = ?", (UID_OVERSEER_DEL,)).fetchone()
    editor_row = db.execute("SELECT * FROM user WHERE id = ?", (UID_EDITOR,)).fetchone()
    contracts = {
        cid: db.execute("SELECT * FROM contract WHERE id = ?", (cid,)).fetchone()
        for cid in (CID_OWNER, CID_OVERSEER_DEL, CID_EXPLICIT_DEL, CID_PLAIN)
    }

    for label, actor, cid in [
        ("admin on owner contract", admin_row, CID_OWNER),
        ("overseer without delete key on ACL-delete contract", overseer_row, CID_EXPLICIT_DEL),
        ("overseer without delete key on plain contract", overseer_row, CID_PLAIN),
        ("overseer with delete key", overseer_del_row, CID_OVERSEER_DEL),
        ("editor-only user", editor_row, CID_OWNER),
    ]:
        own = as_ceiling(contract_manager_flags(actor, contracts[cid], db))
        ceiling = actor_flag_ceiling(db, actor, contract=contracts[cid])
        check(f"ceiling == local capabilities: {label}", own == ceiling,
              f"own={own} ceiling={ceiling}")

    check("explicit delete ACL grants delete to oversight actor",
          contract_manager_flags(overseer_row, contracts[CID_EXPLICIT_DEL], db)["delete"])
    check("same oversight actor has no delete on plain contract",
          not contract_manager_flags(overseer_row, contracts[CID_PLAIN], db)["delete"])

print("\n[C] API ceilings match detail capabilities")
for label, token, cid, expected in [
    ("admin", H_ADMIN, CID_OWNER, {"view": True, "edit": True, "files": True, "delete": True}),
    ("oversight with explicit ACL delete", H_OVERSEER, CID_EXPLICIT_DEL,
     {"view": True, "edit": True, "files": True, "delete": True}),
    ("oversight on plain contract", H_OVERSEER, CID_PLAIN,
     {"view": True, "edit": True, "files": True, "delete": False}),
    ("oversight with delete key", H_OVERSEER_DEL, CID_OVERSEER_DEL,
     {"view": True, "edit": True, "files": True, "delete": True}),
]:
    code, ceil = ceiling_from_api(token, cid)
    pcode, perms = perms_from_api(token, cid)
    check(f"options 200: {label}", code == 200, str(ceil))
    check(f"detail 200: {label}", pcode == 200, str(perms))
    check(f"API ceiling matches expected: {label}", ceil == expected, str(ceil))
    check(f"API ceiling matches detail capabilities: {label}",
          perms.get("can_manage") == expected["view"]
          and perms.get("can_delete") == expected["delete"]
          and perms.get("can_write_files") == (
              expected["files"] and bool(perms.get("editable"))
          ),
          f"ceil={ceil} perms={perms}")

check("editor-only cannot open access-options",
      ceiling_from_api(H_EDITOR, CID_OWNER)[0] == 403)
_, editor_perms = perms_from_api(H_EDITOR, CID_OWNER)
check("editor-only cannot grant managers",
      not editor_perms.get("can_grant"))

print("\n[D] Grant writes obey the unified ceiling")
TARGET_UID, _ = new_user("grant_target", "viewer", data_scope="all")

# Oversight actor with explicit delete ACL can grant delete on that contract.
r = client.put(f"/api/contracts/{CID_EXPLICIT_DEL}/access-scopes",
               headers=H_OVERSEER,
               json={"access_scopes": [user_scope_item(TARGET_UID, delete=1)]})
check("ACL-delete oversight can grant delete on that contract",
      r.status_code == 200, str(jr(r))[:250])

# Same actor cannot grant delete on a contract without delete capability.
r = client.put(f"/api/contracts/{CID_PLAIN}/access-scopes",
               headers=H_OVERSEER,
               json={"access_scopes": [user_scope_item(TARGET_UID, delete=1)]})
check("oversight cannot grant delete beyond own capabilities",
      r.status_code == 422, str(jr(r))[:250])

# Valid scope on the plain contract still succeeds.
r = client.put(f"/api/contracts/{CID_PLAIN}/access-scopes",
               headers=H_OVERSEER,
               json={"access_scopes": [user_scope_item(TARGET_UID, edit=1, files=1)]})
check("oversight can grant own capabilities",
      r.status_code == 200, str(jr(r))[:250])

# Existing manager row update obeys the same ceiling.
with app.app_context():
    row = get_db().execute(
        "SELECT id FROM contract_manager WHERE contract_id = ? AND user_id = ?",
        (CID_PLAIN, TARGET_UID),
    ).fetchone()
    mid = row["id"] if row else None
check("manager row created", mid is not None)
r = client.put(f"/api/contracts/{CID_PLAIN}/managers/{mid}",
               headers=H_OVERSEER, json={"view": 1, "edit": 1, "files": 1, "delete": 1})
check("manager row update rejects over-ceiling delete",
      r.status_code == 422, str(jr(r))[:250])
r = client.put(f"/api/contracts/{CID_PLAIN}/managers/{mid}",
               headers=H_OVERSEER, json={"view": 1, "edit": 1, "files": 1, "delete": 0})
check("manager row update accepts within-ceiling flags",
      r.status_code == 200, str(jr(r))[:250])

print("\n[E] Create intent assumes owner capabilities")
new_role("creator_grant", ["contract:read", "contract:create", "contract:grant"])
UID_CREATOR, H_CREATOR = new_user("creator_u", "creator_grant")
create_resp = client.get("/api/contracts/access-options?intent=create", headers=H_CREATOR)
create_ceil = data(create_resp).get("flag_ceiling") or {}
check("create options 200", create_resp.status_code == 200, str(create_ceil))
check("create options grant owner ceiling", all_true(create_ceil), str(create_ceil))
CID_CREATED = create_contract("创建者即负责人合同", scopes=[
    user_scope_item(TARGET_UID, delete=1),
], token=H_CREATOR)
with app.app_context():
    db = get_db()
    created = db.execute("SELECT * FROM contract WHERE id = ?", (CID_CREATED,)).fetchone()
    owner_row = db.execute("SELECT * FROM user WHERE id = ?", (created["owner_id"],)).fetchone()
    check("created owner has all four local capabilities",
          all_true(as_ceiling(contract_manager_flags(owner_row, created, db))))
    check("created owner ceiling equals create options",
          actor_flag_ceiling(db, owner_row, contract=created) == create_ceil)
with app.app_context():
    rows = get_db().execute(
        "SELECT * FROM contract_manager WHERE contract_id = ? AND user_id = ?",
        (CID_CREATED, TARGET_UID),
    ).fetchall()
    check("create-time delete grant persisted in DB",
          bool(rows) and rows[0]["can_delete"] == 1)

print("\n[F] Soft-deleted contracts have no capabilities")
with app.app_context():
    db = get_db()
    db.execute("UPDATE contract SET deleted_at = '2026-12-25 00:00:00' WHERE id = ?",
               (CID_PLAIN,))
    db.commit()
    deleted = db.execute("SELECT * FROM contract WHERE id = ?", (CID_PLAIN,)).fetchone()
    check("deleted contract capabilities all false",
          not any(contract_manager_flags(overseer_del_row, deleted, db).values()))
    check("deleted contract ceiling all false",
          not any(actor_flag_ceiling(db, overseer_del_row, contract=deleted).values()))

print(f"\nRESULT: {len(PASS)} passed, {len(FAIL)} failed")
for name, detail in FAIL:
    print(f"  FAILED: {name} :: {detail}")
sys.exit(1 if FAIL else 0)
