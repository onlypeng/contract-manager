"""E2E regression for the independent contract tag feature (local QA suite)."""
import json
import os
import sqlite3
import tempfile
from datetime import date, timedelta

TMP = tempfile.mkdtemp(prefix="cm-tags-")
os.environ["DATABASE_PATH"] = os.path.join(TMP, "test.db")
os.environ["UPLOAD_FOLDER"] = os.path.join(TMP, "uploads")
os.environ["SCHEDULER_ENABLED"] = "0"
os.environ["SEED_AUTO"] = "1"
os.environ["ADMIN_PASSWORD"] = "Admin@123"
os.environ["PDF_CONVERTER"] = "builtin"

import sys  # noqa: E402
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))  # noqa: E402

from app import create_app  # noqa: E402
from app.db import get_db  # noqa: E402
from app.utils import hash_password, now_str  # noqa: E402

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


def login(username, password="Pass@123"):
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    data = jr(r).get("data") or {}
    return {"Authorization": "Bearer " + data["token"]} if data.get("token") else None


def make_user(username, role):
    with app.app_context():
        db = get_db()
        if db.execute("SELECT 1 FROM user WHERE username=?", (username,)).fetchone():
            return
        db.execute(
            """INSERT INTO user (username,password_hash,display_name,role,department,
                                 department_id,is_active,created_at,permissions)
               VALUES (?,?,?,?,?,NULL,1,?, '[]')""",
            (username, hash_password("Pass@123"), username, role, "管理层", now_str()),
        )
        db.commit()


H = login("admin", "Admin@123")
check("admin login", H is not None)
make_user("tag_biz", "business")
make_user("tag_view", "viewer")
make_user("tag_legal", "legal")
HB, HV, HL = login("tag_biz"), login("tag_view"), login("tag_legal")

boot = jr(client.get("/api/meta/bootstrap", headers=H)).get("data") or {}
names = [t["value"] for t in boot.get("tags", [])]
check("bootstrap exposes tag options", "SCR催化剂" in names and "废机油" in names)
check("bootstrap tag menu/permission", boot["permissions"]["menus"].get("contract_tags") is True
      and boot["permissions"].get("can_manage_tags") is True)
check("tags removed from data dictionary", "contract_tag" not in boot["dicts"]
      and "waste_type" not in boot["dicts"])
check("default tags are ungrouped",
      all(not (t.get("group") or "") for t in boot.get("tags", [])))
check("no auto-promoted group in master",
      "固废种类" not in {g["name"] for g in boot.get("groups", [])})

# --- tag CRUD + validation ---
# Tag groups must come from the group master (分组管理).
r = client.post("/api/groups", headers=H, json={"name": "业务分类"})
check("create group for tag grouping", r.status_code == 200)
r = client.post("/api/tags", headers=H, json={
    "name": "临时越权分组标签", "group_name": "未登记的分组",
})
check("tag group outside master rejected", r.status_code == 422
      and "分组管理" in str(jr(r)))
r = client.post("/api/tags", headers=H, json={
    "name": "年度框架", "group_name": "业务分类", "description": "年度框架合同",
    "sort_order": 30, "is_active": True,
})
tid = (jr(r).get("data") or {}).get("id")
check("create custom tag", r.status_code == 200 and tid)
detail_tag = jr(client.get(f"/api/tags/{tid}", headers=H)).get("data", {}).get("tag", {})
check("tag stores group", detail_tag.get("group_name") == "业务分类")
tags_payload = jr(client.get("/api/tags", headers=H)).get("data") or {}
check("tag list exposes groups",
      "业务分类" in {g["name"] for g in tags_payload.get("groups", [])})
boot_tags = {x["value"]: x for x in boot.get("tags", [])}
check("seeded tags stay ungrouped",
      not (boot_tags.get("SCR催化剂", {}).get("group") or ""))
r = client.post("/api/tags", headers=H, json={"name": "年度框架"})
check("duplicate tag rejected", r.status_code == 422 and "已存在" in str(jr(r)))
r = client.post("/api/tags", headers=H, json={"name": " "})
check("blank tag rejected", r.status_code == 422)
r = client.post("/api/tags", headers=H, json={"name": "x" * 51})
check("overlong tag rejected", r.status_code == 422)
r = client.get(f"/api/tags/{tid}", headers=H)
check("tag detail returns fields", r.status_code == 200
      and jr(r)["data"]["tag"]["sort_order"] == 30
      and jr(r)["data"]["tag"]["is_active"] in (1, True))

# --- permissions ---
check("no token -> 401", client.get("/api/tags").status_code == 401)
for label, hdr in (("business", HB), ("viewer", HV)):
    r1 = client.post("/api/tags", headers=hdr, json={"name": f"by_{label}"})
    r2 = client.put(f"/api/tags/{tid}", headers=hdr, json={"name": "hack", "is_active": True})
    r3 = client.post(f"/api/tags/{tid}/toggle", headers=hdr, json={})
    r4 = client.delete(f"/api/tags/{tid}", headers=hdr, json={})
    check(f"{label} cannot mutate tags", all(x.status_code == 403 for x in (r1, r2, r3, r4)))
    r5 = client.get("/api/tags", headers=hdr)
    check(f"{label} sees scoped tag list", r5.status_code == 200)

# --- contract tagging + filter + dashboard ---
today = date.today()
payload = {
    "title": "标签回归合同", "contract_type": "服务协议", "counterparty": "标签测试相对方",
    "amount": 1000, "currency": "CNY", "start_date": today.isoformat(),
    "end_date": (today + timedelta(days=8)).isoformat(),
    "tags": ["SCR催化剂", "年度框架"],
}
r = client.post("/api/contracts", headers=H, json=payload)
cid = (jr(r).get("data") or {}).get("id")
check("create contract with multi tags", r.status_code == 200 and cid)
detail = jr(client.get(f"/api/contracts/{cid}", headers=H)).get("data") or {}
check("detail tags returned", detail.get("tags") == ["SCR催化剂", "年度框架"]
      and detail.get("tag_labels") == ["SCR催化剂", "年度框架"])
