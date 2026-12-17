"""Authorization regression suite for the API security audit findings.

Covers every verification point from API_SECURITY_AUDIT.md:
H-1..H-3, M-1..M-10, L-1..L-4 using an isolated database and upload dir.

Run:  python tests/e2e/test_e2e_authz_regression.py
"""
import io
import json
import os
import shutil
import tempfile

TMP = tempfile.mkdtemp(prefix="cm-authz-")
os.environ["DATABASE_PATH"] = os.path.join(TMP, "test.db")
os.environ["UPLOAD_FOLDER"] = os.path.join(TMP, "uploads")
os.environ["SCHEDULER_ENABLED"] = "0"
os.environ["SEED_AUTO"] = "1"
os.environ["ADMIN_PASSWORD"] = "Admin@123"
os.environ["PDF_CONVERTER"] = "builtin"

import sys  # noqa: E402
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))  # noqa: E402

from app import create_app  # noqa: E402
from app.rate_limit import reset_rate_limits  # noqa: E402
from app.sample_template import build_sample_docx  # noqa: E402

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
        return {"_raw": resp.data[:200].decode("utf-8", "replace")}


def login(username, password="Pass@123"):
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    body = jr(r)
    return {"Authorization": "Bearer " + body["data"]["token"]}


def token_of(headers):
    return headers["Authorization"].split(" ", 1)[1]


H = login("admin", "Admin@123")
ADMIN_ID = 1
PDF = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF\n"
JPG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"
PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
       b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01"
       b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82")

print("=" * 72)
print("API AUTHORIZATION REGRESSION E2E TEST")
print(f"temp dir: {TMP}")
print("=" * 72)


def dept_by_name(name):
    rows = (jr(client.get("/api/departments", headers=H)).get("data") or {}).get("items") or []
    return next((d for d in rows if d["name"] == name), None)


def new_dept(name, code, rules=None):
    r = client.post("/api/departments", headers=H, json={
        "name": name, "code": code, "is_active": True,
        "permissions": rules or [],
    })
    return (jr(r).get("data") or {}).get("id")


def new_position(name, code, department_id, rules):
    r = client.post("/api/positions", headers=H, json={
        "name": name, "code": code, "department_id": department_id,
        "description": "授权回归测试岗位", "is_active": True,
        "permissions": rules,
    })
    return (jr(r).get("data") or {}).get("id")


def user_id_by_username(username):
    rows = (jr(client.get("/api/admin/users", headers=H)).get("data") or {}).get("items") or []
    row = next((u for u in rows if u["username"] == username), None)
    return row["id"] if row else None


def new_user(username, display_name, role, department_id, position_id=None,
             permissions=None, password="Pass@123", login_after=True):
    payload = {
        "username": username, "display_name": display_name, "password": password,
        "role": role, "department_id": department_id,
        "position_id": position_id, "permissions": permissions or [],
        "gender": "", "email": "",
    }
    r = client.post("/api/admin/users", headers=H, json=payload)
    body = jr(r)
    if r.status_code != 200:
        return None, None, r
    uid = user_id_by_username(username)
    return uid, (login(username, password) if login_after else None), r


def create_contract(token, title="测试合同", department="测试一部",
                    template_id=None, extra=None):
    payload = {
        "title": title, "contract_type": "服务协议",
        "counterparty": "回归测试相对方", "amount": "10000",
        "currency": "CNY", "start_date": "2026-01-01",
        "signed_date": "2026-01-02", "end_date": "2026-12-31",
        "department": department,
    }
    if template_id:
        payload["template_id"] = template_id
        payload["template_values"] = {"合作内容": "测试服务"}
    if extra:
        payload.update(extra)
    return client.post("/api/contracts", headers=token, json=payload)


def create_signed(token, title="已签测试合同", department="测试一部"):
    data = {
        "title": title, "contract_type": "服务协议",
        "counterparty": "回归测试相对方", "amount": "20000",
        "currency": "CNY", "start_date": "2026-01-01",
        "signed_date": "2026-01-02", "end_date": "2026-12-31",
        "department": department, "signer": "测试签署人",
        "sealed_scan": [(io.BytesIO(JPG), "signed.jpg")],
    }
    return client.post("/api/contracts/signed", headers=token, data=data,
                       content_type="multipart/form-data")


def contract_detail(token, cid):
    r = client.get(f"/api/contracts/{cid}", headers=token)
    return r, (jr(r).get("data") or {})


def upload_contract_file(token, cid, category="attachment", file_type=None,
                         blob=PDF, filename="file.pdf"):
    data = {"file_category": category,
            "file": (io.BytesIO(blob), filename)}
    if file_type:
        data["file_type"] = file_type
    return client.post(f"/api/contracts/{cid}/files", headers=token, data=data,
                       content_type="multipart/form-data")


# =====================================================================
# Setup: departments, positions, users, template, seal, counterparty
# =====================================================================
print("\n[SETUP] Departments / positions / users / template / seal")
D1 = new_dept("测试一部", "T_D1")
D2 = new_dept("测试二部", "T_D2")
check("test departments created", bool(D1 and D2), f"{D1} {D2}")

POS_UM = new_position("用户管理岗", "P_UM", D1, ["user_manage"])
POS_PM = new_position("岗位管理岗", "P_PM", D1, ["position_manage"])
POS_DM = new_position("部门管理岗", "P_DM", D1, ["department_manage"])
POS_AR = new_position("归档操作岗", "P_AR", D1,
                      ["contract_archive", "contract_terminate"])
check("test positions created", all([POS_UM, POS_PM, POS_DM, POS_AR]),
      f"{POS_UM} {POS_PM} {POS_DM} {POS_AR}")

