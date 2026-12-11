"""In-app notifications and delivery helpers.

The approval workflow can produce a notification for a set of recipients
selected at approval time. Recipients may be internal users (an in-app
notification is always created) and/or arbitrary e-mail addresses (delivered
through the configured SMTP settings when available).
"""
import json
import re

from flask import current_app

from .db import get_db
from .utils import log_action, now_str

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _json_list(value):
    """Decode a JSON list column, tolerating legacy/blank values."""
    if not value:
        return []
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError):
        return []
    return parsed if isinstance(parsed, list) else []


def normalize_emails(values):
    """Return unique, syntactically valid e-mail addresses from ``values``."""
    if isinstance(values, str):
        values = re.split(r"[,;\s]+", values)
    if not isinstance(values, (list, tuple, set)):
        return []
    result, seen = [], set()
    for item in values:
        candidate = str(item or "").strip()
        if not candidate or candidate in seen:
            continue
        if not EMAIL_RE.match(candidate):
            continue
        seen.add(candidate)
        result.append(candidate)
    return result


def resolve_recipient_ids(db, values):
    """Return active user rows for a list of recipient ids (order preserved)."""
    rows = []
    seen = set()
    for item in values or []:
        try:
            user_id = int(item)
        except (TypeError, ValueError):
            continue
        if user_id in seen:
            continue
        seen.add(user_id)
        user = db.execute(
            "SELECT id, username, display_name, email FROM user "
            "WHERE id = ? AND is_active = 1",
            (user_id,),
        ).fetchone()
        if user is not None:
            rows.append(user)
    return rows


def prepare_recipients(db, raw_user_ids, raw_emails):
    """Build the recipient payload for a completed approval.

    Returns a dict with ``users`` (sqlite rows), ``emails`` (external
    addresses), ``user_ids`` and ``emails_all`` (users with an e-mail address
    plus explicit external addresses).
    """
    users = resolve_recipient_ids(db, raw_user_ids)
    user_ids = [row["id"] for row in users]
    user_emails = [
        row["email"].strip() for row in users
        if row["email"] and row["email"].strip()
    ]
    external = normalize_emails(raw_emails)
    all_emails = list(dict.fromkeys(user_emails + external))
    return {
        "users": users,
        "emails": external,
        "user_ids": user_ids,
        "emails_all": all_emails,
    }


def save_recipient_selection(db, instance_id, user_ids, emails, message=""):
    """Store the approver's selection on the instance for the audit trail."""
    db.execute(
        """UPDATE approval_instance
              SET notify_user_ids = ?, notify_emails = ?, notify_message = ?
            WHERE id = ?""",
        (
            json.dumps(user_ids, ensure_ascii=False),
            json.dumps(emails, ensure_ascii=False),
            (message or "").strip() or None,
            instance_id,
        ),
    )
    db.commit()


def read_recipient_selection(instance):
    """Return (user_ids, emails, message) from an approval_instance row."""
    if instance is None:
        return [], [], ""
    return (
        _json_list(instance["notify_user_ids"] if "notify_user_ids" in instance.keys() else None),
        _json_list(instance["notify_emails"] if "notify_emails" in instance.keys() else None),
        (instance["notify_message"] if "notify_message" in instance.keys() else None) or "",
    )


def create_in_app_notifications(db, users, contract, instance_id, message=""):
    """Create one unread notification per selected internal recipient."""
    now = now_str()
    title = f"合同审批完成：{contract['title']}"
    body_parts = [
        f"合同编号：{contract['contract_no']}",
        f"相对方：{contract['counterparty']}",
        "审批流程已全部通过，合同状态更新为「已通过」。",
    ]
    if message:
        body_parts.append(f"审批人留言：{message}")
    body = "\n".join(body_parts)
    link = f"/contracts/{contract['id']}"
    created = 0
    for user in users:
        db.execute(
            """INSERT INTO notification
                 (user_id, contract_id, instance_id, notify_type,
                  title, body, link, is_read, created_at)
               VALUES (?, ?, ?, 'approval_completed', ?, ?, ?, 0, ?)""",
            (user["id"], contract["id"], instance_id, title, body, link, now),
        )
        created += 1
    return created


def send_approval_email(app, contract, recipients, message=""):
    """Send the completion notice via SMTP. Returns (ok, detail)."""
    from .reminders import get_email_settings, send_email

    settings = get_email_settings(app)
    if not settings.get("smtp_enabled"):
        return False, "未启用邮件通知"
    if not recipients:
        return False, "无可用邮箱"

    type_label = contract["contract_type"] or "-"
    subject = f"【合同审批完成】{contract['contract_no']} {contract['title']}"
    lines = [
        f"合同编号：{contract['contract_no']}",
        f"合同名称：{contract['title']}",
        f"合同类型：{type_label}",
        f"相对方：{contract['counterparty']}",
        "审批结果：全部节点已通过，合同状态为「已通过」。",
    ]
    if message:
        lines.append(f"审批人留言：{message}")
    lines.append("")
    lines.append("请登录合同管理系统查看详情。")
    return send_email(app, settings, subject, "\n".join(lines), recipients)


def notify_approval_completed(app, contract, instance_id, recipients, message=""):
    """Deliver a completion notice to selected recipients.

    Internal users always receive an in-app notification. E-mail delivery is
    best-effort: SMTP failures are recorded in the result but never abort the
    approval transaction.
    """
    db = get_db()
    users = recipients["users"]
    emails = recipients["emails_all"]
    created = create_in_app_notifications(
        db, users, contract, instance_id, message
    )
    email_ok, email_detail = send_approval_email(
        app, contract, emails, message
    )
    db.commit()
    log_action(
        "contract", "notify", object_id=contract["id"],
        contract_id=contract["id"],
        detail=(
            f"审批完成通知：站内 {created} 人"
            f"（{', '.join(u['display_name'] for u in users) or '无'}）；"
            f"邮件 {len(emails)} 个地址，{email_detail}"
        ),
    )
    return {
        "in_app_count": created,
        "email_count": len(emails) if email_ok else 0,
        "email_sent": bool(email_ok),
        "email_detail": email_detail,
        "recipients": [u["display_name"] for u in users],
    }


def notify_count(db, user_id):
    return db.execute(
        "SELECT COUNT(*) AS c FROM notification WHERE user_id = ? AND is_read = 0",
        (user_id,),
    ).fetchone()["c"]
