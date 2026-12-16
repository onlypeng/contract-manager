"""Our own company profile, used as fixed template variables."""
import os

from .db import get_db

SEAL_EXTENSIONS = ("png", "jpg", "jpeg")

# Column -> label shown in the settings form and the template guide.
COMPANY_FIELDS = [
    ("company_name", "公司名称"),
    ("company_credit_code", "统一社会信用代码"),
    ("company_address", "注册地址"),
    ("company_legal_person", "法定代表人"),
    ("company_phone", "联系电话"),
    ("company_email", "电子邮箱"),
    ("company_bank_name", "开户银行"),
    ("company_bank_account", "银行账号"),
]
COMPANY_KEYS = [key for key, _label in COMPANY_FIELDS]


def read_company(db=None):
    """Return the company profile as a dict; missing settings read as empty."""
    db = db or get_db()
    try:
        row = db.execute("SELECT * FROM app_settings WHERE id = 1").fetchone()
    except Exception:
        row = None
    profile = {key: "" for key in COMPANY_KEYS}
    if row is not None:
        for key in COMPANY_KEYS:
            try:
                profile[key] = row[key] or ""
            except (KeyError, IndexError):
                profile[key] = ""
    return profile


def save_company(db, payload, user_id=None):
    """Persist the company profile; unknown keys are ignored."""
    values = {key: (payload.get(key) or "").strip() for key in COMPANY_KEYS}
    exists = db.execute("SELECT 1 FROM app_settings WHERE id = 1").fetchone()
    if exists is None:
        db.execute("INSERT INTO app_settings (id) VALUES (1)")
    assignments = ", ".join(f"{key} = ?" for key in COMPANY_KEYS)
    db.execute(
        f"UPDATE app_settings SET {assignments}, updated_at = datetime('now'), "
        "updated_by = ? WHERE id = 1",
        [values[key] for key in COMPANY_KEYS] + [user_id],
    )
    db.commit()
    return values


def company_label(profile):
    """Human label for the company, falling back to a neutral phrase."""
    return profile.get("company_name") or "本公司（未配置）"


# ---------------------------------------------------------------------------
# Company electronic seal (stamped onto generated contract PDFs)
# ---------------------------------------------------------------------------
def read_company_seal_path(db=None):
    """Relative path of the uploaded company e-seal image, or ''."""
    db = db or get_db()
    try:
        row = db.execute(
            "SELECT company_seal_path FROM app_settings WHERE id = 1"
        ).fetchone()
    except Exception:
        row = None
    if row is None:
        return ""
    try:
        return row["company_seal_path"] or ""
    except (KeyError, IndexError):
        return ""


def company_seal_file(db=None):
    """Absolute path of the stored seal image, or None when absent."""
    relative = read_company_seal_path(db)
    if not relative:
        return None
    from flask import current_app
    from .utils import safe_upload_path

    absolute = safe_upload_path(relative)
    return absolute if absolute and os.path.isfile(absolute) else None


def company_has_seal(db=None):
    return company_seal_file(db) is not None


def company_seal_bytes(db=None):
    absolute = company_seal_file(db)
    if not absolute:
        return None
    try:
        with open(absolute, "rb") as handle:
            return handle.read()
    except OSError:
        return None


def save_company_seal_path(db, relative, user_id=None):
    exists = db.execute("SELECT 1 FROM app_settings WHERE id = 1").fetchone()
    if exists is None:
        db.execute("INSERT INTO app_settings (id) VALUES (1)")
    db.execute(
        "UPDATE app_settings SET company_seal_path = ?, updated_at = datetime('now'), "
        "updated_by = ? WHERE id = 1",
        (relative or "", user_id),
    )
    db.commit()
