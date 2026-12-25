"""E2E: contract lifecycle cleanup for approvals/notifications + notification permissions."""
import json
import os
import sys
import tempfile
from datetime import date, timedelta

TMP = tempfile.mkdtemp(prefix="cm-notif-")
os.environ["DATABASE_PATH"] = os.path.join(TMP, "test.db")
os.environ["UPLOAD_FOLDER"] = os.path.join(TMP, "uploads")
os.environ["SCHEDULER_ENABLED"] = "0"
os.environ["SEED_AUTO"] = "1"
os.environ["ADMIN_PASSWORD"] = "Admin@123"
os.environ["PDF_CONVERTER"] = "builtin"

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))  # noqa: E402

from app import create_app  # noqa: E402
from app.db import get_db  # noqa: E402
from app.permission_catalog import IMPLIES, PERMISSIONS  # noqa: E402
from app.roles import BUILTIN_ROLE_DEFAULTS  # noqa: E402
from app.utils import now_str  # noqa: E402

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
        return {}


def data(resp):
    return jr(resp).get("data") or {}


def login(username, password="Pass@123"):
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    token = data(r).get("token")
    return {"Authorization": "Bearer " + token} if token else None


H = login("admin", "Admin@123")
check("admin login", H is not None)


def new_user(username, roles):
    r = client.post("/api/admin/users", headers=H, json={
        "username": username, "display_name": username, "password": "Pass@123",
        "roles": roles, "gender": "", "email": "",
    })
    rows = data(client.get("/api/admin/users", headers=H)).get("items") or []
    row = next((item for item in rows if item["username"] == username), None)
    return (row["id"] if row else None), r


def make_contract(title):
    today = date.today()
    r = client.post("/api/contracts", headers=H, json={
        "title": title, "contract_type": "服务协议", "counterparty": "通知清理测试方",
        "amount": 1200, "currency": "CNY",
        "start_date": today.isoformat(),
        "end_date": (today + timedelta(days=30)).isoformat(),
    })
    return data(r).get("id"), r


def insert_notification(user_id, contract_id, notify_type="approval_completed"):
    with app.app_context():
        db = get_db()
        cur = db.execute(
            """INSERT INTO notification
                 (user_id, contract_id, instance_id, node_id, notify_type,
                  title, body, link, is_read, created_at)
               VALUES (?, ?, NULL, NULL, ?, ?, ?, ?, 0, ?)""",
            (user_id, contract_id, notify_type, f"测试通知 {user_id}", "正文",
             f"/contracts/{contract_id}", now_str()),
        )
        db.commit()
        return cur.lastrowid


def notification_ids(user_id=None):
    with app.app_context():
        db = get_db()
        if user_id is None:
            return [r["id"] for r in db.execute("SELECT id FROM notification").fetchall()]
        return [r["id"] for r in db.execute(
            "SELECT id FROM notification WHERE user_id = ?", (user_id,)
        ).fetchall()]


# ---- [A] Catalog & system_admin baseline ----------------------------------
print("\n[A] notification permission catalog")
check("notification:manage in catalog", "notification:manage" in PERMISSIONS)
check("notification:manage implies notification:read",
      "notification:read" in IMPLIES.get("notification:manage", ()))
check("logs:manage not in catalog (audit log stays append-only)",
      "logs:manage" not in PERMISSIONS)
check("system_admin default pack includes notification:manage",
      "notification:manage" in BUILTIN_ROLE_DEFAULTS["system_admin"])

uid_u1, r1 = new_user("notify_u1", ["business"])
uid_u2, r2 = new_user("notify_u2", ["business"])
uid_sa, rsa = new_user("notify_sa", ["system_admin"])
check("create test users", all([uid_u1, uid_u2, uid_sa]),
      str([jr(r1), jr(r2), jr(rsa)]))
HU1, HU2, HSA = login("notify_u1"), login("notify_u2"), login("notify_sa")
check("test users login", all([HU1, HU2, HSA]))
boot_sa = data(client.get("/api/meta/bootstrap", headers=HSA))
check("system_admin receives notification:manage",
      "notification:manage" in (boot_sa.get("permissions") or {}).get("keys", []),
      str((boot_sa.get("permissions") or {}).get("keys", [])))

# ---- [B] Approval-completed notice is purged with deleted contract ---------
print("\n[B] Delete contract purges approval_completed notifications")
cid_done, cr = make_contract("已审批后删除的合同")
check("create contract for completed approval", cid_done and cr.status_code == 200, jr(cr))
r = client.post(f"/api/contracts/{cid_done}/submit", headers=H, json={})
check("submit for approval", r.status_code == 200, jr(r))
for _ in range(10):
    det = data(client.get(f"/api/contracts/{cid_done}", headers=H))
    pending = [n for n in det.get("nodes", []) if n.get("result") == "pending"]
    if not pending:
        break
    node = min(pending, key=lambda n: n.get("node_order", 0))
    r = client.post(f"/api/approvals/{node['id']}/approve", headers=H,
                    json={"comment": "同意", "notify_user_ids": [1]})
    check(f"approve node {node['node_order']}", r.status_code == 200, jr(r))
det = data(client.get(f"/api/contracts/{cid_done}", headers=H))
with app.app_context():
    completed = [row["id"] for row in get_db().execute(
        "SELECT id FROM notification WHERE contract_id = ? AND notify_type = 'approval_completed'",
        (cid_done,),
    ).fetchall()]
