"""Parity check: Python and browser validators must agree on the same inputs.

Runs ``web/src/validators.js`` through Node (native ESM, no bundler needed)
and compares ``fieldErrors`` with ``app.validators.validate_fields``.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from app import validators as v  # noqa: E402

JS_PATH = ROOT / "web" / "src" / "validators.js"

SAMPLES = [
    {"payload": {"contact_phone": "13800138000", "email": "a@b.com",
                 "tax_no": "123456789012345678", "bank_account": "6222021234567890123"}},
    {"payload": {"contact_phone": "12345", "email": "bad@@x", "tax_no": "XYZ",
                 "bank_account": "abc"}},
    {"payload": {"reminder_recipients": "a@b.com; c@d.com"}},
    {"payload": {"reminder_recipients": "a@b.com;oops"}},
    {"payload": {"notify_emails": ["a@b.com", "bad@"]}, "labels": {"notify_emails": "外部通知邮箱"}},
    {"payload": {"notify_emails": ["a@b.com", "c@d.com"]}},
    {"payload": {"amount": "100.50", "amount_delta": "-3.50", "code": "T_1",
                 "sort_order": "3", "due_date": "2026-12-31"}},
    {"payload": {"amount": "1e3", "amount_delta": "0.001", "code": "bad code!",
                 "sort_order": "-1", "due_date": "2026-02-30"}},
    {"payload": {"smtp_port": "25", "smtp_host": "smtp.qq.com",
                 "smtp_from": "a@b.com", "proxy": "http://127.0.0.1:8080"}},
    {"payload": {"smtp_port": "99999", "smtp_host": "bad host!",
                 "smtp_from": "nope", "proxy": "ftp://x"}},
    {"payload": {"username": "only_peng", "password": "Pass@123",
                 "new_password": "short", "to_username": "a b"}},
    {"payload": {"github_proxy": "https://ghproxy.net/", "paid_date": "2026-01-02"}},
    {"payload": {"title": "x" * 201, "name": "部门", "remark": "ok"},
     "labels": {"title": "合同标题"}},
    {"payload": {"name": "x" * 51}, "labels": {"name": "标签名称"}, "limits": {"name": 50}},
    {"payload": {"name": "x" * 51}, "labels": {"name": "相对方名称"}},
    {"payload": {"comment": "\x01", "notify_message": "ok"}},
    {"payload": {"keyword": "x" * 201, "date_from": "2026-01-01", "date_to": "2026-12-31"}},
]

py_results = [
    v.validate_fields(s["payload"], labels=s.get("labels"), limits=s.get("limits"))
    for s in SAMPLES
]

script = f"""
import {{ fieldErrors }} from {json.dumps(JS_PATH.as_uri())};
const samples = {json.dumps(SAMPLES)};
console.log(JSON.stringify(samples.map(s => fieldErrors(s.payload, s.labels || {{}}, s.limits || {{}}))));
"""
proc = subprocess.run(
    ["node", "--input-type=module", "-e", script],
    capture_output=True, text=True, timeout=60,
)
if proc.returncode != 0:
    print("node failed:", proc.stderr.strip())
    sys.exit(1)
js_results = json.loads(proc.stdout.strip().splitlines()[-1])

failures = [
    (i, SAMPLES[i]["payload"], py, js)
    for i, (py, js) in enumerate(zip(py_results, js_results))
    if py != js
]
print("=" * 72)
print(f"validator parity: {len(SAMPLES) - len(failures)}/{len(SAMPLES)} samples agree")
print("=" * 72)
if failures:
    for idx, payload, py, js in failures:
        print(f"  sample #{idx}: {str(payload)[:160]}")
        print(f"    python: {py}")
        print(f"    node  : {js}")
    sys.exit(1)
