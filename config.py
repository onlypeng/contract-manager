"""Application configuration for the lightweight contract manager.

All values can be overridden with environment variables so the same image can
be used in development, testing and production.
"""
import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
UPLOAD_DIR = os.path.join(BASE_DIR, "uploads")

# Keys shipped as examples/defaults. They are fine for local development but
# must never reach a production deployment.
DEV_SECRET_KEY = "dev-only-secret-key-change-me"
INSECURE_SECRET_KEYS = {
    DEV_SECRET_KEY,
    "change-me",
    "change-me-in-production",
    "replace-with-a-long-random-string",
    "secret",
    "dev",
    "changeme",
}


def secret_key_is_insecure(key):
    """True when ``key`` is a known placeholder or too short to be safe."""
    if not key or key in INSECURE_SECRET_KEYS:
        return True
    return len(key) < 16


class Config:
    # --- security -------------------------------------------------------
    SECRET_KEY = os.environ.get("SECRET_KEY", DEV_SECRET_KEY)
    # Fail-fast guard: set PRODUCTION=1 to reject weak/default signing keys.
    PRODUCTION = os.environ.get("PRODUCTION", "0") == "1"

    # --- logging --------------------------------------------------------
    # text (default) for humans, json for centralized log collectors.
    LOG_FORMAT = os.environ.get("LOG_FORMAT", "text")
    LOG_LEVEL = os.environ.get("LOG_LEVEL", "INFO")
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    REMEMBER_COOKIE_HTTPONLY = True

    # --- storage ---------------------------------------------------------
    DATABASE = os.environ.get("DATABASE_PATH", os.path.join(DATA_DIR, "app.db"))
    UPLOAD_FOLDER = os.environ.get("UPLOAD_FOLDER", UPLOAD_DIR)
    # Every contract shares one paper-original archive directory (not derived
    # from the creator/user). Override at deployment level if needed.
    CONTRACT_ARCHIVE_LOCATION = os.environ.get(
        "CONTRACT_ARCHIVE_LOCATION", "合同档案（纸质原件）"
    )

    # --- uploads ---------------------------------------------------------
    # Hard body-size ceiling enforced by Flask so a batch of attachments can
    # be submitted in one request. Per-file size / count limits for ordinary
    # attachments are configured in 数据字典 (attachment_max_size_mb /
    # attachment_max_count); sealed scans and templates keep their 20 MiB cap.
    # If you put an external reverse proxy in front of the app, raise its
    # body-size limit to at least this value.
    MAX_CONTENT_LENGTH = (
        int(os.environ.get("MAX_CONTENT_LENGTH_MB", "200")) * 1024 * 1024
    )
    # Extensions accepted for scanned/sealed contract files (strict).
    ALLOWED_EXTENSIONS = {"pdf", "jpg", "jpeg", "png"}
    ALLOWED_MIME_TYPES = {
        "application/pdf",
        "image/jpeg",
        "image/png",
    }

    # --- document conversion ---------------------------------------------
    # auto (default) tries LibreOffice, then WPS/Word COM, then the built-in
    # renderer. Pin one with PDF_CONVERTER=libreoffice|wps|word|builtin.
    PDF_CONVERTER = os.environ.get("PDF_CONVERTER", "auto")
    # Optional Gotenberg service (MIT). When set, it is tried first so
    # conversion runs outside the app container. See
    # docker-compose.gotenberg.yml. Requires Gotenberg >= 8.32.0 (SSRF fix).
    GOTENBERG_URL = os.environ.get("GOTENBERG_URL", "")

    # --- approvals -------------------------------------------------------
    APPROVAL_CHAINS_PATH = os.environ.get(
        "APPROVAL_CHAINS_PATH", os.path.join(BASE_DIR, "approval_chains.json")
    )

    # --- rate limiting ---------------------------------------------------
    # Per-user sliding window for expensive template render / PDF conversion
    # endpoints. In-process only: a single gunicorn worker is the supported
    # topology. Behind multiple workers, move this to Redis / the gateway.
    TEMPLATE_RENDER_RATE_LIMIT = int(os.environ.get("TEMPLATE_RENDER_RATE_LIMIT", "60"))
    TEMPLATE_RENDER_RATE_WINDOW = int(os.environ.get("TEMPLATE_RENDER_RATE_WINDOW", "60"))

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

    # --- in-app upgrades --------------------------------------------------
    # The Docker image only carries the runtime (Python deps + LibreOffice).
    # Application code lives in versioned release folders under a persistent
    # volume; admins upload a release zip in the UI and the supervisor process
    # restarts gunicorn on the new release — no image rebuild / re-download.
    APP_UPGRADE_ENABLED = os.environ.get("APP_UPGRADE_ENABLED", "0") == "1"
    APP_RELEASES_DIR = os.environ.get("APP_RELEASES_DIR", "")
    APP_CURRENT_LINK = os.environ.get("APP_CURRENT_LINK", "")
    UPGRADE_RESTART_FILE = os.environ.get("UPGRADE_RESTART_FILE", "")
    UPGRADE_PACKAGE_MAX_BYTES = (
        int(os.environ.get("UPGRADE_PACKAGE_MAX_MB", "80")) * 1024 * 1024
    )
    UPGRADE_MAX_UNCOMPRESSED_BYTES = 400 * 1024 * 1024
    UPGRADE_MAX_FILES = 4000
    # --- automatic updates ------------------------------------------------
    # Release feed: GitHub Releases API by default, or a custom manifest JSON
    # ({version, download_url, sha256, notes}). Private repos need a read-only
    # UPDATE_GITHUB_TOKEN. UPDATE_AUTO_UPGRADE=1 installs newer releases
    # automatically from the background scheduler.
    UPDATE_FEED_URL = os.environ.get(
        "UPDATE_FEED_URL",
        "https://api.github.com/repos/onlypeng/contract-manager/releases/latest",
    )
    UPDATE_GITHUB_TOKEN = os.environ.get("UPDATE_GITHUB_TOKEN", "")
    # Optional network settings for online upgrades (can also be saved from the
    # 系统升级 page, which overrides these defaults):
    #   UPDATE_PROXY        HTTP/HTTPS proxy for feed checks + package download
    #   UPDATE_GITHUB_PROXY GitHub download accelerator prefix
    UPDATE_PROXY = os.environ.get("UPDATE_PROXY", "")
    UPDATE_GITHUB_PROXY = os.environ.get("UPDATE_GITHUB_PROXY", "")
    UPDATE_CHECK_TIMEOUT = int(os.environ.get("UPDATE_CHECK_TIMEOUT", "15"))
    UPDATE_DOWNLOAD_TIMEOUT = int(os.environ.get("UPDATE_DOWNLOAD_TIMEOUT", "120"))
    UPDATE_AUTO_UPGRADE = os.environ.get("UPDATE_AUTO_UPGRADE", "0") == "1"
    UPDATE_AUTO_CHECK_INTERVAL_MIN = int(
        os.environ.get("UPDATE_AUTO_CHECK_INTERVAL_MIN", "60")
    )