listed = jr(client.get("/api/contracts?tag=" + "年度框架", headers=H)).get("data") or {}
check("list filter by tag", any(i["id"] == cid for i in listed.get("items", [])))
by_group = jr(client.get("/api/contracts?tag_group=" + "业务分类", headers=H)).get("data") or {}
check("list filter by tag group", any(i["id"] == cid for i in by_group.get("items", [])))
# 标签视图汇总：每个标签一行，多标签合同分别计入；未打标签单独一行；标签数量去重
r = client.get("/api/contracts/tag-summary", headers=H)
summary_data = jr(r).get("data") or {}
summary_items = {item["tag"]: item for item in summary_data.get("items", [])}
check("tag-summary 200 with per-tag + untagged rows",
      r.status_code == 200 and "未打标签" in {i["tag_label"] for i in summary_data.get("items", [])}
      and summary_items.get("年度框架", {}).get("total_count", 0) >= 1
      and summary_items.get("SCR催化剂", {}).get("total_count", 0) >= 1,
      str(list(summary_items))[:240])
summary_totals = summary_data.get("totals") or {}
check("tag-summary totals count distinct contracts",
      summary_totals.get("total_count", 0) >= 1
      and summary_totals.get("tagged_count", 0) >= 1
      and summary_totals.get("tagged_count", 0) <= summary_totals.get("total_count", 0),
      str(summary_totals))
none_list = jr(client.get("/api/contracts?tag=__none__", headers=H)).get("data") or {}
check("list filter by untagged (__none__) excludes tagged contract",
      not any(i["id"] == cid for i in none_list.get("items", [])))
bad = client.post("/api/contracts", headers=H, json={**payload, "tags": ["不存在标签"]})
check("invalid tag rejected on create", bad.status_code == 422 and "标签" in str(jr(bad)))
dash = jr(client.get("/api/dashboard", headers=H)).get("data") or {}
due = next((i for i in dash.get("due_soon", []) if i["id"] == cid), None)
check("dashboard due list carries tags", due is not None
      and due.get("tag_labels") == ["SCR催化剂", "年度框架"])
check("dashboard tag expiry groups", {w["label"] for w in dash.get("tag_expiring", [])}
      >= {"SCR催化剂", "年度框架"})
# legacy payload key compatibility
r = client.put(f"/api/contracts/{cid}", headers=H, json={**payload, "tags": None, "waste_types": ["废机油"]})
detail = jr(client.get(f"/api/contracts/{cid}", headers=H)).get("data") or {}
check("update tags via legacy field", r.status_code == 200 and detail.get("tags") == ["废机油"])

# --- rename sync / disable / delete rules ---
# Re-attach the custom tag so the current contract uses it.
rr = client.put(f"/api/contracts/{cid}", headers=H, json={**payload, "tags": ["年度框架"]})
check("template contract re-attached custom tag", rr.status_code == 200)
r = client.put(f"/api/tags/{tid}", headers=H, json={
    "name": "年度框架协议", "group_name": "业务分类", "description": "x",
    "is_active": True, "sort_order": 31, "sync_contracts": False,
})
check("rename in-use tag without sync rejected", r.status_code == 422)
r = client.put(f"/api/tags/{tid}", headers=H, json={
    "name": "年度框架协议", "group_name": "业务分类", "description": "x",
    "is_active": True, "sort_order": 31, "sync_contracts": True,
})
detail = jr(client.get(f"/api/contracts/{cid}", headers=H)).get("data") or {}
check("rename with sync updates contract tags", r.status_code == 200
      and detail.get("tags") == ["年度框架协议"])

r = client.post(f"/api/tags/{tid}/toggle", headers=H, json={})
check("disable tag", r.status_code == 200)
# a new contract cannot use the disabled tag
r = client.post("/api/contracts", headers=H, json={
    **payload, "title": "禁用标签合同", "tags": ["年度框架协议"],
})
check("disabled tag rejected for new contract", r.status_code == 422)

r = client.delete(f"/api/tags/{tid}", headers=H, json={})
check("delete in-use tag without force rejected", r.status_code == 422)
r = client.delete(f"/api/tags/{tid}", headers=H, json={"force": True})
detail = jr(client.get(f"/api/contracts/{cid}", headers=H)).get("data") or {}
check("force delete tag removes links", r.status_code == 200 and detail.get("tags") == [])

# --- deleted default tags do not resurrect after restart seed ---
with app.app_context():
    db = get_db()
    row = db.execute("SELECT id, name FROM contract_tag_master WHERE name='废滤芯'").fetchone()
    if row:
        db.execute("DELETE FROM contract_tag_master WHERE id=?", (row["id"],))
        db.commit()
conn = sqlite3.connect(os.environ["DATABASE_PATH"])
conn.row_factory = sqlite3.Row
from app.db import _seed_contract_tags  # noqa: E402
_seed_contract_tags(conn, now_str())
conn.commit()
row = conn.execute("SELECT 1 FROM contract_tag_master WHERE name='废滤芯'").fetchone()
conn.close()
check("deleted tag is not re-seeded on restart", row is None)

print("=" * 72)
print(f"RESULT: {len(PASS)} passed, {len(FAIL)} failed")
print("=" * 72)
if FAIL:
    for name, detail in FAIL:
        print("FAIL:", name, detail)
    raise SystemExit(1)