check("approval_completed notification created", len(completed) >= 1, str(completed))

r = client.delete(f"/api/contracts/{cid_done}", headers=H, json={"reason": "审批后删除测试"})
check("delete approved contract", r.status_code == 200, jr(r))
notes = data(client.get("/api/notifications", headers=H)).get("items") or []
check("approval_completed notice gone from inbox",
      all(n.get("contract_id") != cid_done for n in notes), str(notes))


def sql_rows(sql, params=()):
    with app.app_context():
        return [dict(row) for row in get_db().execute(sql, params).fetchall()]


remaining = sql_rows("SELECT id FROM notification WHERE contract_id = ?", (cid_done,))
check("no notification rows remain for deleted contract", not remaining, str(remaining))

# ---- [C] Pending approval is cancelled on delete ---------------------------
print("\n[C] Delete contract cancels pending approval + todos")
cid_pending, cr = make_contract("审批中删除的合同")
check("create contract for pending approval", cid_pending and cr.status_code == 200, jr(cr))
r = client.post(f"/api/contracts/{cid_pending}/submit", headers=H, json={})
check("submit pending contract", r.status_code == 200, jr(r))
check("pending todo visible in approvals",
      any(t["contract_id"] == cid_pending
          for t in data(client.get("/api/approvals", headers=H)).get("todos", [])))
check("pending todo visible on workbench",
      any(t["contract_id"] == cid_pending
          for t in data(client.get("/api/dashboard", headers=H)).get("todos", [])))

r = client.delete(f"/api/contracts/{cid_pending}", headers=H, json={"reason": "审批中删除测试"})
check("delete pending contract", r.status_code == 200, jr(r))
instances = sql_rows("SELECT status FROM approval_instance WHERE contract_id = ?", (cid_pending,))
check("approval instance cancelled", instances and all(i["status"] == "cancelled" for i in instances),
      str(instances))
nodes = sql_rows("SELECT result FROM approval_node n JOIN approval_instance i ON n.instance_id = i.id "
                 "WHERE i.contract_id = ? AND n.result = 'pending'", (cid_pending,))
check("no pending approval nodes remain", not nodes, str(nodes))
check("approval todo gone from approvals",
      not any(t["contract_id"] == cid_pending
              for t in data(client.get("/api/approvals", headers=H)).get("todos", [])))
check("approval todo gone from workbench",
      not any(t["contract_id"] == cid_pending
              for t in data(client.get("/api/dashboard", headers=H)).get("todos", [])))
notes_pending = sql_rows("SELECT id FROM notification WHERE contract_id = ?", (cid_pending,))
check("all notifications for pending contract purged", not notes_pending, str(notes_pending))

# ---- [D] Personal delete + admin invalid cleanup ---------------------------
print("\n[D] Notification delete permissions")
cid_live, cr = make_contract("保留的有效合同")
check("create live contract", cid_live and cr.status_code == 200, jr(cr))
n_u1 = insert_notification(uid_u1, cid_live)
n_u2 = insert_notification(uid_u2, cid_live)
n_sa = insert_notification(uid_sa, cid_live)

r = client.delete(f"/api/notifications/{n_u1}", headers=HU1)
check("user deletes own notification", r.status_code == 200, jr(r))
check("own notification removed", n_u1 not in notification_ids(uid_u1))

r = client.delete(f"/api/notifications/{n_u2}", headers=HU1)
check("user cannot delete another user's notification", r.status_code == 403, jr(r))

r = client.delete(f"/api/notifications/{n_u2}", headers=HU2)
check("owner deletes own notification", r.status_code == 200, jr(r))

r = client.delete(f"/api/notifications/invalid", headers=HU1)
check("non-admin cannot purge invalid notifications", r.status_code == 403, jr(r))

# Historical orphan: notification pointing at an already soft-deleted contract
before_count = data(client.get("/api/notifications/unread-count", headers=HSA)).get("count")
orphan = insert_notification(uid_sa, cid_done)
check("orphan notification hidden from inbox",
      not any(n["id"] == orphan
              for n in data(client.get("/api/notifications", headers=HSA)).get("items", [])))
after_count = data(client.get("/api/notifications/unread-count", headers=HSA)).get("count")
check("orphan excluded from unread count", after_count == before_count == 1,
      f"before={before_count}, after={after_count}")

r = client.delete("/api/notifications/invalid", headers=HSA)
check("system_admin purges invalid notifications", r.status_code == 200, jr(r))
check("purge reports the orphan", data(r).get("deleted", 0) >= 1, jr(r))
check("orphan physically removed", orphan not in notification_ids())

n_u1b = insert_notification(uid_u1, cid_live)
r = client.delete(f"/api/notifications/{n_u1b}", headers=HSA)
check("system_admin can delete another user's notification", r.status_code == 200, jr(r))
check("admin-deleted notification removed", n_u1b not in notification_ids())

check("system_admin's own notification intact", n_sa in notification_ids(uid_sa))

print("=" * 70)
print(f"RESULT: {len(PASS)} passed, {len(FAIL)} failed")
if FAIL:
    for name, detail in FAIL:
        print(f"  FAILED: {name} :: {detail}")
    sys.exit(1)
