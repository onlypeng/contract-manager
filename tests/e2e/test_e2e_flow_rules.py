"""Approval flow rules E2E: or-sign, and-sign and conditional gates (isolated DB)."""
import json
import os
import shutil
import tempfile

TMP = tempfile.mkdtemp(prefix="cm-e2e-rules-")
os.environ["DATABASE_PATH"] = os.path.join(TMP, "test.db")
os.environ["UPLOAD_FOLDER"] = os.path.join(TMP, "uploads")
os.environ["SCHEDULER_ENABLED"] = "0"
os.environ["SEED_AUTO"] = "1"
os.environ["ADMIN_PASSWORD"] = "Admin@123"

import sys  # noqa: E402
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))  # noqa: E402

from app import create_app  # noqa: E402
from app.utils import hash_password  # noqa: E402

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


def login(u, p="Pass@123"):
    r = client.post("/api/auth/login", json={"username": u, "password": p})
    return {"Authorization": "Bearer " + jr(r)["data"]["token"]}


H = login("admin", "Admin@123")

print("=" * 70)
print("APPROVAL FLOW RULES E2E TEST")
print("=" * 70)

# Register test contract types into the dictionary so flows/contracts accept them.
with app.app_context():
    from app.db import get_db
    db = get_db()
    for i, val in enumerate(("或签合同", "会签合同", "条件合同"), start=90):
        if not db.execute("SELECT 1 FROM dict_entry WHERE type_code='contract_type' AND value=?",
                          (val,)).fetchone():
            db.execute(
                """INSERT INTO dict_entry (type_code,value,label,sort_order,is_active,created_at,updated_at)
                   VALUES ('contract_type',?,?,?,1,?,?)""",
                (val, val, i, "2026-01-01 00:00:00", "2026-01-01 00:00:00"),
            )
    db.commit()

# ---- setup extra users via direct DB (admin API also supports this) --------
with app.app_context():
    from app.db import get_db
    db = get_db()
    for uname, disp, role in (
        ("legal1", "法务甲", "legal"), ("legal2", "法务乙", "legal"),
        ("legal3", "法务丙", "legal"),
    ):
        if not db.execute("SELECT 1 FROM user WHERE username=?", (uname,)).fetchone():
            db.execute(
                """INSERT INTO user (username,password_hash,display_name,role,is_active,created_at)
                   VALUES (?,?,?,?,1,?)""",
                (uname, hash_password("Pass@123"), disp, role, "2026-01-01 00:00:00"),
            )
    db.commit()

# ---- helper: create a flow with given nodes --------------------------------
def make_flow(contract_type, nodes):
    r = client.post("/api/flows", headers=H, json={
        "name": f"测试流程-{contract_type}", "contract_type": contract_type,
        "description": "规则测试", "is_active": True, "nodes": nodes,
    })
    if r.status_code not in (200, 201):
        return None, jr(r)
    fid = jr(r)["data"]["id"]
    # Create only makes the shell; PUT saves the ordered node list.
    r2 = client.put(f"/api/flows/{fid}", headers=H, json={
        "name": f"测试流程-{contract_type}", "contract_type": contract_type,
        "description": "规则测试", "is_active": True, "nodes": nodes,
    })
    if r2.status_code != 200:
        return None, jr(r2)
    return fid, None

def node(name, role="legal", mode="single", cfield="", cop="eq", cval=""):
    return {"node_name": name, "approver_type": "role", "approver_role": role,
            "department_id": None, "sign_mode": mode,
            "condition_field": cfield, "condition_op": cop, "condition_value": cval}

def make_contract(ctype, amount="1000"):
    r = client.post("/api/contracts", headers=H, json={
        "title": f"规则测试-{ctype}", "contract_type": ctype,
        "counterparty": "测试相对方", "amount": amount, "currency": "CNY",
        "start_date": "2026-01-01", "signed_date": "2026-01-02", "end_date": "2026-12-31",
        "department": "管理层",
    })
    return jr(r)["data"]["id"]

def submit(cid):
    return client.post(f"/api/contracts/{cid}/submit", headers=H, json={})

