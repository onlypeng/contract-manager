"""Application configuration for the lightweight contract manager.

All values can be overridden with environment variables so the same image can
be used in development, testing and production.
"""
import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
UPLOAD_DIR = os.path.join(BASE_DIR, "uploads")


class Config:
    # --- security -------------------------------------------------------
    SECRET_KEY = os.environ.get("SECRET_KEY", "dev-only-secret-key-change-me")
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    REMEMBER_COOKIE_HTTPONLY = True

    # --- storage ---------------------------------------------------------
    DATABASE = os.environ.get("DATABASE_PATH", os.path.join(DATA_DIR, "app.db"))
    UPLOAD_FOLDER = os.environ.get("UPLOAD_FOLDER", UPLOAD_DIR)

    # --- uploads ---------------------------------------------------------
    # Max upload size enforced by Flask. If you put an external reverse proxy
    # in front of the app, set its body-size limit to the same 20 MiB value.
    MAX_CONTENT_LENGTH = 20 * 1024 * 1024  # 20 MiB
    ALLOWED_EXTENSIONS = {"pdf", "jpg", "jpeg", "png"}
    ALLOWED_MIME_TYPES = {
        "application/pdf",
        "image/jpeg",
        "image/png",
    }

    # --- approvals -------------------------------------------------------
    APPROVAL_CHAINS_PATH = os.environ.get(
        "APPROVAL_CHAINS_PATH", os.path.join(BASE_DIR, "approval_chains.json")
    )

    # --- scheduler -------------------------------------------------------
    # Set SCHEDULER_ENABLED=0 for worker processes that should not run the
    # daily scan (e.g. additional gunicorn workers).
    SCHEDULER_ENABLED = os.environ.get("SCHEDULER_ENABLED", "1") == "1"
    DAILY_SCAN_HOUR = int(os.environ.get("DAILY_SCAN_HOUR", "9"))
    DAILY_SCAN_MINUTE = int(os.environ.get("DAILY_SCAN_MINUTE", "0"))

    # --- optional e-mail reminders (legacy fallback only) ----------------
    # SMTP settings are normally managed in the admin UI and stored in the
    # app_settings table. These env values are used only as a one-time default
    # on installations that have never saved settings in the UI.
    SMTP_ENABLED = os.environ.get("SMTP_ENABLED", "0") == "1"
    SMTP_HOST = os.environ.get("SMTP_HOST", "")
    SMTP_PORT = int(os.environ.get("SMTP_PORT", "25"))
    SMTP_USER = os.environ.get("SMTP_USER", "")
    SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD", "")
    SMTP_FROM = os.environ.get("SMTP_FROM", "contracts@example.com")
    # Comma-separated addresses that receive the daily reminder digest.
    REMINDER_RECIPIENTS = os.environ.get("REMINDER_RECIPIENTS", "")
