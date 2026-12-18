"""E2E: 合同金额大写 template variable resolves automatically from contract amount."""
import io
import json
import os
import tempfile

TMP = tempfile.mkdtemp(prefix="cm-e2e-upper-")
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

# ---- 系统变量列表包含合同金额大写 ----
r = client.get("/api/templates/system-vars", headers=H)
items = (jr(r).get("data") or {}).get("items") or []
upper = next((i for i in items if i.get("name") == "合同金额大写"), None)
check("system vars include 合同金额大写", bool(upper), str([i.get("name") for i in items]))
check("合同金额大写 links to contract.amount_upper",
      bool(upper) and upper.get("source") == "contract.amount_upper", str(upper))

# ---- 上传示例 DOCX 模板并检查字段自动标记 ----
from app.sample_template import build_sample_docx  # noqa: E402

r = client.post(
    "/api/templates", headers=H,
    data={
        "name": "金额大写测试模板", "contract_type": "服务协议",
        "file": (io.BytesIO(build_sample_docx()), "upper.docx",
                 "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    },
    content_type="multipart/form-data",
)
body = jr(r)
tid = (body.get("data") or {}).get("id")
check("upload sample template", r.status_code in (200, 201) and bool(tid),
      f"{r.status_code} {str(body)[:160]}")

r = client.get(f"/api/templates/{tid}/fields", headers=H)
fields = (jr(r).get("data") or {}).get("items") or []
f_upper = next((f for f in fields if f.get("name") == "合同金额大写"), None)
check("template fields recognise 合同金额大写 as auto variable",
      bool(f_upper) and f_upper.get("auto") is True
      and f_upper.get("auto_source") == "contract.amount_upper"
      and f_upper.get("required") is False,
      str(f_upper))

# ---- 渲染填写后的 PDF，验证大写金额自动填入 ----
def render_text(amount, extra_values=None):
    payload = {
        "contract": {
            "title": "测试合同",
            "amount": amount,
            "currency": "CNY",
            "start_date": "2026-01-01",
            "end_date": "2026-12-31",
            "counterparty": "测试相对方",
        },
        "values": extra_values or {},
    }
    resp = client.post(f"/api/templates/{tid}/render/pdf", headers=H, json=payload)
    if resp.status_code != 200:
        return None, f"{resp.status_code} {resp.data[:120]!r}"
    try:
        import pymupdf
        doc = pymupdf.open(stream=resp.data, filetype="pdf")
        text = "".join(page.get_text() for page in doc)
        doc.close()
        return text, ""
    except Exception as exc:  # pragma: no cover
        return None, f"{type(exc).__name__}: {exc}"


text, err = render_text("1234.56")
check("render pdf succeeds", text is not None, err)
if text is not None:
    flat = text.replace("\n", "")
    check("render PDF contains auto Chinese uppercase amount",
          "壹仟贰佰叁拾肆元伍角陆分" in flat, flat[:300])

text, err = render_text("10000")
if text is not None:
    flat = text.replace("\n", "")
    check("render PDF follows changed amount (壹万元整)",
          "壹万元整" in flat, flat[:300])

text, err = render_text("888", extra_values={"合同金额大写": "手工大写测试"})
if text is not None:
    flat = text.replace("\n", "")
    check("manual override still wins", "手工大写测试" in flat, flat[:300])

# ---- 合同保存时自动解析并落库大写金额 ----
payload = {
    "title": "金额大写测试合同",
    "contract_type": "服务协议",
    "counterparty": "测试相对方",
    "amount": "12345.67",
    "currency": "CNY",
    "start_date": "2026-01-01",
    "signed_date": "2026-01-02",
    "end_date": "2026-12-31",
    "template_id": tid,
    "template_values": {"合作内容": "测试服务", "服务明细": [{"服务内容": "咨询", "数量": "1", "单价": "100", "小计": "100"}]},
}
r = client.post("/api/contracts", headers=H, json=payload)
cr = jr(r)
cid = (cr.get("data") or {}).get("id")
check("create contract with template", r.status_code in (200, 201) and bool(cid),
      f"{r.status_code} {str(cr)[:200]}")
if cid:
    r = client.get(f"/api/contracts/{cid}", headers=H)
    tv = (jr(r).get("data") or {}).get("template_values") or {}
    if isinstance(tv, str):
        try:
            tv = json.loads(tv)
        except Exception:
            tv = {}
    check("saved contract template_values contains 合同金额大写",
          tv.get("合同金额大写") == "壹万贰仟叁佰肆拾伍元陆角柒分", str(tv)[:200])

print("=" * 70)
print(f"RESULT: {len(PASS)} passed, {len(FAIL)} failed")
if FAIL:
    for name, detail in FAIL:
        print("  FAILED:", name, detail)
    sys.exit(1)
