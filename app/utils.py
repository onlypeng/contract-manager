"""Small shared helpers: numbering, hashing, file checks and audit logging."""
import hashlib
import json
import os
import uuid
from datetime import date, datetime
from flask import current_app, g, has_request_context, request, session

from .db import get_db
from .org_hierarchy import department_manager_ids


def now_str():
    """Current local time as ``YYYY-MM-DD HH:MM:SS``."""
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def today_str():
    return datetime.now().strftime("%Y%m%d")


def parse_form_date(value, label, errors):
    """Parse an ISO date from a form, appending a friendly error on failure."""
    raw = (value or "").strip()
    if not raw:
        return None
    try:
        return date.fromisoformat(raw).isoformat()
    except (ValueError, TypeError):
        errors.append(f"{label}格式不正确，应为 YYYY-MM-DD。")
        return None


def parse_amount(raw, errors, *, label="金额", allow_negative=False,
                 positive=False, maximum=None):
    """Parse a strict decimal amount, appending a friendly error on failure.

    Shared by every endpoint that accepts money. Uses the same rule as the
    front end (``app/validators.py::is_amount``): plain decimal digits, at
    most two decimal places, no scientific notation / NaN / Infinity.
    """
    from .validators import is_amount

    value = str(raw if raw is not None else "").strip().replace(",", "")
    if not value:
        return None
    if not is_amount(value):
        errors.append(f"{label}必须是数字，最多两位小数。")
        return None
    amount = float(value)
    if not allow_negative and amount < 0:
        errors.append(f"{label}不能为负数。")
        return None
    if positive and amount <= 0:
        errors.append(f"{label}必须大于 0。")
        return None
    if maximum is not None and amount > maximum:
        errors.append(f"{label}超出允许范围。")
        return None
    return round(amount, 2)


def validate_date_order(start_date, signed_date, end_date, errors):
    """Reject impossible date relationships shared by all contract forms."""
    if start_date and end_date and end_date < start_date:
        errors.append("结束日期不能早于开始日期。")
    if signed_date and end_date and signed_date > end_date:
        errors.append("签订日期不能晚于结束日期。")