bizA_id, BIZA, _ = new_user("bizA", "业务甲", "business", D1)
bizB_id, BIZB, _ = new_user("bizB", "业务乙", "business", D1)
bizC_id, BIZC, _ = new_user("bizC", "业务丙", "business", D1,
                            permissions=["!contract_grant"])
viewer_id, VIEWER, _ = new_user("viewer1", "只读员", "viewer", D1)
appr1_id, APPR1, _ = new_user("approver1", "审批甲", "approver", D1)
appr2_id, APPR2, _ = new_user("approver2", "审批乙", "business", D1)
mgr_id, MGR, _ = new_user("mgr_user", "用户管理员", "business", D1, POS_UM)
pmgr_id, PMGR, _ = new_user("pos_mgr", "岗位管理员", "business", D1, POS_PM)
dmgr_id, DMGR, _ = new_user("dept_mgr", "部门管理员", "business", D1, POS_DM)
arch_id, ARCHIVER, _ = new_user("archiver", "归档员", "business", D1, POS_AR)
cpmgr_id, CPMGR, _ = new_user("cp_mgr", "相对方管理员", "business", D1,
                              permissions=["counterparty_manage", "menu_counterparties"])
temp_id, _tmp_tok, _ = new_user("temp_inactive", "待停用审批人", "approver", D1)
check("test users created & logged in",
      all([BIZA, BIZB, BIZC, VIEWER, APPR1, APPR2, MGR, PMGR, DMGR, ARCHIVER, CPMGR]),
      "one or more logins failed")
if temp_id:
    client.post(f"/api/admin/users/{temp_id}/toggle", headers=H, json={})

r = client.put("/api/settings/company", headers=H, json={
    "company_name": "测试甲方公司", "company_credit_code": "91310000MA1FL0XY25",
    "company_address": "测试路1号", "company_legal_person": "法人",
    "company_phone": "021-12345678", "company_email": "a@example.com",
    "company_bank_name": "测试银行", "company_bank_account": "6222000011112222",
})
check("company profile saved", r.status_code == 200, str(r.status_code))

r = client.post("/api/settings/company/seal", headers=H,
                data={"file": (io.BytesIO(PNG), "seal.png")},
                content_type="multipart/form-data")
check("company seal uploaded", r.status_code == 200,
      f"{r.status_code} {jr(r)}")

r = client.post("/api/counterparties", headers=H, json={
    "name": "敏感相对方", "category": "客户", "contact_person": "联系人",
    "contact_phone": "13800001111", "email": "cp@example.com",
    "address": "客户地址", "tax_no": "91310000MA1FL0XY26", "bank_name": "客户银行",
    "bank_account": "6222888899990000",
})
CP_ID = (jr(r).get("data") or {}).get("id")
check("counterparty created with sensitive fields", r.status_code == 200 and bool(CP_ID),
      f"{r.status_code} {jr(r)}")

