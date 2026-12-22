"""E2E: 相对方 / 模板关联分组与标签，并在合同录入前按分组标签过滤。

覆盖：
- 幂等迁移：group_name 列与 counterparty_tag / template_tag 关联表
- 相对方 / 模板创建、编辑、详情、列表过滤、bootstrap 下发分组与标签
- 分组、标签改名与删除时同步相对方 / 模板引用
- 标签删除需显式确认并清理所有引用
- 过滤后的模板与相对方仍可正常创建合同
"""
import io
import json
import os
import sys
import tempfile

TMP = tempfile.mkdtemp(prefix="cm-e2e-master-links-")
os.environ["DATABASE_PATH"] = os.path.join(TMP, "test.db")
os.environ["UPLOAD_FOLDER"] = os.path.join(TMP, "uploads")
os.environ["SCHEDULER_ENABLED"] = "0"
os.environ["SEED_AUTO"] = "1"
os.environ["ADMIN_PASSWORD"] = "Admin@123"
os.environ["PDF_CONVERTER"] = "builtin"

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))  # noqa: E402

from werkzeug.datastructures import MultiDict  # noqa: E402

from app import create_app  # noqa: E402
from app.db import get_db  # noqa: E402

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


r = client.post("/api/auth/login", json={"username": "admin", "password": "Admin@123"})
H = {"Authorization": "Bearer " + data(r).get("token", "")}
check("admin login", len(H["Authorization"]) > 20)

PDF = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF\n"


def upload_template(name, group="", tags=None):
    payload = MultiDict([
        ("name", name),
        ("contract_type", "服务协议"),
        ("group_name", group),
    ])
    for tag in tags or []:
        payload.add("tags", tag)
    payload.add("file", (io.BytesIO(PDF), "tpl.pdf"))
    return client.post(
        "/api/templates", data=payload, headers=H,
        content_type="multipart/form-data",
    )