def pending_nodes(cid):
    r = client.get(f"/api/contracts/{cid}", headers=H)
    det = jr(r)["data"]
    return det["instance"], det.get("nodes", [])

# ---------------------------------------------------------------- [A] or-sign
print("\n[A] Or-sign: first approval clears the node")
fid, err = make_flow("或签合同", [node("法务或签", mode="or")])
check("or-sign flow created", bool(fid), str(err))
if fid:
    cid = make_contract("或签合同")
    _r = submit(cid)
    check("submit or-sign 200", _r.status_code == 200,
          f"{_r.status_code} {str(jr(_r))[:400]}")
    inst, nodes = pending_nodes(cid)
    check("or-sign created 3 peer nodes", len(nodes) == 3, f"nodes={len(nodes)}")
    check("or-sign peers share order",
          len({n["node_order"] for n in nodes}) == 1, str([n["node_order"] for n in nodes]))
    # approve one node as admin (admin can act on any node)
    first = min(nodes, key=lambda n: n["id"])
    r = client.post(f"/api/approvals/{first['id']}/approve", headers=H, json={"comment": "或签通过"})
    check("approve one or-sign peer 200", r.status_code == 200, str(r.status_code))
    inst, nodes = pending_nodes(cid)
    check("instance approved after one vote", inst["status"] == "approved", inst["status"])
    results = sorted(n["result"] for n in nodes)
    check("peers marked skipped", results.count("skipped") == 2, str(results))

# ---------------------------------------------------------------- [B] and-sign
print("\n[B] And-sign: all peers must approve")
fid, err = make_flow("会签合同", [node("法务会签", mode="and")])
check("and-sign flow created", bool(fid), str(err))
if fid:
    cid = make_contract("会签合同")
    check("submit and-sign 200", submit(cid).status_code == 200)
    inst, nodes = pending_nodes(cid)
    check("and-sign created 3 peer nodes", len(nodes) == 3, f"nodes={len(nodes)}")
    nodes_sorted = sorted(nodes, key=lambda n: n["id"])
    r = client.post(f"/api/approvals/{nodes_sorted[0]['id']}/approve", headers=H, json={"comment": "1"})
    check("first and-sign vote 200", r.status_code == 200, str(r.status_code))
    inst, _ = pending_nodes(cid)
    check("still pending after one vote", inst["status"] == "pending", inst["status"])
    r = client.post(f"/api/approvals/{nodes_sorted[1]['id']}/approve", headers=H, json={"comment": "2"})
    inst, _ = pending_nodes(cid)
    check("still pending after two votes", inst["status"] == "pending", inst["status"])
    r = client.post(f"/api/approvals/{nodes_sorted[2]['id']}/approve", headers=H, json={"comment": "3"})
    inst, _ = pending_nodes(cid)
    check("approved after all votes", inst["status"] == "approved", inst["status"])

# ---------------------------------------------------------------- [C] condition
print("\n[C] Conditional gate: skip non-matching node")
fid, err = make_flow("条件合同", [
    node("金额大于5万", mode="single", cfield="amount", cop="gt", cval="50000"),
    node("末尾审批", mode="single"),
])
check("condition flow created", bool(fid), str(err))
if fid:
    # Low amount -> first node skipped, only 1 node
    cid_low = make_contract("条件合同", amount="1000")
    submit(cid_low)
    _, nodes_low = pending_nodes(cid_low)
    check("low amount skips gated node", len(nodes_low) == 1, f"nodes={len(nodes_low)}")
    # High amount -> both nodes present
    cid_high = make_contract("条件合同", amount="80000")
    submit(cid_high)
    _, nodes_high = pending_nodes(cid_high)
    check("high amount includes gated node", len(nodes_high) == 2, f"nodes={len(nodes_high)}")

print("\n" + "=" * 70)
print(f"RESULT: {len(PASS)} passed, {len(FAIL)} failed")
for name, detail in FAIL:
    print(f"  - {name}: {detail[:300]}")
print("=" * 70)

shutil.rmtree(TMP, ignore_errors=True)
import sys
sys.exit(1 if FAIL else 0)
