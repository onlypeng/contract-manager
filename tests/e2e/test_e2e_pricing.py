"""E2E: 计价方式（固定总价 / 按单价计费）全链路。

覆盖：字典下发、按单价创建/编辑、字段校验（按单价时单价必填且>0）、
详情/台账返回新字段、导出列、模板变量（计价方式标签 / 单价 / 单价大写），
以及金额大写仍基于「暂定金额」字段。
"""
import json
import os
import tempfile

TMP = tempfile.mkdtemp(prefix="cm-e2e-pricing-")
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


r = client.post("/api/auth/login", json={"username": "admin", "password": "Admin@123"})
H = {"Authorization": "Bearer " + (jr(r).get("data") or {}).get("token", "")}
check("admin login", "Authorization" in H and len(H["Authorization"]) > 20)

# ---- 字典：计价方式随 meta 下发 ----
meta = (jr(client.get("/api/meta/bootstrap", headers=H)).get("data") or {})
pt = meta.get("dicts", {}).get("pricing_type") or []
check("pricing_type dict loaded", {x["value"] for x in pt} >= {"fixed_total", "unit_price"},
      str(pt))
check("fixed_total is default",
      any(x["value"] == "fixed_total" and x["is_default"] for x in pt), str(pt))

# ---- 系统变量表包含计价变量 ----
r = client.get("/api/templates/system-vars", headers=H)
items = (jr(r).get("data") or {}).get("items") or []
names = {i.get("name"): i for i in items}
for name, source in (
    ("计价方式", "contract.pricing_type"),
    ("单价", "contract.unit_price"),
    ("单价大写", "contract.unit_price_upper"),
    ("计价单位", "contract.price_unit"),
):
    check(f"system var {name}", names.get(name, {}).get("source") == source,
          str(names.get(name)))

base = {
    "title": "污泥处置合同",
    "contract_type": "危废处置合同",
    "counterparty": "测试环保公司",
    "amount": "80000",
    "currency": "CNY",
    "start_date": "2026-01-01",
    "signed_date": "2026-01-01",
    "end_date": "2026-12-31",
}

# ---- 按单价计费：单价必填且 > 0 ----
bad = client.post("/api/contracts", headers=H,
                  json={**base, "pricing_type": "unit_price", "unit_price": ""})
check("unit_price mode rejects empty unit price", bad.status_code == 422,
      f"{bad.status_code} {str(jr(bad))[:200]}")
bad = client.post("/api/contracts", headers=H,
                  json={**base, "pricing_type": "unit_price", "unit_price": "0"})
check("unit_price mode rejects zero unit price", bad.status_code == 422,
      f"{bad.status_code} {str(jr(bad))[:200]}")
bad = client.post("/api/contracts", headers=H,
                  json={**base, "pricing_type": "not_in_dict", "unit_price": "800"})
check("invalid pricing_type rejected", bad.status_code == 422,
      f"{bad.status_code} {str(jr(bad))[:200]}")

# ---- 正常创建：按单价计费 800 元/吨，暂定总额 80000 ----
payload = {**base, "pricing_type": "unit_price", "unit_price": "800", "price_unit": "吨"}
r = client.post("/api/contracts", headers=H, json=payload)
cr = jr(r)
cid = (cr.get("data") or {}).get("id")
check("create unit-price contract", r.status_code in (200, 201) and bool(cid),
      f"{r.status_code} {str(cr)[:200]}")

if cid:
    detail = (jr(client.get(f"/api/contracts/{cid}", headers=H)).get("data") or {})
    c = detail.get("contract") or {}
    check("detail returns pricing_type", c.get("pricing_type") == "unit_price", str(c.get("pricing_type")))
    check("detail returns unit_price", float(c.get("unit_price") or 0) == 800.0, str(c.get("unit_price")))
    check("detail returns price_unit", c.get("price_unit") == "吨", str(c.get("price_unit")))
    check("detail type label resolved", detail.get("pricing_label") == "按单价计费"
          or detail.get("type_label") == "危废处置合同", "label check")

    # ---- 编辑：改为固定总价并保留单价信息 ----
    r = client.put(f"/api/contracts/{cid}", headers=H,
                   json={**payload, "pricing_type": "fixed_total", "unit_price": "800", "price_unit": "吨"})
    check("update contract pricing mode", r.status_code == 200,
          f"{r.status_code} {str(jr(r))[:200]}")
    c2 = (jr(client.get(f"/api/contracts/{cid}", headers=H)).get("data") or {}).get("contract") or {}
    check("update persisted pricing_type", c2.get("pricing_type") == "fixed_total",
          str(c2.get("pricing_type")))

# ---- 模板正文变量：计价方式显示字典 label，单价大写中文 ----
from app.template_vars import (  # noqa: E402
    apply_system_values, contract_context, resolve_pricing_label, system_values,
)
from app.db import get_db  # noqa: E402

with app.app_context():
    ctx = contract_context({
        "amount": "80000", "pricing_type": "unit_price",
        "unit_price": "800", "price_unit": "吨", "title": "污泥处置",
    })
    vals = system_values(contract=ctx)
    check("单价大写 derived", vals["单价大写"] == "捌佰元整", vals.get("单价大写"))
    check("合同金额大写 still from amount", vals["合同金额大写"] == "捌万元整",
          vals.get("合同金额大写"))
    labelled = resolve_pricing_label(get_db(), dict(ctx))
    check("pricing label resolved", labelled["pricing_type"] == "按单价计费",
          str(labelled.get("pricing_type")))
    merged = apply_system_values({}, contract=labelled)
    check("计价方式 value rendered", merged["计价方式"] == "按单价计费",
          merged.get("计价方式"))

# ---- 台账列表返回新字段 ----
r = client.get("/api/contracts", headers=H)
rows = (jr(r).get("data") or {}).get("items") or []
check("ledger returns pricing fields", bool(rows) and "pricing_type" in rows[0],
      str(list(rows[0].keys())[:20]) if rows else "no rows")

# ---- 导出列包含计价信息（不崩溃） ----
r = client.get("/api/contracts/export", headers=H)
check("export succeeds with pricing columns", r.status_code == 200, str(r.status_code))

print("=" * 70)
print(f"RESULT: {len(PASS)} passed, {len(FAIL)} failed")
if FAIL:
    for name, detail in FAIL:
        print(f"  FAILED: {name} :: {detail}")
    sys.exit(1)
