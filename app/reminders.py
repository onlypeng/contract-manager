"""Daily expiry / sealed-scan reminder scan and optional e-mail delivery."""
import smtplib
from datetime import date, timedelta
from email.message import EmailMessage

from apscheduler.schedulers.background import BackgroundScheduler

from .db import get_db
from .utils import now_str

_scheduler = None

# Defaults used only when a fresh database has no saved settings yet. They can
# be overridden by environment variables (legacy deployments); once the admin
# saves settings in the UI the database is the single source of truth.
EMAIL_DEFAULTS = {
    "smtp_enabled": False,
    "smtp_host": "",
    "smtp_port": 25,
    "smtp_user": "",
    "smtp_password": "",
    "smtp_from": "contracts@example.com",
    "reminder_recipients": "",
    "use_tls": False,
}


def get_email_settings(app):
    """Return SMTP settings from app_settings, falling back to env config.

    The fallback keeps existing installations working before the admin has
    visited the new settings page. No write happens here — saving is explicit.
    """
    row = get_db().execute("SELECT * FROM app_settings WHERE id = 1").fetchone()
    cfg = app.config
    if row is None:
        settings = dict(EMAIL_DEFAULTS)
        settings.update(
            smtp_enabled=bool(cfg.get("SMTP_ENABLED", False)),
            smtp_host=cfg.get("SMTP_HOST", ""),
            smtp_port=int(cfg.get("SMTP_PORT", 25) or 25),
            smtp_user=cfg.get("SMTP_USER", ""),
            smtp_password=cfg.get("SMTP_PASSWORD", ""),
            smtp_from=cfg.get("SMTP_FROM", "contracts@example.com"),
            reminder_recipients=cfg.get("REMINDER_RECIPIENTS", ""),
        )
        return settings
    return {
        "smtp_enabled": bool(row["smtp_enabled"]),
        "smtp_host": row["smtp_host"] or "",
        "smtp_port": int(row["smtp_port"] or 25),
        "smtp_user": row["smtp_user"] or "",
        "smtp_password": row["smtp_password"] or "",
        "smtp_from": row["smtp_from"] or "contracts@example.com",
        "reminder_recipients": row["reminder_recipients"] or "",
        "use_tls": bool(row["use_tls"]),
        "updated_at": row["updated_at"],
        "updated_by": row["updated_by"],
    }


def parse_recipients(value):
    """Split a comma/semicolon/newline separated recipient string."""
    for sep in (",", ";", "\n"):
        value = value.replace(sep, " ")
    return [item for item in value.split() if item]


def send_email(app, settings, subject, body, recipients=None):
    """Send one plain-text e-mail. Returns (ok, message).

    Port 465 uses implicit SSL; otherwise STARTTLS is applied when use_tls is
    enabled. Authentication is attempted only when a username is configured.
    """
    recipients = recipients if recipients is not None else parse_recipients(
        settings.get("reminder_recipients", "")
    )
    if not recipients:
        return False, "未配置收件人"
    if not settings.get("smtp_host"):
        return False, "未配置 SMTP 服务器地址"

    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = settings.get("smtp_from") or "contracts@example.com"
    message["To"] = ", ".join(recipients)
    message.set_content(body)

    host = settings["smtp_host"]
    port = int(settings.get("smtp_port") or 25)
    try:
        if port == 465:
            smtp = smtplib.SMTP_SSL(host, port, timeout=10)
        else:
            smtp = smtplib.SMTP(host, port, timeout=10)
        with smtp:
            if settings.get("use_tls") and port != 465:
                smtp.starttls()
            if settings.get("smtp_user"):
                smtp.login(
                    settings["smtp_user"], settings.get("smtp_password", "")
                )
            smtp.send_message(message)
        return True, "已发送"
    except Exception as exc:
        app.logger.exception("Failed to send e-mail")
        return False, f"发送失败：{exc}"


def scan_due_contracts():
    """Insert due_30 / due_7 / due_1 reminders (idempotent per day).

    A range query instead of an exact-date match means a contract is still
    picked up if the scheduler was down on the exact 30/7/1-day mark: the next
    scan sees it inside the remaining window and records the reminder then.
    """
    db = get_db()
    today = date.today()
    today_iso = today.isoformat()
    for days in (30, 7, 1):
        target = (today + timedelta(days=days)).isoformat()
        contracts = db.execute(
            """SELECT id FROM contract
                WHERE end_date IS NOT NULL
                  AND end_date >= ? AND end_date <= ?
                  AND status NOT IN ('archived', 'terminated')""",
            (today_iso, target),
        ).fetchall()
        for contract in contracts:
            exists = db.execute(
                """SELECT 1 FROM reminder
                    WHERE contract_id = ? AND reminder_type = ?
                      AND date(remind_at) = date(?)""",
                (contract["id"], f"due_{days}", target),
            ).fetchone()
            if not exists:
                db.execute(
                    """INSERT INTO reminder
                         (contract_id, reminder_type, remind_at, status, created_at)
                       VALUES (?, ?, ?, 'pending', ?)""",
                    (contract["id"], f"due_{days}", target, now_str()),
                )
    db.commit()