def hash_password(raw):
    import bcrypt

    return bcrypt.hashpw(raw.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(raw, hashed):
    import bcrypt

    try:
        return bcrypt.checkpw(raw.encode("utf-8"), hashed.encode("utf-8"))
    except (ValueError, TypeError):
        return False


def generate_contract_no(db=None):
    """Generate a concurrency-safe number: HT-YYYYMMDD-NNNN.

    A per-day counter is incremented atomically with UPSERT ... RETURNING, so
    two requests arriving at the same time can never receive the same number.
    """
    db = db or get_db()
    day = today_str()
    row = db.execute(
        """INSERT INTO contract_sequence (day, seq) VALUES (?, 1)
           ON CONFLICT(day) DO UPDATE SET seq = seq + 1
           RETURNING seq""",
        (day,),
    ).fetchone()
    seq = row["seq"]
    prefix = "HT-" + day
    candidate = f"{prefix}-{seq:04d}"
    # Skip numbers already used by historical/manual rows and keep the
    # sequence in sync so subsequent calls do not retry the same slots.
    while db.execute(
        "SELECT 1 FROM contract WHERE contract_no = ?", (candidate,)
    ).fetchone():
        seq += 1
        candidate = f"{prefix}-{seq:04d}"
        db.execute("UPDATE contract_sequence SET seq = ? WHERE day = ?", (seq, day))
    return candidate


def allowed_file(filename):
    if "." not in filename:
        return False
    ext = filename.rsplit(".", 1)[1].lower()
    return ext in current_app.config["ALLOWED_EXTENSIONS"]


def make_stored_path(contract_id, filename):
    """Return a UUID-based relative path such as ``12/a1b2....pdf``."""
    ext = filename.rsplit(".", 1)[1].lower()
    return os.path.join(str(contract_id), f"{uuid.uuid4().hex}.{ext}")


def file_sha256(abs_path):
    digest = hashlib.sha256()
    with open(abs_path, "rb") as handle:
        for chunk in iter(lambda: handle.read(64 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def safe_upload_path(relative):
    """Resolve a stored relative path inside ``UPLOAD_FOLDER`` safely.

    Returns the absolute realpath, or ``None`` when the path is absolute,
    empty, contains traversal segments or resolves (via symlink) outside the
    upload root. Every download / preview / delete should go through this so a
    corrupted or tampered ``stored_path`` can never read arbitrary files.
    """
    if not relative or not isinstance(relative, str):
        return None
    if os.path.isabs(relative):
        return None
    root = os.path.realpath(current_app.config["UPLOAD_FOLDER"])
    target = os.path.realpath(os.path.join(root, relative))
    try:
        if os.path.commonpath([root, target]) != root or target == root:
            return None
    except ValueError:
        # Different drives on Windows, etc.
        return None
    return target


def safe_upload_join(relative):
    """Same safety guarantee but returns the joined path even before creation."""
    return safe_upload_path(relative)


def log_action(object_type, action, object_id=None, contract_id=None, detail=None):
    """Write one audit row. Safe to call from a scheduler job (no request)."""
    db = get_db()
    operator_id = None
    ip = None
    if has_request_context():
        # API requests authenticate by token, the legacy UI by session.
        operator_id = getattr(g, "_api_user_id", None) or session.get("user_id")
        ip = request.remote_addr
    db.execute(
        """INSERT INTO operation_log
             (object_type, object_id, contract_id, action, operator_id, detail, ip, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (object_type, object_id, contract_id, action, operator_id, detail, ip, now_str()),
    )
    db.commit()


def load_approval_chains():
    path = current_app.config["APPROVAL_CHAINS_PATH"]
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def resolve_approver(node_config, db, contract=None):
    """Resolve a concrete approver for a flow node.

    New database-backed nodes use ``approver_type``:
      * ``role`` -> first active user with that role (preferring the contract's
        own department when one can be determined);
      * ``department_manager`` -> the manager of the selected department, or
        the manager of the contract's own department when none is fixed.

    Legacy JSON nodes (``role`` / ``username``) remain supported so existing
    configurations keep working. An active admin is always the last fallback.
    """
    approver_type = (node_config.get("approver_type") or "").strip()

    if approver_type == "department_manager":
        department_id = node_config.get("department_id")
        if not department_id and contract is not None:
            keys = contract.keys() if hasattr(contract, "keys") else {}
            if "department_id" in keys:
                department_id = contract["department_id"]
            if not department_id and "department" in keys and contract["department"]:
                row = db.execute(
                    "SELECT id FROM department WHERE name = ?",
                    (contract["department"],),
                ).fetchone()
                department_id = row["id"] if row else None

        if department_id:
            # Walk up the org tree when the department has no manager set.
            manager_ids = department_manager_ids(db, department_id)
            if manager_ids:
                return manager_ids[0]

        # No manager for that department: fall back to any active manager.
        row = db.execute(
            """SELECT u.id FROM department d
                 JOIN user u ON u.id = d.manager_id
                WHERE u.is_active = 1 ORDER BY d.id LIMIT 1"""
        ).fetchone()
        if row:
            return row["id"]
    else:
        # Legacy explicit username first (kept for old JSON configurations).
        username = node_config.get("username")
        if username:
            row = db.execute(
                "SELECT id FROM user WHERE username = ? AND is_active = 1",
                (username,),
            ).fetchone()
            if row:
                return row["id"]

        role = node_config.get("approver_role") or node_config.get("role")
        if role:
            # Prefer someone from the contract's department, if identifiable.
            department_id = None
            if contract is not None:
                keys = contract.keys() if hasattr(contract, "keys") else {}
                if "department_id" in keys:
                    department_id = contract["department_id"]
                if not department_id and "department" in keys and contract["department"]:
                    dep = db.execute(
                        "SELECT id FROM department WHERE name = ?",
                        (contract["department"],),
                    ).fetchone()
                    department_id = dep["id"] if dep else None
            if department_id:
                row = db.execute(
                    """SELECT id FROM user WHERE role = ? AND department_id = ?
                        AND is_active = 1 ORDER BY id LIMIT 1""",
                    (role, department_id),
                ).fetchone()
                if row:
                    return row["id"]
            row = db.execute(
                "SELECT id FROM user WHERE role = ? AND is_active = 1 ORDER BY id LIMIT 1",
                (role,),
            ).fetchone()
            if row:
                return row["id"]

    row = db.execute(
        "SELECT id FROM user WHERE role = 'admin' AND is_active = 1 ORDER BY id LIMIT 1"
    ).fetchone()
    return row["id"] if row else None
