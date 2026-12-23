"""Data dictionary management and shared lookup helpers.

Dictionary types (contract_type / currency / gender ...) and their entries are
stored in ``dict_type`` / ``dict_entry``. Form selects and list filters read
from here so the enumerations are maintained in one place.
"""
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from .db import get_db
from .permissions import current_user, login_required, role_required
from .utils import log_action, now_str


# ---------------------------------------------------------------------------
# Lookup helpers (used by routes and templates)
# ---------------------------------------------------------------------------
def dict_options(db, type_code, include_inactive=False, current=None):
    """Return ``dict_entry`` rows for a type, optionally including a legacy value.

    ``current`` is prepended when it is not present in the dictionary, so an
    old contract holding a removed value can still be edited without losing
    its type/currency.
    """
    sql = "SELECT * FROM dict_entry WHERE type_code = ?"
    params = [type_code]
    if not include_inactive:
        sql += " AND is_active = 1"
    sql += " ORDER BY sort_order, id"
    rows = [dict(row) for row in db.execute(sql, params).fetchall()]
    values = {row["value"] for row in rows}
    if current and current not in values:
        rows.insert(0, {
            "id": None, "type_code": type_code, "value": current,
            "label": f"{current}（历史值）", "is_active": 0,
            "is_default": 0, "sort_order": -1,
        })
    return rows


def active_dict_values(db, type_code):
    """Set of values currently enabled for a dictionary type."""
    return {
        row["value"] for row in db.execute(
            "SELECT value FROM dict_entry WHERE type_code = ? AND is_active = 1",
            (type_code,),
        ).fetchall()
    }


def dict_label(db, type_code, value, default=""):
    """Human-friendly label for a stored value, falling back to the value."""
    if not value:
        return default
    row = db.execute(
        "SELECT label FROM dict_entry WHERE type_code = ? AND value = ?",
        (type_code, value),
    ).fetchone()
    return row["label"] if row else value


def dict_default(db, type_code, fallback=""):
    """Default entry value for a type (falls back to first active entry)."""
    row = db.execute(
        "SELECT value FROM dict_entry WHERE type_code = ? AND is_active = 1 "
        "ORDER BY is_default DESC, sort_order, id LIMIT 1",
        (type_code,),
    ).fetchone()
    return row["value"] if row else fallback


# ---------------------------------------------------------------------------
# Validation helper
# ---------------------------------------------------------------------------
def check_dict_value(db, type_code, value, label_text, errors, allow_empty=False):
    """Validate a submitted value against the active dictionary entries."""
    value = (value or "").strip()
    if not value:
        if not allow_empty:
            errors.append(f"{label_text}不能为空，请在字典维护中添加选项。")
        return None
    if value not in active_dict_values(db, type_code):
        active = dict_default(db, type_code)
        hint = f"，例如 {active}" if active else ""
        errors.append(f"{label_text}「{value}」不在启用字典中{hint}，请从下拉框选择。")
    return value


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


def _type_form_context(db, type_row=None):
    # sqlite3.Row has no .get(); templates use dict-style access with defaults.
    if type_row is not None and not isinstance(type_row, dict):
        type_row = dict(type_row)
    return {"type_row": type_row, "form": type_row or {}}


def _entry_form_context(db, entry=None, type_code=None):
    types = db.execute("SELECT code, name FROM dict_type ORDER BY sort_order, code").fetchall()
    return {
        "entry": entry,
        "types": types,
        "form": entry if entry is not None else {
            "type_code": type_code or (types[0]["code"] if types else ""),
            "is_active": 1,
        },
    }


def _entry_references(db, entry):
    """Count live rows that still use this option; deletion is blocked then."""
    value = entry["value"]
    counts = {}
    if entry["type_code"] == "contract_type":
        for table in ("contract", "contract_template", "approval_flow"):
            counts[table] = db.execute(
                f"SELECT COUNT(*) AS c FROM {table} WHERE contract_type = ?", (value,)
            ).fetchone()["c"]
    elif entry["type_code"] == "currency":
        counts["contract"] = db.execute(
            "SELECT COUNT(*) AS c FROM contract WHERE currency = ?", (value,)
        ).fetchone()["c"]
    elif entry["type_code"] == "gender":
        counts["user"] = db.execute(
            "SELECT COUNT(*) AS c FROM user WHERE gender = ?", (value,)
        ).fetchone()["c"]
    elif entry["type_code"] == "counterparty_category":
        counts["counterparty"] = db.execute(
            "SELECT COUNT(*) AS c FROM counterparty WHERE category = ?", (value,)
        ).fetchone()["c"]
    elif entry["type_code"] == "sealed_scan_ext":
        ext = value.strip().lower().lstrip(".")
        counts["contract_file"] = db.execute(
            "SELECT COUNT(*) AS c FROM contract_file "
            "WHERE file_category = 'sealed_scan' AND deleted_at IS NULL "
            "AND lower(original_name) LIKE ?",
            (f"%.{ext}",),
        ).fetchone()["c"]
    return counts


