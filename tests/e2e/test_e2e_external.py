"""External (counterparty-stamped) contract registration + approval E2E."""
import io
import json
import os
import tempfile

TMP = tempfile.mkdtemp(prefix="cm-e2e-external-")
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

PDF = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF\n"
JPG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"
PNG = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name if cond else (name, detail))
    print(f"  [{'PASS' if cond else 'FAIL'}] {name}" + ("" if cond else f" :: {detail}"))


def jr(r):
    try:
        return json.loads(r.data)
    except Exception:
        return {"_raw": r.data[:200].decode("utf-8", "replace")}


H = {"Authorization": "Bearer " + jr(
    client.post("/api/auth/login", json={"username": "admin", "password": "Admin@123"})
)["data"]["token"]}

print("=" * 70)
print("EXTERNAL CONTRACT APPROVAL E2E TEST")
print("=" * 70)

CTYPE = "外部测试专用类型"
with app.app_context():
    from app.db import get_db
    db = get_db()
    if not db.execute(
        "SELECT 1 FROM dict_entry WHERE type_code='contract_type' AND value=?",
        (CTYPE,),
    ).fetchone():
        db.execute(
            """INSERT INTO dict_entry (type_code,value,label,sort_order,is_active,created_at,updated_at)
               VALUES ('contract_type',?,?,?,1,?,?)""",
            (CTYPE, CTYPE, 96, "2026-01-01 00:00:00", "2026-01-01 00:00:00"),
        )
    db.commit()


def make_flow(nodes, contract_type=CTYPE, name="类型专属流程"):
    r = client.post("/api/flows", headers=H, json={
        "name": name, "contract_type": contract_type, "description": "外部测试",
        "is_active": True, "nodes": nodes,
    })
    if r.status_code not in (200, 201):
        return None, jr(r)
    fid = jr(r)["data"]["id"]
    r2 = client.put(f"/api/flows/{fid}", headers=H, json={
        "name": name, "contract_type": contract_type, "description": "外部测试",
        "is_active": True, "nodes": nodes,
    })
    if r2.status_code != 200:
        return None, jr(r2)
    return fid, None


def node(name, role="admin"):
    return {"node_name": name, "approver_type": "role", "approver_role": role,
            "department_id": None, "sign_mode": "single",
            "condition_field": "", "condition_op": "eq", "condition_value": ""}


# Custom per-type flow: external contracts must NOT use this one.
type_flow_id, err = make_flow([node("内部类型专属节点")])
check("type-specific flow created", bool(type_flow_id), str(err))

# ---------------------------------------------------------------- [A] view flows
print("\n[A] External approval flow is seeded and listed")
r = client.get("/api/flows", headers=H)
flows = (jr(r).get("data") or {}).get("items") or []
ext_flows = [f for f in flows if f.get("source") == "external"]
check("external flow seeded", len(ext_flows) == 1, str([f.get("name") for f in flows]))
ext_flow = ext_flows[0] if ext_flows else {}
check("external flow keyed by reserved marker",
      ext_flow.get("contract_type") == "__external__", str(ext_flow.get("contract_type")))
check("external flow has 3 default nodes", ext_flow.get("node_count") == 3,
      str(ext_flow.get("node_count")))
ext_flow_id = ext_flow.get("id")
r = client.get(f"/api/flows/{ext_flow_id}", headers=H)
ext_nodes = (jr(r).get("data") or {}).get("nodes") or []
ext_node_names = [n["node_name"] for n in ext_nodes]
check("default external chain: 业务复核 → 法务审核 → 管理员终审",
      ext_node_names == ["业务部门复核", "法务审核", "管理员终审"], str(ext_node_names))


def make_external(submit=False, scan_files=None, **overrides):
    """Post a multipart external registration. scan_files: list of (bytes, name)."""
    if scan_files is None:
        scan_files = [(JPG, "stamped.jpg")]
    fields = {
        "title": "外部对方盖章合同",
        "contract_type": CTYPE,
        "counterparty": "对方盖章公司",
        "amount": "18888.00",
        "currency": "CNY",
        "start_date": "2026-06-01",
        "signed_date": "2026-06-01",
        "end_date": "2027-05-31",
        "department": "管理层",
        "signer": "对方签署人",
        "remark": "对方盖章后寄送扫描件",
    }
    fields.update(overrides)
    fields["submit"] = "1" if submit else "0"
    data = dict(fields)
    if scan_files:
        data["sealed_scan"] = [(io.BytesIO(blob), filename) for blob, filename in scan_files]
    return client.post(
        "/api/contracts/external", headers=H, data=data,
        content_type="multipart/form-data",
    )


