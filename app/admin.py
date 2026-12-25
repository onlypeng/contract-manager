"""Administration: users, roles, e-mail settings and the operation audit log."""

from .db import get_db
from .permissions import current_user
from .utils import now_str



PER_PAGE = 50


def _settings_from_form(form, previous):
    """Build a settings dict from the submitted form.

    The password field is intentionally write-only: a blank value means
    "keep the stored password", so it never leaks back into the page.
    """
    password = form.get("smtp_password", "").strip()
    if not password:
        password = previous.get("smtp_password", "")
    try:
        port = int(form.get("smtp_port", "25").strip() or 25)
    except ValueError:
        port = 25
    return {
        "smtp_enabled": 1 if form.get("smtp_enabled") else 0,
        "smtp_host": form.get("smtp_host", "").strip(),
        "smtp_port": port,
        "smtp_user": form.get("smtp_user", "").strip(),
        "smtp_password": password,
        "smtp_from": form.get("smtp_from", "").strip(),
        "reminder_recipients": form.get("reminder_recipients", "").strip(),
        "use_tls": 1 if form.get("use_tls") else 0,
    }


def _save_settings(values):
    db = get_db()
    db.execute(
        """INSERT INTO app_settings
             (id, smtp_enabled, smtp_host, smtp_port, smtp_user, smtp_password,
              smtp_from, reminder_recipients, use_tls, updated_at, updated_by)
           VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(id) DO UPDATE SET
             smtp_enabled = excluded.smtp_enabled,
             smtp_host = excluded.smtp_host,
             smtp_port = excluded.smtp_port,
             smtp_user = excluded.smtp_user,
             smtp_password = excluded.smtp_password,
             smtp_from = excluded.smtp_from,
             reminder_recipients = excluded.reminder_recipients,
             use_tls = excluded.use_tls,
             updated_at = excluded.updated_at,
             updated_by = excluded.updated_by""",
        (
            values["smtp_enabled"], values["smtp_host"], values["smtp_port"],
            values["smtp_user"], values["smtp_password"], values["smtp_from"],
            values["reminder_recipients"], values["use_tls"], now_str(),
            current_user()["id"],
        ),
    )
    db.commit()


