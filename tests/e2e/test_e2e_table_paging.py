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

# ---- bootstrap 表格分页条数来自系统配置字典 ----
r = client.get("/api/meta/bootstrap", headers=H)
boot = jr(r).get("data") or {}
paging = boot.get("table_paging") or {}
check("bootstrap table_paging defaults",
      paging.get("page_sizes") == [10, 20, 50, 100] and paging.get("default_page_size") == 20,
      str(paging))

r = client.get("/api/dictionaries", headers=H)
dict_data = jr(r).get("data") or {}
entries = (dict_data.get("grouped") or {}).get("system_config", [])
options_entry = next((e for e in entries if e.get("value") == "table_page_size_options"), None)
default_entry = next((e for e in entries if e.get("value") == "table_default_page_size"), None)
check("system_config has table page size entries", bool(options_entry and default_entry),
      str([e.get("value") for e in entries]))

if options_entry and default_entry:
    def update_entry(entry_id, label, remark):
        return client.put(
            f"/api/dictionaries/entries/{entry_id}",
            headers=H,
            json={"label": label, "sort_order": 0, "is_active": True, "remark": remark},
        )

    r1 = update_entry(options_entry["id"], options_entry.get("label") or "表格每页条数选项", "5, 10, 25")
    r2 = update_entry(default_entry["id"], default_entry.get("label") or "表格默认每页条数", "10")
    check("dictionary entry update ok", r1.status_code == 200 and r2.status_code == 200,
          f"{r1.status_code}/{r2.status_code}")

    r = client.get("/api/meta/bootstrap", headers=H)
    paging = (jr(r).get("data") or {}).get("table_paging") or {}
    check("bootstrap follows dictionary page sizes",
          paging.get("page_sizes") == [5, 10, 25] and paging.get("default_page_size") == 10,
          str(paging))

    # 默认值不在选项内时回退到最小选项
    update_entry(default_entry["id"], default_entry.get("label") or "表格默认每页条数", "30")
    r = client.get("/api/meta/bootstrap", headers=H)
    paging = (jr(r).get("data") or {}).get("table_paging") or {}
    check("default page size not in options falls back to smallest",
          paging.get("default_page_size") == 5, str(paging))

    # 非法选项回退内置默认
    update_entry(options_entry["id"], options_entry.get("label") or "表格每页条数选项", "abc,0,-3")
    r = client.get("/api/meta/bootstrap", headers=H)
    paging = (jr(r).get("data") or {}).get("table_paging") or {}
    check("malformed options fall back to defaults",
          paging.get("page_sizes") == [10, 20, 50, 100], str(paging))

print("=" * 70)
print(f"RESULT: {len(PASS)} passed, {len(FAIL)} failed")
if FAIL:
    for name, detail in FAIL:
        print("  FAILED:", name, detail)
    sys.exit(1)