# ---------------------------------------------------------------- [B] validation
print("\n[B] Validation: stamped scan is mandatory and must be a real image/PDF")
r = make_external(scan_files=[])
check("missing scan rejected 422", r.status_code == 422,
      str(r.status_code) + " " + str(jr(r))[:200])
check("missing scan error mentions 盖章",
      any("盖章" in e for e in (jr(r).get("errors") or [])), str(jr(r).get("errors")))
r = make_external(scan_files=[(b"not a pdf at all", "fake.pdf")])
check("fake magic rejected 422", r.status_code == 422, str(r.status_code))
r = make_external(scan_files=[(b"hello", "notes.txt")])
check("unsupported extension rejected 422", r.status_code == 422, str(r.status_code))


def detail(cid):
    return jr(client.get(f"/api/contracts/{cid}", headers=H))["data"]


# ---------------------------------------------------------------- [C] multi-page draft
print("\n[C] Multi-page scan upload -> draft -> submit -> approval -> signed")
r = make_external(submit=False, scan_files=[
    (JPG, "page1.jpg"), (PNG, "page2.png"), (PDF, "page3.pdf"),
])
res = jr(r)
check("draft external create 200", r.status_code == 200,
      str(r.status_code) + " " + str(res)[:200])
data = res.get("data") or {}
cid = data.get("id")
check("registered as draft", data.get("status") == "draft", str(data.get("status")))
det = detail(cid)
check("contract source is external", det["contract"]["source"] == "external",
      det["contract"].get("source"))
sealed = [f for f in det["files"] if f["file_category"] == "sealed_scan"]
sealed_types = sorted(f["file_type"] for f in sealed)
check("3 sealed pages stored", len(sealed) == 3, str(len(sealed)))
check("pages typed main/page2/page3", sealed_types == ["main", "page2", "page3"],
      str(sealed_types))
check("all sealed pages are current", all(f["is_current"] for f in sealed),
      str([f["is_current"] for f in sealed]))
check("has_sealed true", det.get("has_sealed") is True, str(det.get("has_sealed")))
check("draft can be submitted", det["permissions"]["can_submit"] is True,
      str(det["permissions"].get("can_submit")))

r = client.post(f"/api/contracts/{cid}/submit", headers=H, json={})
check("submit draft 200", r.status_code == 200, str(r.status_code) + " " + str(jr(r))[:200])
det = detail(cid)
check("status approving after submit", det["contract"]["status"] == "approving",
      det["contract"]["status"])
node_names = [n["node_name"] for n in det["nodes"]]
check("external flow used (not type flow)", "内部类型专属节点" not in node_names,
      str(node_names))
check("external chain nodes created", node_names == ["业务部门复核", "法务审核", "管理员终审"],
      str(node_names))


def approve_until_done(cid, limit=12):
    trail = []
    for _ in range(limit):
        det = detail(cid)
        inst = det.get("instance") or {}
        if inst.get("status") != "pending":
            break
        order = inst.get("current_node_order")
        pending = next(
            (n for n in det.get("nodes", [])
             if n["node_order"] == order and n["result"] == "pending"), None,
        )
        if pending is None:
            break
        r = client.post(f"/api/approvals/{pending['id']}/approve",
                        headers=H, json={"comment": "同意"})
        trail.append((r.status_code, jr(r).get("message")))
    return trail


trail = approve_until_done(cid)
check("all nodes approved 200", trail and all(code == 200 for code, _ in trail), str(trail))
det = detail(cid)
check("external contract becomes signed after approval",
      det["contract"]["status"] == "signed", det["contract"]["status"])
check("signed date preserved from registration",
      det["contract"]["signed_date"] == "2026-06-01", str(det["contract"].get("signed_date")))
check("signer preserved from registration",
      det["contract"]["signer"] == "对方签署人", str(det["contract"].get("signer")))
check("final approval message mentions 已签署",
      any("已签署" in (msg or "") for _, msg in trail), str(trail[-1:]))

