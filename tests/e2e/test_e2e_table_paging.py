"""E2E regression for list page_size (per-page count) support."""
import json
import os
import tempfile

TMP = tempfile.mkdtemp(prefix="cm-paging-")
os.environ["DATABASE_PATH"] = os.path.join(TMP, "test.db")
os.environ["UPLOAD_FOLDER"] = os.path.join(TMP, "uploads")
os.environ["SCHEDULER_ENABLED"] = "0"
os.environ["SEED_AUTO"] = "1"
os.environ["ADMIN_PASSWORD"] = "Admin@123"
os.environ["PDF_CONVERTER"] = "builtin"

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
        return {}


def auth(username, password):
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    token = jr(r).get("data", {}).get("token")
    return {"Authorization": f"Bearer {token}"} if token else {}


H = auth("admin", "Admin@123")
check("admin login", bool(H))

# ---- contracts page_size ----
r = client.get("/api/contracts?page=1&page_size=10", headers=H)
d = jr(r).get("data") or {}
check("contracts page_size=10 echoed", r.status_code == 200 and d.get("page_size") == 10, f"{r.status_code} {str(d)[:120]}")
check("contracts page_size bounds items", len(d.get("items", [])) <= 10, str(len(d.get("items", []))))
expected_pages = max(1, (int(d.get("total", 0)) + 9) // 10)
check("contracts total_pages follows page_size", d.get("total_pages") == expected_pages,
      f"{d.get('total_pages')} != {expected_pages}")

r = client.get("/api/contracts?page_size=9999", headers=H)
d = jr(r).get("data") or {}
check("contracts page_size clamped", r.status_code == 200 and d.get("page_size") == 200, str(d.get("page_size")))

r = client.get("/api/contracts?page_size=0", headers=H)
d = jr(r).get("data") or {}
check("contracts invalid page_size falls back", r.status_code == 200 and d.get("page_size") == 20, str(d.get("page_size")))

# ---- logs page_size ----
r = client.get("/api/admin/logs?page=1&page_size=5", headers=H)
d = jr(r).get("data") or {}
check("logs page_size=5 echoed", r.status_code == 200 and d.get("page_size") == 5, f"{r.status_code} {str(d)[:120]}")
check("logs page_size bounds items", len(d.get("items", [])) <= 5, str(len(d.get("items", []))))
total_logs = int(d.get("total", 0))
expected_log_pages = max(1, (total_logs + 4) // 5)
check("logs total_pages follows page_size", d.get("total_pages") == expected_log_pages,
      f"{d.get('total_pages')} != {expected_log_pages}")

r = client.get("/api/admin/logs?page_size=9999", headers=H)
d = jr(r).get("data") or {}
check("logs page_size clamped", r.status_code == 200 and d.get("page_size") == 200, str(d.get("page_size")))

# ---- 表格每页条数：独立字典类型（table_page_size），与性别/币种一致 ----
r = client.get("/api/meta/bootstrap", headers=H)
boot = jr(r).get("data") or {}
paging = boot.get("table_paging") or {}
check("bootstrap table_paging defaults",
      paging.get("page_sizes") == [10, 20, 50, 100] and paging.get("default_page_size") == 20,
      str(paging))

r = client.get("/api/dictionaries", headers=H)
dict_data = jr(r).get("data") or {}
type_codes = [t.get("code") for t in (dict_data.get("types") or [])]
check("dictionary has table_page_size type", "table_page_size" in type_codes, str(type_codes))
grouped = dict_data.get("grouped") or {}
entries = grouped.get("table_page_size") or []
check("table_page_size seeded entries",
      sorted(e.get("value") for e in entries) == ["10", "100", "20", "50"],
      str([(e.get("value"), e.get("is_default")) for e in entries]))
default_values = [e.get("value") for e in entries if e.get("is_default")]
check("table_page_size default is 20", default_values == ["20"], str(default_values))

system_keys = [e.get("value") for e in (grouped.get("system_config") or [])]
check("system_config no longer holds table page sizes",
      "table_page_size_options" not in system_keys and "table_default_page_size" not in system_keys,
      str(system_keys))

by_value = {e["value"]: e for e in entries}


def update_entry(entry_id, **fields):
    payload = {
        "label": fields.get("label", "条目"),
        "sort_order": 0,
        "is_active": True,
        "is_default": False,
        "remark": "",
    }
    payload.update(fields)
    return client.put(f"/api/dictionaries/entries/{entry_id}", headers=H, json=payload)


def bootstrap_paging():
    resp = client.get("/api/meta/bootstrap", headers=H)
    return (jr(resp).get("data") or {}).get("table_paging") or {}


# 设为默认：50 条/页
r = update_entry(by_value["50"]["id"], label=by_value["50"].get("label") or "50 条/页", is_default=True)
check("set default page size entry ok", r.status_code == 200, str(r.status_code))
paging = bootstrap_paging()
check("bootstrap default follows dictionary default flag",
      paging.get("default_page_size") == 50 and paging.get("page_sizes") == [10, 20, 50, 100],
      str(paging))

# 停用 100 条/页
r = update_entry(by_value["100"]["id"], label=by_value["100"].get("label") or "100 条/页", is_active=False)
check("disable page size entry ok", r.status_code == 200, str(r.status_code))
paging = bootstrap_paging()
check("disabled entry removed from page sizes", paging.get("page_sizes") == [10, 20, 50], str(paging))

# 新增 25 条/页 与非法值 abc
r25 = client.post("/api/dictionaries/entries", headers=H, json={
    "type_code": "table_page_size", "value": "25", "label": "25 条/页",
    "sort_order": 2, "is_active": True,
})
rbad = client.post("/api/dictionaries/entries", headers=H, json={
    "type_code": "table_page_size", "value": "abc", "label": "非法值",
    "sort_order": 9, "is_active": True,
})
check("create page size entries ok", r25.status_code < 300 and rbad.status_code < 300,
      f"{r25.status_code}/{rbad.status_code}")
paging = bootstrap_paging()
check("new numeric entry joins page sizes and invalid value ignored",
      paging.get("page_sizes") == [10, 20, 25, 50] and paging.get("default_page_size") == 50,
      str(paging))

# 默认项停用后回退到最小有效选项
r = update_entry(by_value["50"]["id"], label=by_value["50"].get("label") or "50 条/页", is_active=False)
paging = bootstrap_paging()
check("missing default falls back to smallest option",
      paging.get("page_sizes") == [10, 20, 25] and paging.get("default_page_size") == 10,
      str(paging))

print("=" * 70)
print(f"RESULT: {len(PASS)} passed, {len(FAIL)} failed")
if FAIL:
    for name, detail in FAIL:
        print("  FAILED:", name, detail)
    sys.exit(1)
