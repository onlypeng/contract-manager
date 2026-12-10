"""Daily expiry / sealed-scan reminder scan and optional e-mail delivery."""
import smtplib
from datetime import date, datetime, timedelta
from email.message import EmailMessage

from apscheduler.schedulers.background import BackgroundScheduler

from .db import get_db
from .utils import now_str

_scheduler = None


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
    if not app.config.get("SMTP_ENABLED"):
        return
    recipients = [
        item.strip()
        for item in app.config.get("REMINDER_RECIPIENTS", "").split(",")
        if item.strip()
    ]
    if not recipients:
        return

    db = get_db()
    # Only today's newly generated reminders are digested. Sending every
    # historical 'pending' row would resend the same backlog on every run.
    today = date.today().isoformat()
    pending = db.execute(
        """SELECT r.id, r.reminder_type, r.remind_at, c.contract_no, c.title
             FROM reminder r JOIN contract c ON r.contract_id = c.id
            WHERE r.status = 'pending' AND date(r.created_at) = date(?)
            ORDER BY r.remind_at LIMIT 200""",
        (today,),
    ).fetchall()
    if not pending:
        return

    labels = {
        "due_30": "30 天后到期",
        "due_7": "7 天后到期",
        "due_1": "明天到期",
        "pending_sealed_scan": "待上传盖章件",
    }
    lines = [
        f"{row['contract_no']}  {row['title']}  "
        f"[{labels.get(row['reminder_type'], row['reminder_type'])}]  {row['remind_at']}"
        for row in pending
    ]
    message = EmailMessage()
    message["Subject"] = "合同到期与盖章件提醒"
    message["From"] = app.config.get("SMTP_FROM", "contracts@example.com")
    message["To"] = ", ".join(recipients)
    message.set_content("以下合同需要关注：\n\n" + "\n".join(lines))

    try:
        with smtplib.SMTP(
            app.config.get("SMTP_HOST", ""),
            app.config.get("SMTP_PORT", 25),
            timeout=10,
        ) as smtp:
            if app.config.get("SMTP_USER"):
                smtp.login(
                    app.config["SMTP_USER"], app.config.get("SMTP_PASSWORD", "")
                )
            smtp.send_message(message)
        placeholders = ",".join("?" for _ in pending)
        db.execute(
            f"UPDATE reminder SET status = 'sent' WHERE id IN ({placeholders})",
            [row["id"] for row in pending],
        )
        db.commit()
    except Exception:
        app.logger.exception("Failed to send reminder e-mail")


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
    scheduler.start()
    _scheduler = scheduler

    # Also scan once at start-up so a fresh deployment has reminders at once.
    with app.app_context():
        try:
            run_all_scans()
        except Exception:
            app.logger.exception("Initial reminder scan failed")