# ---------------------------------------------------------------- [D] reject & resubmit
print("\n[D] Reject returns to draft; edit + resubmit creates a new instance")
r = make_external(submit=True, scan_files=[(JPG, "single.jpg")],
                  title="外部驳回测试合同")
data = jr(r).get("data") or {}
cid2 = data.get("id")
check("submit-on-create goes straight to approving",
      data.get("status") == "approving", str(data.get("status")))
det2 = detail(cid2)
inst2 = det2.get("instance") or {}
order = inst2.get("current_node_order")
pending = next((n for n in det2.get("nodes", [])
                if n["node_order"] == order and n["result"] == "pending"), None)
check("pending node found for reject", pending is not None, str(order))
r = client.post(f"/api/approvals/{pending['id']}/reject",
                headers=H, json={"comment": "盖章不清晰，请重新扫描"})
check("reject 200", r.status_code == 200, str(r.status_code) + " " + str(jr(r))[:200])
det2 = detail(cid2)
check("rejected external returns to draft", det2["contract"]["status"] == "draft",
      det2["contract"]["status"])
check("rejected draft can resubmit", det2["permissions"]["can_submit"] is True, "")
r = client.put(f"/api/contracts/{cid2}", headers=H, json={
    "title": "外部驳回测试合同（已补充）", "contract_type": CTYPE,
    "counterparty": "对方盖章公司", "amount": "20000", "currency": "CNY",
    "start_date": "2026-06-01", "signed_date": "2026-06-01", "end_date": "2027-05-31",
    "department": "管理层", "remark": "补充说明",
})
check("edit rejected external 200", r.status_code == 200, str(r.status_code) + " " + str(jr(r))[:200])
r = client.post(f"/api/contracts/{cid2}/submit", headers=H, json={})
check("resubmit 200", r.status_code == 200, str(r.status_code) + " " + str(jr(r))[:200])
det2 = detail(cid2)
check("new instance pending after resubmit",
      (det2.get("instance") or {}).get("status") == "pending",
      str((det2.get("instance") or {}).get("status")))

# ---------------------------------------------------------------- [E] flow config
print("\n[E] External flow is editable; disabling falls back to type flow")
r = client.put(f"/api/flows/{ext_flow_id}", headers=H, json={
    "name": "外部合同审批（自定义）", "contract_type": "__external__",
    "description": "自定义外部审批链", "is_active": True,
    "nodes": [node("外部初审"), node("外部终审", role="legal")],
})
check("update external flow 200", r.status_code == 200,
      str(r.status_code) + " " + str(jr(r))[:200])
r = client.get(f"/api/flows/{ext_flow_id}", headers=H)
cfg = jr(r).get("data") or {}
check("external flow keeps reserved contract_type",
      cfg.get("flow", {}).get("contract_type") == "__external__",
      str(cfg.get("flow", {}).get("contract_type")))
check("external flow nodes updated",
      [n["node_name"] for n in cfg.get("nodes", [])] == ["外部初审", "外部终审"],
      str([n["node_name"] for n in cfg.get("nodes", [])]))

r = make_external(submit=True, scan_files=[(JPG, "new.jpg")], title="外部新流程合同")
cid3 = (jr(r).get("data") or {}).get("id")
check("create under updated flow 200", r.status_code == 200, str(r.status_code))
names3 = [n["node_name"] for n in detail(cid3).get("nodes", [])]
check("updated external chain applied", names3 == ["外部初审", "外部终审"], str(names3))

# Disable external flow -> new external contract falls back to the type flow.
r = client.post(f"/api/flows/{ext_flow_id}/toggle", headers=H, json={})
check("disable external flow 200", r.status_code == 200, str(r.status_code))
r = make_external(submit=True, scan_files=[(JPG, "fallback.jpg")], title="外部回退流程合同")
cid4 = (jr(r).get("data") or {}).get("id")
check("create under fallback 200", r.status_code == 200, str(r.status_code))
names4 = [n["node_name"] for n in detail(cid4).get("nodes", [])]
check("disabled external flow falls back to type flow",
      "内部类型专属节点" in names4, str(names4))
# Re-enable for cleanliness.
client.post(f"/api/flows/{ext_flow_id}/toggle", headers=H, json={})

print("\n" + "=" * 70)
print(f"RESULT: {len(PASS)} passed, {len(FAIL)} failed")
print("=" * 70)
if FAIL:
    for item in FAIL:
        print("FAILED:", item)
    raise SystemExit(1)