r = client.post("/api/templates", headers=H, data={
    "name": "授权回归模板", "contract_type": "服务协议",
    "file": (io.BytesIO(build_sample_docx()), "authz.docx",
             "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
}, content_type="multipart/form-data")
TID = (jr(r).get("data") or {}).get("id")
check("active template uploaded", r.status_code in (200, 201) and bool(TID),
      f"{r.status_code} {jr(r)}")


# =====================================================================
# H-3 Company seal download permission + audit
# =====================================================================
print("\n[H-3] Company seal image download")
r = client.get("/api/settings/company/seal", headers=VIEWER)
check("viewer seal download 403", r.status_code == 403, str(r.status_code))
r = client.get("/api/settings/company/seal", headers=BIZA)
check("business seal download 403", r.status_code == 403, str(r.status_code))
r = client.get("/api/settings/company/seal", headers=H)
check("admin seal download 200", r.status_code == 200, str(r.status_code))
r = client.get("/api/admin/logs?action=view_seal", headers=H)
check("seal view audited", (jr(r).get("data") or {}).get("total", 0) >= 1,
      str(jr(r))[:200])


# =====================================================================
# H-1 + M-6 Template render permissions, seal binding, rate limit
# =====================================================================
print("\n[H-1 / M-6] Template endpoints authorization, seal binding, limits")
for label, token in (("viewer", VIEWER), ("approver", APPR1)):
    r = client.get(f"/api/templates/{TID}/fields", headers=token)
    check(f"{label} template fields 403", r.status_code == 403,
          f"{r.status_code} {jr(r)}")
    r = client.post(f"/api/templates/{TID}/render", headers=token, json={})
    check(f"{label} render html 403", r.status_code == 403, str(r.status_code))
    r = client.post(f"/api/templates/{TID}/render/docx", headers=token, json={})
    check(f"{label} render docx 403", r.status_code == 403, str(r.status_code))
    r = client.post(f"/api/templates/{TID}/render/pdf", headers=token,
                    json={"seal": True})
    check(f"{label} render pdf 403", r.status_code == 403, str(r.status_code))
    r = client.post(f"/api/templates/{TID}/print/html", headers=token,
                    json={"kind": "filled", "seal": True})
    check(f"{label} print html 403", r.status_code == 403, str(r.status_code))
    r = client.post(f"/api/templates/{TID}/preview-source/pdf", headers=token, json={})
    check(f"{label} preview source 403", r.status_code == 403, str(r.status_code))
    r = client.get("/api/templates/system-vars", headers=token)
    check(f"{label} system vars 403", r.status_code == 403, str(r.status_code))

r = client.get(f"/api/templates/{TID}/fields", headers=BIZA)
check("business authoring template fields 200", r.status_code == 200, str(r.status_code))

# Business can preview unsealed without contract context; seal=true is ignored.
r = client.post(f"/api/templates/{TID}/render/pdf", headers=BIZA,
                json={"seal": False, "contract": {"title": "无合同上下文"}})
check("business render pdf unsealed 200",
      r.status_code == 200 and r.data[:4] == b"%PDF", str(r.status_code))
r = client.post(f"/api/templates/{TID}/render/pdf", headers=BIZA,
                json={"seal": True, "contract": {"title": "无合同上下文"}})
check("seal without contract_id stays unsealed 200",
      r.status_code == 200 and r.data[:4] == b"%PDF", str(r.status_code))
r = client.post(f"/api/templates/{TID}/render/pdf", headers=BIZA,
                json={"seal": True, "contract_id": 999999})
check("seal with missing contract 404", r.status_code == 404, str(r.status_code))

# Own contract (business authoring) vs another department's contract.
r = create_contract(BIZA, title="盖章预览本人合同", department="测试一部",
                    template_id=TID)
own_cid = (jr(r).get("data") or {}).get("id")
check("business creates templated contract", r.status_code == 200 and bool(own_cid),
      f"{r.status_code} {jr(r)}")
r = create_contract(H, title="他部门带模板合同", department="测试二部",
                    template_id=TID)
other_cid = (jr(r).get("data") or {}).get("id")
check("admin creates other-dept templated contract",
      r.status_code == 200 and bool(other_cid), f"{r.status_code} {jr(r)}")

r = client.post(f"/api/templates/{TID}/render/pdf", headers=BIZA,
                json={"seal": True, "contract_id": own_cid,
                      "contract": {"title": "盖章预览本人合同"}})
check("seal preview bound to own editable contract 200",
      r.status_code == 200 and r.data[:4] == b"%PDF", str(r.status_code))
r = client.post(f"/api/templates/{TID}/render/pdf", headers=BIZA,
                json={"seal": True, "contract_id": other_cid,
                      "contract": {"title": "越权"}})
check("seal preview on non-editable contract 403", r.status_code == 403,
      str(r.status_code))

# Rate limit (configurable threshold for the test).
app.config["TEMPLATE_RENDER_RATE_LIMIT"] = 3
reset_rate_limits()
codes = []
for _ in range(4):
    rr = client.post(f"/api/templates/{TID}/render/pdf", headers=BIZA,
                     json={"seal": False})
    codes.append(rr.status_code)
check("render rate limit triggers 429", codes == [200, 200, 200, 429], str(codes))
app.config["TEMPLATE_RENDER_RATE_LIMIT"] = 60
reset_rate_limits()

# Inactive template: business cannot use, template manager can inspect.
r = client.post(f"/api/templates/{TID}/toggle", headers=H, json={})
check("template disabled", r.status_code == 200, str(r.status_code))
r = client.get(f"/api/templates/{TID}/fields", headers=BIZA)
check("inactive template fields 404 for business", r.status_code == 404,
      str(r.status_code))
r = client.post(f"/api/templates/{TID}/render/pdf", headers=BIZA, json={})
check("inactive template render 404 for business", r.status_code == 404,
      str(r.status_code))
r = client.get(f"/api/templates/{TID}/fields", headers=H)
check("template manager previews inactive template 200", r.status_code == 200,
      str(r.status_code))
r = client.post(f"/api/templates/{TID}/toggle", headers=H, json={})
check("template re-enabled", r.status_code == 200, str(r.status_code))
r = client.post(f"/api/templates/{TID}/preview-source/pdf", headers=H, json={})
check("template preview-source 200 (logs preview_source)", r.status_code == 200,
      str(r.status_code))

r = client.get("/api/admin/logs?action=render_pdf", headers=H)
logs = ((jr(r).get("data") or {}).get("items") or [])
check("template render audited", len(logs) >= 1, str(len(logs)))
check("seal/no-seal decision recorded in audit",
      any("盖章：否" in (item.get("detail") or "") for item in logs)
      and any("盖章：是" in (item.get("detail") or "") for item in logs),
      str([item.get("detail") for item in logs[:3]]))


# =====================================================================
# M-5 URL token rejected, security headers, log redaction
# =====================================================================
print("\n[M-5] Credentials only in Authorization header")
r = client.get(f"/api/meta/bootstrap?token={token_of(BIZA)}")
check("query-string token rejected 401", r.status_code == 401, str(r.status_code))
r = client.get(f"/api/templates/{TID}/download?token={token_of(H)}")
check("query-string token on download rejected 401", r.status_code == 401,
      str(r.status_code))

r = client.get("/api/meta/bootstrap", headers=VIEWER)
headers = {k.lower(): v for k, v in r.headers.items()}
check("X-Content-Type-Options nosniff",
      headers.get("x-content-type-options") == "nosniff", str(headers))
check("Referrer-Policy no-referrer",
      headers.get("referrer-policy") == "no-referrer", str(headers))
check("X-Frame-Options present", bool(headers.get("x-frame-options")), str(headers))
check("Content-Security-Policy present",
      "default-src 'self'" in (headers.get("content-security-policy") or ""),
      str(headers.get("content-security-policy")))

from app.logging_config import redact_tokens  # noqa: E402
redacted = redact_tokens("GET /api/meta/bootstrap?token=SECRET.JWT.VALUE HTTP/1.1")
check("log redaction masks token", "SECRET.JWT.VALUE" not in redacted
      and "token=***" in redacted, redacted)


# =====================================================================
# H-2 Privilege escalation guards (users / positions / departments)
# =====================================================================
print("\n[H-2] User / position / department management escalation guards")
def full_user_payload(row, **overrides):
    payload = {
        "display_name": row["display_name"], "role": row["role"],
        "department_id": row["department_id"], "position_id": row["position_id"],
        "permissions": row.get("permissions") or [],
        "gender": row.get("gender") or "", "email": row.get("email") or "",
        "original_location": row.get("original_location") or "",
    }
    payload.update(overrides)
    return payload

r = client.get(f"/api/admin/users/{mgr_id}", headers=H)
mgr_row = (jr(r).get("data") or {}).get("user") or {}

r = client.post("/api/admin/users", headers=MGR, json={
    "username": "evil_admin", "display_name": "恶意管理员", "password": "Pass@123",
    "role": "admin", "department_id": D1, "permissions": [],
})
check("non-admin cannot create admin role 403", r.status_code == 403,
      f"{r.status_code} {jr(r)}")
r = client.post("/api/admin/users", headers=MGR, json={
    "username": "evil_perm", "display_name": "越权权限", "password": "Pass@123",
    "role": "business", "department_id": D1, "permissions": ["logs_view"],
})
check("non-admin cannot grant unheld permission key 403", r.status_code == 403,
      f"{r.status_code} {jr(r)}")
r = client.post("/api/admin/users", headers=MGR, json={
    "username": "normal_new", "display_name": "普通新用户", "password": "Pass@123",
    "role": "business", "department_id": D1, "permissions": [],
})
check("non-admin can create lower-privilege user 200", r.status_code == 200,
      f"{r.status_code} {jr(r)}")
normal_id = user_id_by_username("normal_new")

r = client.put(f"/api/admin/users/{mgr_id}", headers=MGR, json=full_user_payload(
    mgr_row, role="admin"))
check("non-admin self role escalation 403", r.status_code == 403,
      f"{r.status_code} {jr(r)}")
r = client.put(f"/api/admin/users/{mgr_id}", headers=MGR, json=full_user_payload(
    mgr_row, permissions=["logs_view"]))
check("non-admin self permission change 403", r.status_code == 403,
      f"{r.status_code} {jr(r)}")
r = client.put(f"/api/admin/users/{normal_id}", headers=MGR, json={
    "display_name": "普通新用户改", "role": "business", "department_id": D1,
    "position_id": None, "permissions": [], "gender": "", "email": "",
})
check("non-admin edits lower user 200", r.status_code == 200,
      f"{r.status_code} {jr(r)}")

r = client.post(f"/api/admin/users/{ADMIN_ID}/reset-password", headers=MGR,
                json={"new_password": "Hacked@123"})
check("non-admin reset admin password 403", r.status_code == 403, str(r.status_code))
r = client.post(f"/api/admin/users/{ADMIN_ID}/toggle", headers=MGR, json={})
check("non-admin toggle admin 403", r.status_code == 403, str(r.status_code))

# Position manager cannot edit own position or grant keys it lacks.
r = client.put(f"/api/positions/{POS_PM}", headers=PMGR, json={
    "name": "岗位管理岗", "code": "P_PM", "department_id": D1,
    "description": "尝试自提权", "is_active": True, "sort_order": 0,
    "permissions": ["position_manage", "user_manage"],
})
check("position manager editing own position 403", r.status_code == 403,
      f"{r.status_code} {jr(r)}")
r = client.post("/api/positions", headers=PMGR, json={
    "name": "越权岗位", "code": "P_EVIL", "department_id": D1,
    "permissions": ["logs_view"],
})
check("position manager granting unheld key 403", r.status_code == 403,
      f"{r.status_code} {jr(r)}")
r = client.post(f"/api/positions/{POS_PM}/toggle", headers=PMGR, json={})
check("position manager toggling own position 403", r.status_code == 403,
      str(r.status_code))
r = client.delete(f"/api/positions/{POS_PM}", headers=PMGR)
check("position manager deleting own position 403", r.status_code == 403,
      str(r.status_code))

# Department manager cannot edit own/ancestor rules or grant unheld keys.
r = client.put(f"/api/departments/{D1}", headers=DMGR, json={
    "name": "测试一部", "code": "T_D1", "parent_id": None, "manager_id": None,
    "description": "", "is_active": True, "sort_order": 0,
    "permissions": ["contract_export"],
})
check("department manager editing own dept rules 403", r.status_code == 403,
      f"{r.status_code} {jr(r)}")
r = client.post("/api/departments", headers=DMGR, json={
    "name": "越权部门", "code": "T_EVIL", "is_active": True,
    "permissions": ["user_manage"],
})
check("department manager granting unheld key 403", r.status_code == 403,
      f"{r.status_code} {jr(r)}")
r = client.post(f"/api/departments/{D1}/toggle", headers=DMGR, json={})
check("department manager toggling own dept 403", r.status_code == 403,
      str(r.status_code))

# True admin still unrestricted.
r = client.put(f"/api/positions/{POS_PM}", headers=H, json={
    "name": "岗位管理岗", "code": "P_PM", "department_id": D1,
    "description": "管理员可编辑", "is_active": True, "sort_order": 0,
    "permissions": ["position_manage", "logs_view"],
})
check("admin can edit any position rules 200", r.status_code == 200,
      f"{r.status_code} {jr(r)}")
r = client.put(f"/api/positions/{POS_PM}", headers=H, json={
    "name": "岗位管理岗", "code": "P_PM", "department_id": D1,
    "description": "恢复", "is_active": True, "sort_order": 0,
    "permissions": ["position_manage"],
})
check("admin restores position rules 200", r.status_code == 200, str(r.status_code))


# =====================================================================
# M-10 Department validation on contract create/update/external/signed
# =====================================================================
print("\n[M-10] Contract department server-side validation")
r = create_contract(BIZA, title="跨部门伪造", department="测试二部")
check("business cannot create in another department 422", r.status_code == 422,
      f"{r.status_code} {jr(r)}")
r = create_contract(BIZA, title="不存在部门", department="幽灵部门")
check("nonexistent department rejected 422", r.status_code == 422,
      f"{r.status_code} {jr(r)}")
r = create_contract(BIZA, title="本部门合同", department="测试一部")
c_dept = (jr(r).get("data") or {}).get("id")
check("business creates in own department 200", r.status_code == 200,
      f"{r.status_code} {jr(r)}")
r = create_contract(BIZA, title="空部门默认本部门", department="")
c_dept2 = (jr(r).get("data") or {}).get("id")
r2, det2 = contract_detail(BIZA, c_dept2)
check("empty department defaults to own department",
      r2.status_code == 200 and det2["contract"]["department"] == "测试一部",
      str(det2.get("contract", {}).get("department")))
r = client.put(f"/api/contracts/{c_dept}", headers=BIZA, json={
    "title": "本部门合同改部门", "contract_type": "服务协议",
    "counterparty": "回归测试相对方", "amount": "10000", "currency": "CNY",
    "start_date": "2026-01-01", "signed_date": "2026-01-02",
    "end_date": "2026-12-31", "department": "测试二部",
})
check("business cannot move contract to another department 422",
      r.status_code == 422, f"{r.status_code} {jr(r)}")
r = create_signed(BIZA, title="跨部门已签录入", department="测试二部")
check("business signed entry with foreign department 422", r.status_code == 422,
      f"{r.status_code} {jr(r)}")


# =====================================================================
# M-9 Upload category / file_type whitelist
# =====================================================================
print("\n[M-9] Upload category whitelist")
r = create_contract(BIZA, title="上传类别测试合同", department="测试一部")
c_upload = (jr(r).get("data") or {}).get("id")
r = upload_contract_file(BIZA, c_upload, category="draft")
check("client draft upload rejected 422", r.status_code == 422,
      f"{r.status_code} {jr(r)}")
r = upload_contract_file(BIZA, c_upload, category="attachment")
check("attachment upload 200", r.status_code == 200, f"{r.status_code} {jr(r)}")
r = upload_contract_file(BIZA, c_upload, category="sealed_scan",
                         file_type="evil", blob=JPG, filename="scan.jpg")
check("invalid sealed_scan file_type rejected 422", r.status_code == 422,
      f"{r.status_code} {jr(r)}")
r = upload_contract_file(BIZA, c_upload, category="sealed_scan",
                         file_type="page2", blob=JPG, filename="scan2.jpg")
check("sealed_scan page2 upload 200", r.status_code == 200,
      f"{r.status_code} {jr(r)}")


# =====================================================================
# M-2 Manager grant requires contract_grant permission
# =====================================================================
print("\n[M-2] Contract manager grant permission key")
r = create_contract(BIZC, title="无授权键合同", department="测试一部")
c_nogrant = (jr(r).get("data") or {}).get("id")
check("denied-grant user creates own contract 200", r.status_code == 200,
      f"{r.status_code} {jr(r)}")
r = client.post(f"/api/contracts/{c_nogrant}/managers", headers=BIZC,
                json={"username": "bizB"})
check("owner without contract_grant cannot add manager 403", r.status_code == 403,
      f"{r.status_code} {jr(r)}")
r = create_contract(BIZA, title="管理人授权测试", department="测试一部")
c_mgr = (jr(r).get("data") or {}).get("id")
r = client.post(f"/api/contracts/{c_mgr}/managers", headers=BIZA,
                json={"username": "bizB"})
check("authorized owner adds manager 200", r.status_code == 200,
      f"{r.status_code} {jr(r)}")
r = client.delete(f"/api/contracts/{c_mgr}/managers/{bizB_id}", headers=BIZA)
check("authorized owner removes manager 200", r.status_code == 200,
      f"{r.status_code} {jr(r)}")


# =====================================================================
# M-1 File set-current / delete ownership & visibility recheck
# =====================================================================
print("\n[M-1] File write operations recheck contract management rights")
r = create_contract(BIZA, title="文件所有权测试", department="测试一部")
c_file = (jr(r).get("data") or {}).get("id")
r = client.post(f"/api/contracts/{c_file}/managers", headers=BIZA,
                json={"username": "bizB"})
check("bizB granted manager", r.status_code == 200, f"{r.status_code} {jr(r)}")
r = upload_contract_file(BIZB, c_file, category="sealed_scan",
                         file_type="main", blob=JPG, filename="scan.jpg")
fid_b = (jr(r).get("data") or {}).get("id")
check("manager bizB uploads sealed scan 200", r.status_code == 200 and fid_b,
      f"{r.status_code} {jr(r)}")
r = client.post(f"/api/contracts/{c_file}/files/{fid_b}/set-current",
                headers=BIZB, json={})
check("manager bizB sets current 200", r.status_code == 200,
      f"{r.status_code} {jr(r)}")
r = client.delete(f"/api/contracts/{c_file}/managers/{bizB_id}", headers=BIZA)
check("bizB manager rights revoked", r.status_code == 200, str(r.status_code))
r = client.post(f"/api/contracts/{c_file}/files/{fid_b}/set-current",
                headers=BIZB, json={})
check("revoked uploader set-current 403", r.status_code == 403,
      f"{r.status_code} {jr(r)}")
r = client.delete(f"/api/contracts/{c_file}/files/{fid_b}", headers=BIZB)
check("revoked uploader delete 403", r.status_code == 403,
      f"{r.status_code} {jr(r)}")
r = client.post(f"/api/contracts/{c_file}/files/{fid_b}/set-current",
                headers=BIZA, json={})
check("owner set-current 200", r.status_code == 200, f"{r.status_code} {jr(r)}")
r = upload_contract_file(BIZA, c_file, category="sealed_scan",
                         file_type="main", blob=JPG, filename="scan2.jpg")
fid_b2 = (jr(r).get("data") or {}).get("id")
r = client.delete(f"/api/contracts/{c_file}/files/{fid_b2}", headers=BIZA)
check("owner deletes own contract file 200", r.status_code == 200,
      f"{r.status_code} {jr(r)}")

# Cross-contract file id tampering.
r = create_contract(H, title="他合同文件", department="测试二部")
c_other = (jr(r).get("data") or {}).get("id")
r = upload_contract_file(H, c_other, category="attachment")
fid_other = (jr(r).get("data") or {}).get("id")
r = client.delete(f"/api/contracts/{c_file}/files/{fid_other}", headers=BIZA)
check("cross-contract file delete 404", r.status_code == 404, str(r.status_code))


# =====================================================================
# M-3 Archive / terminate manager checks
# =====================================================================
print("\n[M-3] Archive / terminate require management rights")
r = create_signed(BIZA, title="归档权限测试合同", department="测试一部")
c_arch = (jr(r).get("data") or {}).get("id")
check("business owner creates signed contract", r.status_code == 200 and c_arch,
      f"{r.status_code} {jr(r)}")
r = client.post(f"/api/contracts/{c_arch}/archive", headers=ARCHIVER, json={})
check("archiver (viewer only) cannot archive 403", r.status_code == 403,
      f"{r.status_code} {jr(r)}")
r = client.post(f"/api/contracts/{c_arch}/terminate", headers=ARCHIVER, json={})
check("archiver (viewer only) cannot terminate 403", r.status_code == 403,
      f"{r.status_code} {jr(r)}")
r = create_contract(BIZA, title="终止权限测试合同", department="测试一部")
c_term = (jr(r).get("data") or {}).get("id")
r = client.post(f"/api/contracts/{c_term}/terminate", headers=ARCHIVER,
                json={"reason": "越权终止"})
check("archiver cannot terminate draft 403", r.status_code == 403,
      f"{r.status_code} {jr(r)}")
r = client.post(f"/api/contracts/{c_term}/terminate", headers=H,
                json={"reason": "管理员终止"})
check("admin can terminate 200", r.status_code == 200,
      f"{r.status_code} {jr(r)}")
r = client.post(f"/api/contracts/{c_term}/terminate", headers=H, json={})
check("terminated contract re-terminate 409", r.status_code == 409,
      str(r.status_code))
r = client.post(f"/api/contracts/{c_arch}/archive", headers=H, json={})
check("admin archives signed contract 200", r.status_code == 200,
      f"{r.status_code} {jr(r)}")
r = client.post(f"/api/contracts/{c_arch}/archive", headers=H, json={})
check("archived contract re-archive 409", r.status_code == 409, str(r.status_code))

# Owner with contract_archive key can archive their own signed contract.
r = client.put(f"/api/admin/users/{bizA_id}", headers=H, json={
    "display_name": "业务甲", "role": "business", "department_id": D1,
    "position_id": None, "permissions": ["contract_archive"],
    "gender": "", "email": "",
})
check("admin grants contract_archive to bizA", r.status_code == 200,
      f"{r.status_code} {jr(r)}")
r = create_signed(BIZA, title="本人归档合同", department="测试一部")
c_arch2 = (jr(r).get("data") or {}).get("id")
r = client.post(f"/api/contracts/{c_arch2}/archive", headers=BIZA, json={})
check("owner with contract_archive can archive 200", r.status_code == 200,
      f"{r.status_code} {jr(r)}")

# Archived contract: file writes 409, manager grant 409.
r, det_arch = contract_detail(BIZA, c_arch)
sealed_files = [f for f in det_arch.get("files", [])
                if f.get("file_category") == "sealed_scan"]
arch_fid = sealed_files[0]["id"] if sealed_files else None
r = client.post(f"/api/contracts/{c_arch}/files/{arch_fid}/set-current",
                headers=BIZA, json={})
check("archived contract set-current 409", r.status_code == 409,
      f"{r.status_code} {jr(r)}")
r = client.delete(f"/api/contracts/{c_arch}/files/{arch_fid}", headers=BIZA)
check("archived contract delete file 409", r.status_code == 409,
      f"{r.status_code} {jr(r)}")
r = client.post(f"/api/contracts/{c_arch}/managers", headers=BIZA,
                json={"username": "bizB"})
check("archived contract add manager 409", r.status_code == 409,
      f"{r.status_code} {jr(r)}")


# =====================================================================
# M-4 Approval transfer target validation / visibility
# =====================================================================
print("\n[M-4] Approval transfer restricts target & old approver visibility")
with app.app_context():
    from app.db import get_db
    db = get_db()
    from app.utils import now_str
    if not db.execute(
        "SELECT 1 FROM dict_entry WHERE type_code='contract_type' AND value=?",
        ("授权测试类型",),
    ).fetchone():
        db.execute(
            """INSERT INTO dict_entry (type_code,value,label,sort_order,is_active,created_at,updated_at)
               VALUES ('contract_type',?,?,99,1,?,?)""",
            ("授权测试类型", "授权测试类型", now_str(), now_str()),
        )
        db.commit()

flow_nodes = [{
    "node_name": "审批人审批", "approver_type": "role",
    "approver_role": "approver", "department_id": None,
    "sign_mode": "single", "condition_field": "", "condition_op": "eq",
    "condition_value": "",
}]
r = client.post("/api/flows", headers=H, json={
    "name": "授权测试流程", "contract_type": "授权测试类型",
    "description": "授权回归", "is_active": True, "nodes": flow_nodes,
})
flow_id = (jr(r).get("data") or {}).get("id")
if flow_id:
    client.put(f"/api/flows/{flow_id}", headers=H, json={
        "name": "授权测试流程", "contract_type": "授权测试类型",
        "description": "授权回归", "is_active": True, "nodes": flow_nodes,
    })
check("authz flow created", bool(flow_id), f"{r.status_code} {jr(r)}")

r = client.post("/api/contracts", headers=BIZA, json={
    "title": "转交测试合同", "contract_type": "授权测试类型",
    "counterparty": "回归测试相对方", "amount": "5000", "currency": "CNY",
    "start_date": "2026-01-01", "signed_date": "2026-01-02",
    "end_date": "2026-12-31", "department": "测试一部",
})
c_appr = (jr(r).get("data") or {}).get("id")
check("contract for approval created", r.status_code == 200 and c_appr,
      f"{r.status_code} {jr(r)}")
r = client.post(f"/api/contracts/{c_appr}/submit", headers=BIZA, json={})
check("contract submitted", r.status_code == 200, f"{r.status_code} {jr(r)}")
r = client.get("/api/approvals", headers=APPR1)
appr_data = jr(r).get("data") or {}
todo = next((t for t in appr_data.get("todos", [])
             if t.get("contract_id") == c_appr), None)
check("approver1 sees todo", todo is not None, str(appr_data.get("todos"))[:200])
approver_usernames = {u["username"] for u in appr_data.get("users", [])}
check("transfer candidate list excludes viewer", "viewer1" not in approver_usernames,
      str(approver_usernames))
if todo:
    node_id = todo["id"]
    r = client.post(f"/api/approvals/{node_id}/transfer", headers=APPR1,
                    json={"to_username": "viewer1"})
    check("transfer to viewer (no approve perm) 422", r.status_code == 422,
          f"{r.status_code} {jr(r)}")
    r = client.post(f"/api/approvals/{node_id}/transfer", headers=APPR1,
                    json={"to_username": "temp_inactive"})
    check("transfer to disabled user 422", r.status_code == 422,
          f"{r.status_code} {jr(r)}")
    r = client.post(f"/api/approvals/{node_id}/transfer", headers=APPR1,
                    json={"to_username": "approver2", "comment": "转交审批乙"})
    check("transfer to eligible approver 200", r.status_code == 200,
          f"{r.status_code} {jr(r)}")
    r = client.get(f"/api/contracts/{c_appr}", headers=APPR1)
    check("old transferred approver loses contract visibility 403",
          r.status_code == 403, str(r.status_code))
    r, det_appr = contract_detail(APPR2, c_appr)
    check("new approver can view contract 200", r.status_code == 200, str(r.status_code))
    new_node = next((n for n in det_appr.get("nodes", [])
                     if n.get("result") == "pending"
                     and n.get("approver_id") == appr2_id), None)
    check("new pending node assigned to approver2", new_node is not None,
          str(det_appr.get("nodes"))[:200])
    if new_node:
        r = client.post(f"/api/approvals/{new_node['id']}/approve", headers=APPR2,
                        json={"comment": "转交后通过"})
        check("new approver can approve 200", r.status_code == 200,
              f"{r.status_code} {jr(r)}")
        r, det_appr = contract_detail(H, c_appr)
        check("contract reaches approved after transfer approval",
              det_appr["contract"]["status"] == "approved",
              det_appr["contract"].get("status"))


# =====================================================================
# M-7 Bootstrap / counterparty data minimisation
# =====================================================================
print("\n[M-7] Bootstrap & counterparty least privilege")
SENSITIVE_CP = {"contact_person", "contact_phone", "email", "address",
                "tax_no", "bank_name", "bank_account"}
r = client.get("/api/meta/bootstrap", headers=VIEWER)
vboot = jr(r).get("data") or {}
v_cps = vboot.get("counterparties") or []
check("viewer bootstrap counterparties omit sensitive fields",
      bool(v_cps) and all(not (set(cp) & SENSITIVE_CP) for cp in v_cps),
      str(v_cps[:2]))
check("viewer bootstrap users list empty", vboot.get("users") == [],
      str(vboot.get("users")))
check("viewer bootstrap company omits bank account",
      "company_bank_account" not in (vboot.get("company") or {}),
      str(vboot.get("company")))
check("viewer positions omit permission rules",
      all("permissions" not in p for p in (vboot.get("positions") or [])),
      str((vboot.get("positions") or [])[:1]))
check("viewer departments omit permission rules",
      all("permissions" not in d for d in (vboot.get("departments") or [])),
      str((vboot.get("departments") or [])[:1]))

r = client.get("/api/counterparties", headers=VIEWER)
vcps = (jr(r).get("data") or {}).get("items") or []
check("viewer counterparty list omits sensitive fields",
      bool(vcps) and all(not (set(cp) & SENSITIVE_CP) for cp in vcps),
      str(vcps[:1]))
r = client.get(f"/api/counterparties/{CP_ID}", headers=VIEWER)
check("viewer counterparty detail 403", r.status_code == 403, str(r.status_code))
r = client.get("/api/counterparties/choices", headers=VIEWER)
choices = jr(r).get("data") or []
check("viewer counterparty choices omit sensitive fields",
      all(not (set(cp) & SENSITIVE_CP) for cp in choices), str(choices[:1]))

r = client.get("/api/counterparties", headers=CPMGR)
mcps = (jr(r).get("data") or {}).get("items") or []
check("counterparty manager sees full fields",
      bool(mcps) and all({"bank_account", "tax_no"} <= set(cp) for cp in mcps),
      str(mcps[:1]))
r = client.get(f"/api/counterparties/{CP_ID}", headers=CPMGR)
check("counterparty manager detail 200", r.status_code == 200, str(r.status_code))

r = client.get("/api/meta/bootstrap", headers=H)
aboot = jr(r).get("data") or {}
acps = aboot.get("counterparties") or []
check("admin bootstrap still has counterparty bank fields",
      bool(acps) and all("bank_account" in cp for cp in acps), str(acps[:1]))
check("admin bootstrap has full company profile",
      bool((aboot.get("company") or {}).get("company_bank_account")),
      str(aboot.get("company")))


# =====================================================================
# M-8 Contract detail DTO filtering & renewal visibility
# =====================================================================
print("\n[M-8] Contract detail filters invisible renewals & internal file fields")
r = create_signed(H, title="续签链源头合同A", department="测试二部")
cid_a = (jr(r).get("data") or {}).get("id")
r = create_contract(H, title="续签链中间合同B", department="测试一部",
                    extra={"renewed_from_id": cid_a})
cid_b = (jr(r).get("data") or {}).get("id")
check("renewal chain A->B created", bool(cid_a and cid_b),
      f"{r.status_code} {jr(r)}")
with app.app_context():
    from app.db import get_db
    db = get_db()
    db.execute("UPDATE contract SET status='signed' WHERE id=?", (cid_b,))
    db.commit()
r = create_contract(H, title="续签链下级合同C", department="测试二部",
                    extra={"renewed_from_id": cid_b})
cid_c = (jr(r).get("data") or {}).get("id")
check("renewal chain B->C created", bool(cid_c), f"{r.status_code} {jr(r)}")
r = upload_contract_file(H, cid_b, category="attachment")
fid_b_detail = (jr(r).get("data") or {}).get("id")
check("attachment uploaded to B", r.status_code == 200 and fid_b_detail,
      f"{r.status_code} {jr(r)}")

r, det_biz = contract_detail(BIZA, cid_b)
check("same-dept business can view B", r.status_code == 200, str(r.status_code))
check("B detail hides invisible source A", det_biz.get("renewed_from") is None,
      str(det_biz.get("renewed_from")))
check("B detail hides invisible renewal C",
      all(item.get("id") != cid_c for item in det_biz.get("renewals", [])),
      str(det_biz.get("renewals")))
bfiles = det_biz.get("files") or []
check("B detail files carry no stored_path/file_hash",
      bool(bfiles) and all("stored_path" not in f and "file_hash" not in f
                           for f in bfiles),
      str(bfiles[:1]))
r, det_admin = contract_detail(H, cid_b)
check("admin still sees source A", (det_admin.get("renewed_from") or {}).get("id") == cid_a,
      str(det_admin.get("renewed_from")))
check("admin still sees renewal C",
      any(item.get("id") == cid_c for item in det_admin.get("renewals", [])),
      str(det_admin.get("renewals")))


# =====================================================================
# L-1 Stored path traversal defense
# =====================================================================
print("\n[L-1] Stored path realpath containment")
with app.app_context():
    from app.db import get_db
    db = get_db()
    db.execute("UPDATE contract_file SET stored_path='../config.py' WHERE id=?",
               (fid_b_detail,))
    db.commit()
r = client.get(f"/api/contracts/{cid_b}/files/{fid_b_detail}", headers=H)
check("tampered stored_path download 404 (no traversal)", r.status_code == 404,
      f"{r.status_code} {r.data[:80]!r}")
r = client.get(f"/api/contracts/{cid_b}/body-versions", headers=H)
check("body versions response has no stored_path",
      all("stored_path" not in item for item in
          ((jr(r).get("data") or {}).get("items") or [])), str(jr(r))[:200])


# =====================================================================
# L-3 / L-4 Audit coverage & permission query scope
# =====================================================================
print("\n[L-3 / L-4] Audit trails & permission preview scope")
r = client.get(f"/api/contracts/{own_cid}/body-versions", headers=BIZA)
bv_items = (jr(r).get("data") or {}).get("items") or []
r = client.get(f"/api/contracts/{own_cid}/body-versions/{bv_items[0]['id']}/view",
               headers=BIZA) if bv_items else None
check("body version inline view 200", r is not None and r.status_code == 200,
      str(r.status_code if r else "no body version"))
for action in ("view", "preview_source", "view_seal", "render_pdf"):
    r = client.get(f"/api/admin/logs?action={action}", headers=H)
    total = (jr(r).get("data") or {}).get("total", 0)
    check(f"audit log has {action}", total >= 1, str(total))

r = client.get(f"/api/admin/users/{ADMIN_ID}/permissions", headers=PMGR)
check("position manager cannot query permissions 403", r.status_code == 403,
      str(r.status_code))
r = client.post("/api/admin/permissions/preview", headers=PMGR,
                json={"role": "business"})
check("position manager cannot use permission preview 403", r.status_code == 403,
      str(r.status_code))
r = client.get(f"/api/admin/users/{ADMIN_ID}/permissions", headers=MGR)
check("user manager can query permissions 200", r.status_code == 200,
      str(r.status_code))
r = client.post("/api/admin/permissions/preview", headers=MGR,
                json={"role": "business"})
check("user manager can preview permissions 200", r.status_code == 200,
      str(r.status_code))

print("\n" + "=" * 72)
print(f"RESULT: {len(PASS)} passed, {len(FAIL)} failed")
for name, detail in FAIL:
    print(f"  FAILED: {name} :: {str(detail)[:300]}")
print("=" * 72)

shutil.rmtree(TMP, ignore_errors=True)
raise SystemExit(1 if FAIL else 0)
