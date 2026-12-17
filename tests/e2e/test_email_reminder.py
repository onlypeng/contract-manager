"""End-to-end verification of e-mail reminders via a local SMTP capture server.

Run:  python tests/e2e/test_email_reminder.py
Creates its own isolated DB; never touches data/app.db. No external services.
"""
import os
import shutil
import socketserver
import tempfile
import threading
from datetime import date, timedelta

TMP = tempfile.mkdtemp(prefix="cm-email-")
os.environ["DATABASE_PATH"] = os.path.join(TMP, "test.db")
os.environ["UPLOAD_FOLDER"] = os.path.join(TMP, "uploads")
os.environ["SCHEDULER_ENABLED"] = "0"
os.environ["SEED_AUTO"] = "1"
os.environ["ADMIN_PASSWORD"] = "Admin@123"

import sys  # noqa: E402
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))  # noqa: E402

from app import create_app  # noqa: E402
from app.reminders import maybe_send_email, run_all_scans  # noqa: E402

PASS, FAIL = [], []


def check(name, cond, detail=""):
    if cond:
        PASS.append(name)
        print(f"  [PASS] {name}")
    else:
        FAIL.append((name, detail))
        print(f"  [FAIL] {name} :: {detail}")


print("=" * 70)
print("CONTRACT MANAGER — E-MAIL REMINDER E2E TEST")
print("=" * 70)

# ---- Minimal SMTP capture server -----------------------------------------
captured = []


class SMTPHandler(socketserver.StreamRequestHandler):
    def handle(self):
        self.wfile.write(b"220 localhost test-smtp\r\n")
        data_mode = False
        lines = []
        while True:
            raw = self.rfile.readline()
            if not raw:
                break
            line = raw.decode("utf-8", "replace").rstrip("\r\n")
            if data_mode:
                if line == ".":
                    captured.append("\n".join(lines))
                    data_mode = False
                    self.wfile.write(b"250 queued\r\n")
                else:
                    lines.append(line)
                continue
            cmd = line.split(" ", 1)[0].upper()
            if cmd in ("EHLO", "HELO"):
                self.wfile.write(b"250-localhost\r\n250 OK\r\n")
            elif cmd == "MAIL":
                self.wfile.write(b"250 OK\r\n")
            elif cmd == "RCPT":
                self.wfile.write(b"250 OK\r\n")
            elif cmd == "DATA":
                data_mode = True
                self.wfile.write(b"354 end with .\r\n")
            elif cmd == "QUIT":
                self.wfile.write(b"221 bye\r\n")
                break
            else:
                self.wfile.write(b"250 OK\r\n")


class ReuseServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


server = ReuseServer(("127.0.0.1", 0), SMTPHandler)
port = server.server_address[1]
threading.Thread(target=server.serve_forever, daemon=True).start()

app = create_app()
app.config["TESTING"] = True

with app.app_context():
    from app.db import get_db
    db = get_db()
    # A contract expiring in 7 days -> scan_due_contracts creates a due_7 reminder.
    target = (date.today() + timedelta(days=7)).isoformat()
    db.execute(
        """INSERT INTO contract (contract_no,title,contract_type,counterparty,amount,currency,
               start_date,signed_date,end_date,owner_id,status,created_at,updated_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        ("E2E-EMAIL-001", "邮件提醒测试合同", "服务协议", "测试相对方", 1000, "CNY",
         date.today().isoformat(), date.today().isoformat(), target, 1,
         "approved", "2026-01-01 00:00:00", "2026-01-01 00:00:00"),
    )
    db.commit()

    # Configure SMTP to point at the capture server (fresh DB has no settings row).
    db.execute(
        """INSERT INTO app_settings (id, smtp_enabled, smtp_host, smtp_port,
               smtp_user, smtp_password, smtp_from, reminder_recipients, use_tls)
           VALUES (1, 1, ?, ?, '', '', 'cm@example.com', 'ops@example.com', 0)
           ON CONFLICT(id) DO UPDATE SET
               smtp_enabled=1, smtp_host=excluded.smtp_host, smtp_port=excluded.smtp_port,
               smtp_from='cm@example.com', reminder_recipients='ops@example.com', use_tls=0""",
        ("127.0.0.1", port),
    )
    db.commit()

    run_all_scans()
    pending = db.execute("SELECT COUNT(*) AS c FROM reminder WHERE status='pending'").fetchone()["c"]
    check("reminder rows generated", pending >= 1, str(pending))

    maybe_send_email(app)
    sent = db.execute("SELECT COUNT(*) AS c FROM reminder WHERE status='sent'").fetchone()["c"]
    check("reminders marked sent", sent >= 1, str(sent))

check("SMTP message captured", len(captured) >= 1, str(len(captured)))
if captured:
    from email import message_from_string
    parsed = message_from_string(captured[0])
    subject = str(parsed.get("Subject", ""))
    # Headers use RFC2047 encoded-words; decode via the policy helper.
    from email.header import decode_header, make_header
    subject = str(make_header(decode_header(subject)))
    payload = parsed.get_payload(decode=True).decode("utf-8", "replace")
    check("digest subject present", "合同到期与盖章件提醒" in subject, subject)
    check("contract referenced in body", "E2E-EMAIL-001" in payload, payload[:300])

server.shutdown()
server.server_close()

print("\n" + "=" * 70)
print(f"RESULT: {len(PASS)} passed, {len(FAIL)} failed")
print("=" * 70)
for name, detail in FAIL:
    print(f"  FAILED: {name} :: {detail}")

shutil.rmtree(TMP, ignore_errors=True)
raise SystemExit(1 if FAIL else 0)
