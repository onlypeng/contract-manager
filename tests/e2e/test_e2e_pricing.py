"""E2E: 计价方式三模式（付款 / 按量计费 / 付款+按量）与处理费明细全链路。

覆盖：
- 字典下发三模式、fixed_total 为默认；旧单价系统变量已移除
- 付款模式：金额必填>0、无明细；金额计入统计
- 按量计费：金额必须留空、明细必填；明细不进金额统计
- 付款+按量：金额>0 且明细必填
- 处理费明细 CRUD：详情返回、编辑覆盖、校验（项目/单价）
- 台账返回 pricing_type、导出列不崩溃、含明细摘要
- 正文：计价方式显示字典 label；合同金额大写仍基于金额字段
"""
import io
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

# ---- 数据库结构：旧单价字段已移除，明细子表存在 ----
from app.db import get_db  # noqa: E402
with app.app_context():
    db = get_db()
    cols = [row[1] for row in db.execute("PRAGMA table_info(contract)")]
    check("legacy unit_price column removed", "unit_price" not in cols, str(cols))
    check("legacy price_unit column removed", "price_unit" not in cols, str(cols))
    tables = [row[0] for row in db.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")]
    check("fee item table exists", "contract_fee_item" in tables)

# ---- 字典：三模式随 meta 下发 ----
meta = (jr(client.get("/api/meta/bootstrap", headers=H)).get("data") or {})
pt = meta.get("dicts", {}).get("pricing_type") or []
pt_values = {x["value"] for x in pt}
check("pricing_type dict has 6 modes",
      pt_values == {"fixed_total", "unit_price", "mixed",
                    "receivable_fixed", "receivable_unit", "receivable_mixed"},
      str(pt))
check("fixed_total is default",
      any(x["value"] == "fixed_total" and x["is_default"] for x in pt), str(pt))
check("mode labels",
      {x["value"]: x["label"] for x in pt} == {
          "fixed_total": "付款",
          "unit_price": "付款按量",
          "mixed": "付款+付款按量",
          "receivable_fixed": "收款",
          "receivable_unit": "收款按量",
          "receivable_mixed": "收款+收款按量"},
      str([(x["value"], x["label"]) for x in pt]))

# ---- 系统变量：单价变量已移除，计价方式保留 ----
r = client.get("/api/templates/system-vars", headers=H)
items = (jr(r).get("data") or {}).get("items") or []
names = {i.get("name"): i for i in items}
check("system var 计价方式 kept",
      names.get("计价方式", {}).get("source") == "contract.pricing_type")
for gone in ("单价", "单价大写", "计价单位"):
    check(f"system var {gone} removed", gone not in names, str(names.get(gone)))

base = {
    "title": "污泥处置合同",
    "contract_type": "危废处置合同",
    "counterparty": "测试环保公司",
    "currency": "CNY",
    "start_date": "2026-01-01",
    "signed_date": "2026-01-01",
    "end_date": "2026-12-31",
}
fee_rows = [
    {"item_name": "污泥", "unit_price": "800", "price_unit": "吨"},
    {"item_name": "废渣", "unit_price": "500", "price_unit": "吨"},
    {"item_name": "飞灰", "unit_price": "1200", "price_unit": "吨"},
]

# ---- 校验：付款模式金额必填 ----
bad = client.post("/api/contracts", headers=H,
                  json={**base, "pricing_type": "fixed_total", "amount": ""})
check("fixed_total rejects empty amount", bad.status_code == 422,
      f"{bad.status_code} {str(jr(bad))[:200]}")

# ---- 校验：按量计费金额须留空 + 明细必填 ----
bad = client.post("/api/contracts", headers=H,
                  json={**base, "pricing_type": "unit_price", "amount": "", "fee_items": []})
check("unit_price requires fee items", bad.status_code == 422,
      f"{bad.status_code} {str(jr(bad))[:200]}")
bad = client.post("/api/contracts", headers=H,
                  json={**base, "pricing_type": "unit_price", "amount": "80000",
                        "fee_items": fee_rows})
check("unit_price rejects non-empty amount", bad.status_code == 422,
      f"{bad.status_code} {str(jr(bad))[:200]}")
# ---- 校验：处理费单价允许为 0（非负），负数/空值拒绝 ----
r = client.post("/api/contracts", headers=H,
                json={**base, "title": "零单价处理费合同", "pricing_type": "unit_price",
                      "amount": "",
                      "fee_items": [
                          {"item_name": "污泥", "unit_price": "0", "price_unit": "吨"},
                          {"item_name": "废渣", "unit_price": "0.00"},
                      ]})
cid_zero = (jr(r).get("data") or {}).get("id")
check("unit_price accepts zero unit price", r.status_code in (200, 201) and bool(cid_zero),
      f"{r.status_code} {str(jr(r))[:200]}")
if cid_zero:
    detail_zero = (jr(client.get(f"/api/contracts/{cid_zero}", headers=H)).get("data") or {})
    zero_items = detail_zero.get("fee_items") or []
    check("zero unit price persisted",
          len(zero_items) == 2 and all(float(item["unit_price"]) == 0 for item in zero_items),
          str(zero_items))
bad = client.post("/api/contracts", headers=H,
                  json={**base, "pricing_type": "unit_price", "amount": "",
                        "fee_items": [{"item_name": "污泥", "unit_price": "-1"}]})
check("unit_price rejects negative unit price", bad.status_code == 422,
      f"{bad.status_code} {str(jr(bad))[:200]}")
bad = client.post("/api/contracts", headers=H,
                  json={**base, "pricing_type": "unit_price", "amount": "",
                        "fee_items": [{"item_name": "污泥", "unit_price": ""}]})
check("unit_price rejects empty unit price", bad.status_code == 422,
      f"{bad.status_code} {str(jr(bad))[:200]}")

# ---- 校验：付款+按量金额与明细都要 ----
bad = client.post("/api/contracts", headers=H,
                  json={**base, "pricing_type": "mixed", "amount": "10000", "fee_items": []})
check("mixed requires fee items", bad.status_code == 422,
      f"{bad.status_code} {str(jr(bad))[:200]}")
bad = client.post("/api/contracts", headers=H,
                  json={**base, "pricing_type": "mixed", "amount": "", "fee_items": fee_rows})
check("mixed requires amount", bad.status_code == 422,
      f"{bad.status_code} {str(jr(bad))[:200]}")

# ---- 无效模式 ----
bad = client.post("/api/contracts", headers=H,
                  json={**base, "pricing_type": "not_in_dict", "amount": "1000"})
check("invalid pricing_type rejected", bad.status_code == 422,
      f"{bad.status_code} {str(jr(bad))[:200]}")

# ---- 正常创建：按量计费 + 3 项处理费，金额留空 ----
cid = None
r = client.post("/api/contracts", headers=H,
                json={**base, "pricing_type": "unit_price", "amount": "", "fee_items": fee_rows})
cr = jr(r)
cid = (cr.get("data") or {}).get("id")
check("create unit-price contract", r.status_code in (200, 201) and bool(cid),
      f"{r.status_code} {str(cr)[:200]}")

if cid:
    detail = (jr(client.get(f"/api/contracts/{cid}", headers=H)).get("data") or {})
    c = detail.get("contract") or {}
    check("detail pricing_type", c.get("pricing_type") == "unit_price", str(c.get("pricing_type")))
    check("detail amount empty", c.get("amount") in (None, 0), str(c.get("amount")))
    check("pricing_label resolved", detail.get("pricing_label") == "付款按量",
          str(detail.get("pricing_label")))
    items = detail.get("fee_items") or []
    check("detail returns 3 fee items", len(items) == 3, str(items))
    check("fee item fields",
          bool(items) and items[0].get("item_name") == "污泥"
          and float(items[0].get("unit_price") or 0) == 800.0
          and items[0].get("price_unit") == "吨",
          str(items[0]) if items else "no items")
    check("fee items sorted", [i["item_name"] for i in items] == ["污泥", "废渣", "飞灰"],
          str([i["item_name"] for i in items]))

    # ---- 编辑：改为付款+按量，覆盖明细 ----
    r = client.put(f"/api/contracts/{cid}", headers=H,
                   json={**base, "pricing_type": "mixed", "amount": "20000",
                         "fee_items": [{"item_name": "污泥", "unit_price": "850", "price_unit": "吨"}]})
    check("update to mixed mode", r.status_code == 200, f"{r.status_code} {str(jr(r))[:200]}")
    detail2 = (jr(client.get(f"/api/contracts/{cid}", headers=H)).get("data") or {})
    c2 = detail2.get("contract") or {}
    items2 = detail2.get("fee_items") or []
    check("update persisted mode", c2.get("pricing_type") == "mixed", str(c2.get("pricing_type")))
    check("update persisted amount", float(c2.get("amount") or 0) == 20000.0, str(c2.get("amount")))
    check("fee items replaced not appended", len(items2) == 1 and items2[0]["item_name"] == "污泥"
          and float(items2[0]["unit_price"]) == 850.0, str(items2))

    # ---- 编辑：改回付款模式，明细应被清空 ----
    r = client.put(f"/api/contracts/{cid}", headers=H,
                   json={**base, "pricing_type": "fixed_total", "amount": "30000", "fee_items": []})
    check("update to fixed_total", r.status_code == 200, f"{r.status_code} {str(jr(r))[:200]}")
    detail3 = (jr(client.get(f"/api/contracts/{cid}", headers=H)).get("data") or {})
    check("fixed_total clears fee items", not detail3.get("fee_items"),
          str(detail3.get("fee_items")))

# ---- 统计口径：按量模式金额不进合计 ----
r = client.post("/api/contracts", headers=H,
                json={**base, "title": "纯按量固废合同", "pricing_type": "unit_price",
                      "amount": "", "fee_items": fee_rows})
cid2 = (jr(r).get("data") or {}).get("id")
r = client.get("/api/contracts", headers=H)
rows = (jr(r).get("data") or {}).get("items") or []
row2 = next((x for x in rows if x.get("id") == cid2), None)
check("ledger returns pricing_type", bool(rows) and "pricing_type" in rows[0],
      str(list(rows[0].keys())[:20]) if rows else "no rows")
check("unit-only contract amount not counted",
      row2 is not None and row2.get("amount") in (None, 0),
      str(row2.get("amount")) if row2 else "row missing")

# ---- 正文变量：计价方式 label + 金额大写仍基于 amounts ----
from app.template_vars import (  # noqa: E402
    apply_system_values, contract_context, resolve_pricing_label, system_values,
)
from app.db import get_db as _get_db  # noqa: E402
with app.app_context():
    ctx = contract_context({
        "amount": "80000", "pricing_type": "unit_price", "title": "污泥处置",
    })
    vals = system_values(contract=ctx)
    check("合同金额大写 from amount", vals["合同金额大写"] == "捌万元整",
          vals.get("合同金额大写"))
    labelled = resolve_pricing_label(_get_db(), dict(ctx))
    check("pricing label resolved", labelled["pricing_type"] == "付款按量",
          str(labelled.get("pricing_type")))
    merged = apply_system_values({}, contract=labelled)
    check("计价方式 rendered as label", merged["计价方式"] == "付款按量",
          merged.get("计价方式"))
    check("单价 var no longer rendered", "单价" not in merged,
          str(merged.get("单价")))

# ---- 处理费计价依据：固定单价 / 交易时市场行情价 ----
boot = jr(client.get("/api/meta/bootstrap", headers=H)).get("data") or {}
basis_dict = (boot.get("dicts") or {}).get("fee_pricing_basis") or []
check("fee_pricing_basis dictionary exposed",
      {b.get("value") for b in basis_dict} == {"fixed", "market"}
      and any(b.get("value") == "fixed" and b.get("is_default") for b in basis_dict),
      str([(b.get("value"), b.get("label")) for b in basis_dict]))

market_base = {
    "title": "市场行情价处理合同",
    "contract_type": "危废处置合同",
    "counterparty": "行情测试相对方",
    "currency": "CNY",
    "signed_date": "2026-01-01",
    "end_date": "2026-12-31",
}
r = client.post("/api/contracts", headers=H, json={
    **market_base,
    "pricing_type": "unit_price",
    "amount": "",
    "fee_items": [
        {"item_name": "行情测试项", "pricing_basis": "market",
         "price_unit": "桶", "price_note": "按交易当日市场行情价"},
        {"item_name": "固定项", "pricing_basis": "fixed",
         "unit_price": "800", "price_unit": "吨"},
    ],
})
mid = (jr(r).get("data") or {}).get("id")
check("create contract with market-priced fee item",
      r.status_code in (200, 201) and bool(mid), f"{r.status_code} {str(jr(r))[:240]}")
if mid:
    d = jr(client.get(f"/api/contracts/{mid}", headers=H)).get("data") or {}
    items = d.get("fee_items") or []
    market_row = next((x for x in items if x.get("item_name") == "行情测试项"), {})
    fixed_row = next((x for x in items if x.get("item_name") == "固定项"), {})
    check("market fee row keeps basis/note and zero unit_price",
          market_row.get("pricing_basis") == "market"
          and market_row.get("price_note") == "按交易当日市场行情价"
          and float(market_row.get("unit_price") or 0) == 0.0
          and market_row.get("price_unit") == "桶",
          str(market_row))
    check("fixed fee row keeps fixed basis and price",
          fixed_row.get("pricing_basis") == "fixed"
          and float(fixed_row.get("unit_price") or 0) == 800.0,
          str(fixed_row))

r = client.post("/api/contracts", headers=H, json={
    **market_base, "title": "未知计价依据合同", "pricing_type": "unit_price",
    "amount": "", "fee_items": [{"item_name": "污泥", "pricing_basis": "guess"}],
})
check("unknown pricing basis rejected", r.status_code == 422, str(jr(r))[:200])

r = client.post("/api/contracts", headers=H, json={
    **market_base, "title": "行情说明超长合同", "pricing_type": "unit_price",
    "amount": "",
    "fee_items": [{"item_name": "污泥", "pricing_basis": "market",
                   "price_note": "x" * 201}],
})
check("overlong market price note rejected", r.status_code == 422, str(jr(r))[:200])

r = client.post("/api/contracts", headers=H, json={
    **market_base, "title": "固定单价缺价合同", "pricing_type": "unit_price",
    "amount": "",
    "fee_items": [{"item_name": "污泥", "pricing_basis": "fixed", "unit_price": ""}],
})
check("fixed basis still requires unit price", r.status_code == 422, str(jr(r))[:200])

# 工作台处理费项目聚合：区分固定价与市场价
stats = jr(client.get("/api/dashboard/stats", headers=H)).get("data") or {}
projects = stats.get("fee_projects") or []
market_proj = next(
    (p for p in projects if p.get("item_name") == "行情测试项" and p.get("price_unit") == "桶"),
    None,
)
check("dashboard fee projects separates market pricing",
      market_proj is not None
      and int(market_proj.get("market_count") or 0) >= 1
      and int(market_proj.get("fixed_count") or 0) == 0
      and market_proj.get("min_price") is None,
      str(market_proj))

# 正文表格变量包含计价方式/说明
from app.api.contracts import _resolve_template_values  # noqa: E402
with app.app_context():
    db = _get_db()
    resolved = _resolve_template_values(
        db,
        {
            "title": "行情",
            "pricing_type": "unit_price",
            "fee_items": [
                {"item_name": "行情测试项", "unit_price": 0, "price_unit": "桶",
                 "pricing_basis": "market", "price_note": "按交易当日市场行情价"},
                {"item_name": "固定项", "unit_price": 800, "price_unit": "吨",
                 "pricing_basis": "fixed", "price_note": None},
            ],
        },
        json.dumps({}, ensure_ascii=False),
    )
    fee_table = resolved.get("处理费用") or []
    check("template fee table carries basis and market label",
          len(fee_table) == 2
          and fee_table[0].get("计价方式") == "交易时市场行情价"
          and fee_table[0].get("单价") == "市场行情价"
          and fee_table[0].get("说明") == "按交易当日市场行情价"
          and fee_table[1].get("计价方式") == "固定单价"
          and fee_table[1].get("单价") == 800,
          str(fee_table))

# ---- 导出列不崩溃 ----
r = client.get("/api/contracts/export", headers=H)
check("export succeeds with fee summary column", r.status_code == 200, str(r.status_code))
if r.status_code == 200:
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(r.data))
    sheet = wb.active
    headers_row = [cell.value for cell in sheet[1]]
    fee_col = headers_row.index("处理费用明细") + 1 if "处理费用明细" in headers_row else None
    exported_text = ""
    if fee_col:
        exported_text = "；".join(
            str(sheet.cell(row=i, column=fee_col).value or "")
            for i in range(2, sheet.max_row + 1)
            if sheet.cell(row=i, column=2).value == "市场行情价处理合同"
        )
    check("export shows market-priced fee summary",
          "市场行情价" in exported_text and "按交易当日市场行情价" in exported_text,
          exported_text[:200])

print("=" * 70)
print(f"RESULT: {len(PASS)} passed, {len(FAIL)} failed")
if FAIL:
    for name, detail in FAIL:
        print(f"  FAILED: {name} :: {detail}")
    sys.exit(1)