def scan_pending_sealed_scan():
    """Flag approved contracts that still have no current sealed scan."""
    db = get_db()
    today = date.today().isoformat()
    contracts = db.execute(
        """SELECT c.id FROM contract c
            WHERE c.status = 'approved'
              AND NOT EXISTS (
                SELECT 1 FROM contract_file f
                 WHERE f.contract_id = c.id
                   AND f.file_category = 'sealed_scan'
                   AND f.is_current = 1
                   AND f.deleted_at IS NULL)"""
    ).fetchall()
    for contract in contracts:
        exists = db.execute(
            """SELECT 1 FROM reminder
                WHERE contract_id = ? AND reminder_type = 'pending_sealed_scan'
                  AND date(remind_at) = date(?)""",
            (contract["id"], today),
        ).fetchone()
        if not exists:
            db.execute(
                """INSERT INTO reminder
                     (contract_id, reminder_type, remind_at, status, created_at)
                   VALUES (?, 'pending_sealed_scan', ?, 'pending', ?)""",
                (contract["id"], now_str(), now_str()),
            )
    db.commit()


def run_all_scans():
    scan_due_contracts()
    scan_pending_sealed_scan()


def maybe_send_email(app):
    """Send one digest of pending reminders when SMTP is configured."""
    settings = get_email_settings(app)
    if not settings["smtp_enabled"]:
        return
    recipients = parse_recipients(settings["reminder_recipients"])
    if not recipients:
        return

    db = get_db()
    # Only today's newly generated reminders are digested. Sending every
    # historical 'pending' row would resend the same backlog on every run.
    today = date.today().isoformat()
    pending = db.execute(
        """SELECT r.id, r.reminder_type, r.remind_at, c.id AS contract_id,
                  c.contract_no, c.title
             FROM reminder r JOIN contract c ON r.contract_id = c.id
            WHERE r.status = 'pending' AND date(r.created_at) = date(?)
            ORDER BY r.remind_at LIMIT 200""",
        (today,),
    ).fetchall()
    if not pending:
        return

    from .contracts import contract_tag_map
    tag_map = contract_tag_map(db, [row["contract_id"] for row in pending])

    labels = {
        "due_30": "30 天后到期",
        "due_7": "7 天后到期",
        "due_1": "明天到期",
        "pending_sealed_scan": "待上传盖章件",
    }
    lines = []
    for row in pending:
        tag_labels = [
            entry["label"] for entry in tag_map.get(row["contract_id"], [])
        ]
        tag_text = f"  标签：{'、'.join(tag_labels)}" if tag_labels else ""
        lines.append(
            f"{row['contract_no']}  {row['title']}  "
            f"[{labels.get(row['reminder_type'], row['reminder_type'])}]  "
            f"{row['remind_at']}{tag_text}"
        )
    ok, _ = send_email(
        app,
        settings,
        "合同到期与盖章件提醒",
        "以下合同需要关注：\n\n" + "\n".join(lines),
        recipients,
    )
    if ok:
        placeholders = ",".join("?" for _ in pending)
        db.execute(
            f"UPDATE reminder SET status = 'sent' WHERE id IN ({placeholders})",
            [row["id"] for row in pending],
        )
        db.commit()


def init_scheduler(app):
    """Start the in-process scheduler and run one immediate scan."""
    global _scheduler
    if _scheduler is not None and _scheduler.running:
        return

    def job():
        with app.app_context():
            try:
                run_all_scans()
                maybe_send_email(app)
            except Exception:
                app.logger.exception("Daily reminder scan failed")

    scheduler = BackgroundScheduler(timezone="Asia/Shanghai")
    scheduler.add_job(
        job,
        trigger="cron",
        hour=app.config.get("DAILY_SCAN_HOUR", 9),
        minute=app.config.get("DAILY_SCAN_MINUTE", 0),
        id="daily_contract_reminder",
        replace_existing=True,
    )
    try:
        from .upgrader import init_upgrade_job

        init_upgrade_job(app, scheduler)
    except Exception:
        app.logger.exception("Could not register auto-upgrade job")
    scheduler.start()
    _scheduler = scheduler

    # Also scan once at start-up so a fresh deployment has reminders at once.
    with app.app_context():
        try:
            run_all_scans()
        except Exception:
            app.logger.exception("Initial reminder scan failed")