# ---- schema ----------------------------------------------------------------
with app.app_context():
    db = get_db()
    tables = {row[0] for row in db.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    check("counterparty_tag table exists", "counterparty_tag" in tables)
    check("template_tag table exists", "template_tag" in tables)
    check("counterparty has group_name",
          "group_name" in {row[1] for row in db.execute(
              "PRAGMA table_info(counterparty)")})
    check("template has group_name",
          "group_name" in {row[1] for row in db.execute(
              "PRAGMA table_info(contract_template)")})

# ---- master data -----------------------------------------------------------
g1 = client.post("/api/groups", json={"name": "项目甲"}, headers=H)
g2 = client.post("/api/groups", json={"name": "项目乙"}, headers=H)
check("create groups", g1.status_code == 200 and g2.status_code == 200)
t1 = client.post("/api/tags", json={"name": "污泥处置", "group_name": "项目甲"}, headers=H)
t2 = client.post("/api/tags", json={"name": "设备维修"}, headers=H)
check("create tags", t1.status_code == 200 and t2.status_code == 200)

cp1 = client.post("/api/counterparties", headers=H, json={
    "name": "甲环保", "group_name": "项目甲", "tags": ["污泥处置"],
})
cp2 = client.post("/api/counterparties", headers=H, json={
    "name": "甲科技", "group_name": "项目甲", "tags": ["设备维修"],
})
cp3 = client.post("/api/counterparties", headers=H, json={"name": "通用客户"})
check("create counterparties with links",
      all(x.status_code == 200 for x in (cp1, cp2, cp3)),
      str([jr(x) for x in (cp1, cp2, cp3)]))

tpl1 = upload_template("甲项目服务模板", "项目甲", ["污泥处置"])
tpl2 = upload_template("甲项目维修模板", "项目甲", ["设备维修"])
tpl3 = upload_template("通用服务模板")
check("upload templates with links",
      all(x.status_code == 200 for x in (tpl1, tpl2, tpl3)),
      str([jr(x) for x in (tpl1, tpl2, tpl3)]))
tpl1_id = data(tpl1).get("id")
tpl2_id = data(tpl2).get("id")

# ---- bootstrap -------------------------------------------------------------
meta = data(client.get("/api/meta/bootstrap", headers=H))
cp_by_name = {row["name"]: row for row in meta.get("counterparties", [])}
tpl_by_name = {row["name"]: row for row in meta.get("templates", [])}
check("bootstrap counterparty links",
      cp_by_name.get("甲环保", {}).get("group_name") == "项目甲"
      and cp_by_name.get("甲环保", {}).get("tags") == ["污泥处置"],
      str(cp_by_name.get("甲环保")))
check("bootstrap template links",
      tpl_by_name.get("甲项目服务模板", {}).get("group_name") == "项目甲"
      and tpl_by_name.get("甲项目服务模板", {}).get("tags") == ["污泥处置"],
      str(tpl_by_name.get("甲项目服务模板")))

# ---- filtering -------------------------------------------------------------
def cp_names(query):
    return {row["name"] for row in data(
        client.get(f"/api/counterparties?{query}", headers=H)).get("items", [])}


def tpl_names(query):
    return {row["name"] for row in data(
        client.get(f"/api/templates?{query}", headers=H)).get("items", [])}


check("counterparty filters by group and tags (any-of)",
      cp_names("group_name=%E9%A1%B9%E7%9B%AE%E7%94%B2&tags=%E6%B1%A1%E6%B3%A5%E5%A4%84%E7%BD%AE")
      == {"甲环保"})
check("counterparty group filter includes universal records",
      cp_names("group_name=%E9%A1%B9%E7%9B%AE%E7%94%B2")
      == {"甲环保", "甲科技", "通用客户"})
check("counterparty strict group filter excludes universal records",
      cp_names("group_name=%E9%A1%B9%E7%9B%AE%E7%94%B2&strict_group=1")
      == {"甲环保", "甲科技"})
check("counterparty multi-tag filter",
      cp_names("tags=%E6%B1%A1%E6%B3%A5%E5%A4%84%E7%BD%AE&tags=%E8%AE%BE%E5%A4%87%E7%BB%B4%E4%BF%AE")
      == {"甲环保", "甲科技"})
check("template filters by group and tags",
      tpl_names("group_name=%E9%A1%B9%E7%9B%AE%E7%94%B2&tags=%E6%B1%A1%E6%B3%A5%E5%A4%84%E7%BD%AE")
      == {"甲项目服务模板"})
check("template group filter includes universal records",
      tpl_names("group_name=%E9%A1%B9%E7%9B%AE%E7%94%B2")
      == {"甲项目服务模板", "甲项目维修模板", "通用服务模板"})
check("template strict group filter",
      tpl_names("group_name=%E9%A1%B9%E7%9B%AE%E7%94%B2&strict_group=1")
      == {"甲项目服务模板", "甲项目维修模板"})

options = data(client.get("/api/counterparties/options?tags=%E6%B1%A1%E6%B3%A5%E5%A4%84%E7%BD%AE", headers=H))
check("counterparty options carry tags",
      [row["name"] for row in options] == ["甲环保"]
      and options[0]["tags"] == ["污泥处置"], str(options))

# ---- validation ------------------------------------------------------------
bad_group = client.post("/api/counterparties", headers=H, json={
    "name": "错误分组", "group_name": "不存在的分组"})
check("unknown counterparty group rejected", bad_group.status_code == 422)
bad_tag = upload_template("错误标签模板", "项目甲", ["不存在的标签"])
check("unknown template tag rejected", bad_tag.status_code == 422)

# ---- detail & contract creation --------------------------------------------
cp_detail = data(client.get(f"/api/counterparties/{data(cp1).get('id')}", headers=H))
check("counterparty detail returns tags",
      cp_detail.get("counterparty", {}).get("tags") == ["污泥处置"], str(cp_detail))

new_contract = client.post("/api/contracts", headers=H, json={
    "title": "甲环保污泥服务", "contract_type": "服务协议",
    "counterparty": "甲环保", "amount": 1000,
    "group_name": "项目甲", "tags": ["污泥处置"],
    "template_id": tpl1_id,
})
check("contract creation with filtered master data", new_contract.status_code == 200,
      str(jr(new_contract)))

# ---- group rename sync -----------------------------------------------------
grp_detail = data(client.get("/api/groups/1", headers=H))
check("group detail lists master references",
      grp_detail.get("linked_counterparties") == 2
      and grp_detail.get("linked_templates") == 2,
      str(grp_detail))
renamed_group = client.put("/api/groups/1", json={"name": "项目甲改"}, headers=H)
rd = data(renamed_group)
check("group rename syncs counterparties and templates",
      rd.get("synced_counterparties") == 2 and rd.get("synced_templates") == 2,
      str(rd))
cp_after_rename = data(client.get("/api/meta/bootstrap", headers=H)).get("counterparties", [])
check("group rename sync visible in bootstrap",
      any(row["group_name"] == "项目甲改" for row in cp_after_rename),
      str(cp_after_rename))

# Tag rename sync (contract / counterparty / template tag names all follow)
tag_detail = data(client.get("/api/tags/1", headers=H))
check("tag detail lists master references",
      tag_detail.get("linked_counterparties") == 1
      and tag_detail.get("linked_templates") == 1, str(tag_detail))
renamed_tag = client.put("/api/tags/1", json={
    "name": "污泥处置改", "group_name": "项目甲改", "sync_contracts": True,
}, headers=H)
td = data(renamed_tag)
check("tag rename syncs master links",
      td.get("synced_counterparties") == 1 and td.get("synced_templates") == 1,
      str(td))
check("renamed tag still filterable",
      cp_names("tags=%E6%B1%A1%E6%B3%A5%E5%A4%84%E7%BD%AE%E6%94%B9") == {"甲环保"}
      and tpl_names("tags=%E6%B1%A1%E6%B3%A5%E5%A4%84%E7%BD%AE%E6%94%B9")
      == {"甲项目服务模板"})

# ---- delete sync -----------------------------------------------------------
delete_linked = client.delete("/api/tags/1", json={}, headers=H)
check("linked tag delete requires confirmation", delete_linked.status_code == 422,
      str(jr(delete_linked)))
force_delete = client.delete("/api/tags/1", json={"force": True}, headers=H)
fd = data(force_delete)
check("tag delete clears master links",
      force_delete.status_code == 200
      and fd.get("removed_counterparty_links") == 1
      and fd.get("removed_template_links") == 1, str(jr(force_delete)))
check("master rows survive tag deletion",
      len(data(client.get("/api/counterparties", headers=H)).get("items", [])) == 3
      and len(data(client.get("/api/templates", headers=H)).get("items", [])) == 3)

# Group deletion migrates master references to another group.
delete_group = client.delete("/api/groups/1", json={"migrate_to": "2"}, headers=H)
gd = data(delete_group)
check("group delete migrates master references",
      delete_group.status_code == 200
      and gd.get("migrated_counterparties") == 2
      and gd.get("migrated_templates") == 2, str(jr(delete_group)))
check("migrated group visible in list",
      all(row.get("group_name") == "项目乙" for row in
          data(client.get("/api/counterparties?keyword=%E7%94%B2", headers=H)).get("items", [])),
      str(data(client.get("/api/counterparties", headers=H)).get("items", [])))

# ---- template / counterparty deletion cleans links ------------------------
check("delete template removes its tag links",
      client.delete(f"/api/templates/{tpl2_id}", headers=H).status_code == 200
      and not any(
          row["name"] == "甲项目维修模板"
          for row in data(client.get("/api/templates", headers=H)).get("items", [])
      ))
with app.app_context():
    db = get_db()
    check("template_tag rows cleaned",
          db.execute("SELECT COUNT(*) FROM template_tag WHERE template_id = ?",
                     (tpl2_id,)).fetchone()[0] == 0)

print("=" * 70)
print(f"RESULT: {len(PASS)} passed, {len(FAIL)} failed")
if FAIL:
    for name, detail in FAIL:
        print(f"  FAILED: {name} :: {detail}")
    sys.exit(1)
