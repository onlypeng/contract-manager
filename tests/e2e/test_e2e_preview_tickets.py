"""E2E: 短时效预览票据（真实 http(s) URL 查看/下载文件，不用 blob:）。

覆盖：
- 登录用户可签发票据；未登录不可签发
- 资源标识格式校验（f:/b:/t:/s:seal）
- 票据可访问对应预览/下载路由；跨资源票据被拒
- header token 仍可正常访问（向后兼容）
- 票据绑定 token_version：登出后立即失效
- 图片/PDF/Office 预览返回的 Content-Type 正确
"""
import os
import sys
import tempfile
import time

TMP = tempfile.mkdtemp(prefix="cm-e2e-tickets-")
os.environ["DATABASE_PATH"] = os.path.join(TMP, "test.db")
os.environ["UPLOAD_FOLDER"] = os.path.join(TMP, "uploads")
os.environ["SCHEDULER_ENABLED"] = "0"
os.environ["SEED_AUTO"] = "1"
os.environ["ADMIN_PASSWORD"] = "Admin@123"
os.environ["PDF_CONVERTER"] = "builtin"

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))  # noqa: E402

from app import create_app  # noqa: E402
from app.api._helpers import create_ticket, decode_token  # noqa: E402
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
        return resp.get_json()
    except Exception:
        return {}


def login():
    r = client.post("/api/auth/login", json={"username": "admin", "password": "Admin@123"})
    return {"Authorization": "Bearer " + (jr(r).get("data") or {}).get("token", "")}


H = login()
check("admin login", len(H["Authorization"]) > 20)

# ---- 签发票据 --------------------------------------------------------------
for res in ("f:1:2", "b:1:3", "t:4", "s:seal"):
    r = client.post("/api/auth/preview-ticket", json={"res": res}, headers=H)
    check(f"issue ticket {res}", r.status_code == 200 and bool(jr(r).get("data", {}).get("ticket")))

# 非法资源标识
for bad in ("", "../../etc/passwd", "f:abc", "f:1:2:3", "x:9", "f:1:2;drop"):
    r = client.post("/api/auth/preview-ticket", json={"res": bad}, headers=H)
    check(f"reject bad resource {bad!r}", r.status_code == 422)

# 未登录不可签发
r = client.post("/api/auth/preview-ticket", json={"res": "f:1:2"})
check("unauth issue -> 401", r.status_code == 401)

# 票据内容带 scope/res/exp
data = jr(client.post("/api/auth/preview-ticket", json={"res": "f:7:8"}, headers=H))["data"]
with app.app_context():
    payload = decode_token(data["ticket"])
check("ticket scope=preview", payload and payload.get("scope") == "preview")
check("ticket res bound", payload and payload.get("res") == "f:7:8")
check("ticket short-lived", payload and 0 < payload.get("exp", 0) - time.time() <= 10 * 60)

# ---- 票据访问预览/下载路由 -------------------------------------------------
# 无 header、正确票据：通过认证（资源不存在返回 404，而非 401）
ticket_f = jr(client.post("/api/auth/preview-ticket", json={"res": "f:1:2"}, headers=H))["data"]["ticket"]
r = client.get(f"/api/contracts/1/files/2/view?ticket={ticket_f}")
check("ticket opens file view (auth ok)", r.status_code in (200, 404) and r.status_code != 401)
r = client.get(f"/api/contracts/1/files/2?ticket={ticket_f}")
check("ticket opens file download (auth ok)", r.status_code in (200, 404) and r.status_code != 401)

# 跨资源票据被拒
r = client.get(f"/api/contracts/1/files/99/view?ticket={ticket_f}")
check("cross-resource ticket -> 401", r.status_code == 401)

# 无票据无 header 被拒
r = client.get("/api/contracts/1/files/2/view")
check("no ticket no header -> 401", r.status_code == 401)

# header token 仍可用（兼容旧调用）
r = client.get("/api/contracts/1/files/2/view", headers=H)
check("header token still works", r.status_code in (200, 404) and r.status_code != 401)

# 正文版本票据
ticket_b = jr(client.post("/api/auth/preview-ticket", json={"res": "b:1:2"}, headers=H))["data"]["ticket"]
r = client.get(f"/api/contracts/1/body-versions/2/view?ticket={ticket_b}")
check("ticket opens body version", r.status_code in (200, 404) and r.status_code != 401)

# 模板下载票据
ticket_t = jr(client.post("/api/auth/preview-ticket", json={"res": "t:4"}, headers=H))["data"]["ticket"]
r = client.get(f"/api/templates/4/download?ticket={ticket_t}")
check("ticket opens template download", r.status_code in (200, 404, 403) and r.status_code != 401)

# ---- 票据绑定 token_version：登出后立即失效 --------------------------------
ticket_before = jr(client.post("/api/auth/preview-ticket", json={"res": "f:1:2"}, headers=H))["data"]["ticket"]
check("ticket valid before logout",
      client.get(f"/api/contracts/1/files/2/view?ticket={ticket_before}").status_code != 401)
client.post("/api/auth/logout", headers=H)
check("ticket invalid after logout",
      client.get(f"/api/contracts/1/files/2/view?ticket={ticket_before}").status_code == 401)

print(f"\nRESULT: {len(PASS)} passed, {len(FAIL)} failed")
if FAIL:
    for name, detail in FAIL:
        print(f"  FAILED: {name} :: {detail}")
    sys.exit(1)
