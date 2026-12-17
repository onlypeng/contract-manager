"""Data dictionary management and shared lookup helpers.

Dictionary types (contract_type / currency / gender ...) and their entries are
stored in ``dict_type`` / ``dict_entry``. Form selects and list filters read
from here so the enumerations are maintained in one place.
"""
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from .db import get_db
from .permissions import current_user, login_required, role_required
from .utils import log_action, now_str

dictionaries_bp = Blueprint("dictionaries", __name__)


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
@dictionaries_bp.route("/dictionaries")
@login_required
def list_dictionaries():
    db = get_db()
    types = db.execute(
        """SELECT t.*, COUNT(e.id) AS entry_count,
                  SUM(CASE WHEN e.is_active = 1 THEN 1 ELSE 0 END) AS active_count
             FROM dict_type t
             LEFT JOIN dict_entry e ON e.type_code = t.code
            GROUP BY t.code
            ORDER BY t.sort_order, t.code"""
    ).fetchall()
    entries = db.execute(
        "SELECT * FROM dict_entry ORDER BY type_code, sort_order, id"
    ).fetchall()
    grouped = {}
    for entry in entries:
        grouped.setdefault(entry["type_code"], []).append(entry)
    return render_template(
        "dictionaries/list.html",
        types=types,
        grouped=grouped,
        can_manage=current_user()["role"] == "admin",
    )


def _type_form_context(db, type_row=None):
    # sqlite3.Row has no .get(); templates use dict-style access with defaults.
    if type_row is not None and not isinstance(type_row, dict):
        type_row = dict(type_row)
    return {"type_row": type_row, "form": type_row or {}}


@dictionaries_bp.route("/dictionaries/types/new", methods=["GET", "POST"])
@role_required("admin")
def new_type():
    db = get_db()
    if request.method == "POST":
        form = request.form
        code = form.get("code", "").strip().lower()
        name = form.get("name", "").strip()
        errors = []
        if not code or not name:
            errors.append("类型编码和名称均为必填项。")
        elif not all(ch.isalnum() or ch == "_" for ch in code):
            errors.append("类型编码只能包含字母、数字和下划线。")
        elif db.execute("SELECT 1 FROM dict_type WHERE code = ?", (code,)).fetchone():
            errors.append("该类型编码已存在。")
        if errors:
            for error in errors:
                flash(error, "danger")
            return render_template(
                "dictionaries/type_form.html", **_type_form_context(db, form)
            )
        now = now_str()
        db.execute(
            """INSERT INTO dict_type
                 (code, name, description, is_system, sort_order, created_at, updated_at)
               VALUES (?, ?, ?, 0, ?, ?, ?)""",
            (code, name, form.get("description", "").strip() or None,
             form.get("sort_order", type=int) or 0, now, now),
        )
        db.commit()
        log_action("dict_type", "create", object_id=code, detail=f"新建字典类型 {name} ({code})")
        flash(f"字典类型「{name}」已创建，现在可以添加选项。", "success")
        return redirect(url_for("dictionaries.list_dictionaries"))
    return render_template("dictionaries/type_form.html", **_type_form_context(db))


@dictionaries_bp.route("/dictionaries/types/<code>/edit", methods=["GET", "POST"])
@role_required("admin")
def edit_type(code):
    db = get_db()
    type_row = db.execute(
        "SELECT * FROM dict_type WHERE code = ?", (code,)
    ).fetchone()
    if type_row is None:
        abort(404)
    if request.method == "POST":
        form = request.form
        name = form.get("name", "").strip()
        if not name:
            flash("类型名称不能为空。", "danger")
            return render_template(
                "dictionaries/type_form.html",
                **_type_form_context(db, {**dict(type_row), "name": name}),
            )
        db.execute(
            """UPDATE dict_type SET name = ?, description = ?, sort_order = ?, updated_at = ?
               WHERE code = ?""",
            (name, form.get("description", "").strip() or None,
             form.get("sort_order", type=int) or 0, now_str(), code),
        )
        db.commit()
        log_action("dict_type", "update", object_id=code, detail=f"编辑字典类型 {code} → {name}")
        flash(f"字典类型「{name}」已更新。", "success")
        return redirect(url_for("dictionaries.list_dictionaries"))
    return render_template("dictionaries/type_form.html", **_type_form_context(db, type_row))


@dictionaries_bp.route("/dictionaries/types/<code>/delete", methods=["POST"])
@role_required("admin")
def delete_type(code):
    db = get_db()
    type_row = db.execute(
        "SELECT * FROM dict_type WHERE code = ?", (code,)
    ).fetchone()
    if type_row is None:
        abort(404)
    if type_row["is_system"]:
        flash("系统内置字典类型不能删除。", "danger")
        return redirect(url_for("dictionaries.list_dictionaries"))
    entry_count = db.execute(
        "SELECT COUNT(*) AS c FROM dict_entry WHERE type_code = ?", (code,)
    ).fetchone()["c"]
    if entry_count:
        flash("请先删除该类型下的所有选项，再删除字典类型。", "danger")
        return redirect(url_for("dictionaries.list_dictionaries"))
    db.execute("DELETE FROM dict_type WHERE code = ?", (code,))
    db.commit()
    log_action("dict_type", "delete", object_id=code, detail=f"删除字典类型 {code}")
    flash(f"字典类型「{type_row['name']}」已删除。", "success")
    return redirect(url_for("dictionaries.list_dictionaries"))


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


@dictionaries_bp.route("/dictionaries/entries/new", methods=["GET", "POST"])
@role_required("admin")
def new_entry():
    db = get_db()
    type_code = request.args.get("type", "").strip()
    if request.method == "POST":
        form = request.form
        code = form.get("type_code", "").strip()
        value = form.get("value", "").strip()
        label = form.get("label", "").strip()
        errors = []
        if not code or not value or not label:
            errors.append("字典类型、选项值和显示名称均为必填项。")
        elif not db.execute("SELECT 1 FROM dict_type WHERE code = ?", (code,)).fetchone():
            errors.append("字典类型不存在。")
        elif db.execute(
            "SELECT 1 FROM dict_entry WHERE type_code = ? AND value = ?",
            (code, value),
        ).fetchone():
            errors.append("该选项值在此类型下已存在。")
        if errors:
            for error in errors:
                flash(error, "danger")
            return render_template("dictionaries/entry_form.html", **_entry_form_context(db, type_code=code))
        now = now_str()
        db.execute(
            """INSERT INTO dict_entry
                 (type_code, value, label, sort_order, is_active, is_default, remark, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, 0, ?, ?, ?)""",
            (code, value, label, form.get("sort_order", type=int) or 0,
             1 if form.get("is_active") else 0,
             form.get("remark", "").strip() or None, now, now),
        )
        db.commit()
        log_action("dict_entry", "create", detail=f"新建字典选项 {code}={value} ({label})")
        flash(f"选项「{label}」已添加。", "success")
        return redirect(url_for("dictionaries.list_dictionaries"))
    return render_template("dictionaries/entry_form.html", **_entry_form_context(db, type_code=type_code))


@dictionaries_bp.route("/dictionaries/entries/<int:entry_id>/edit", methods=["GET", "POST"])
@role_required("admin")
def edit_entry(entry_id):
    db = get_db()
    entry = db.execute(
        "SELECT * FROM dict_entry WHERE id = ?", (entry_id,)
    ).fetchone()
    if entry is None:
        abort(404)
    if request.method == "POST":
        form = request.form
        label = form.get("label", "").strip()
        if not label:
            flash("显示名称不能为空。", "danger")
            return render_template(
                "dictionaries/entry_form.html",
                **_entry_form_context(db, {**dict(entry), "label": label}),
            )
        code = entry["type_code"]
        if form.get("is_default"):
            db.execute(
                "UPDATE dict_entry SET is_default = 0 WHERE type_code = ?", (code,)
            )
        db.execute(
            """UPDATE dict_entry SET label = ?, sort_order = ?, is_active = ?,
                    is_default = ?, remark = ?, updated_at = ? WHERE id = ?""",
            (label, form.get("sort_order", type=int) or 0,
             1 if form.get("is_active") else 0,
             1 if form.get("is_default") else 0,
             form.get("remark", "").strip() or None, now_str(), entry_id),
        )
        db.commit()
        log_action("dict_entry", "update", object_id=entry_id,
                   detail=f"编辑字典选项 {code}={entry['value']} → {label}")
        flash(f"选项「{label}」已更新。", "success")
        return redirect(url_for("dictionaries.list_dictionaries"))
    return render_template("dictionaries/entry_form.html", **_entry_form_context(db, entry=entry))


@dictionaries_bp.route("/dictionaries/entries/<int:entry_id>/toggle", methods=["POST"])
@role_required("admin")
def toggle_entry(entry_id):
    db = get_db()
    entry = db.execute(
        "SELECT * FROM dict_entry WHERE id = ?", (entry_id,)
    ).fetchone()
    if entry is None:
        abort(404)
    new_value = 0 if entry["is_active"] else 1
    db.execute(
        "UPDATE dict_entry SET is_active = ?, updated_at = ? WHERE id = ?",
        (new_value, now_str(), entry_id),
    )
    db.commit()
    log_action("dict_entry", "toggle", object_id=entry_id,
               detail=f"选项 {entry['type_code']}={entry['value']} 设为{'启用' if new_value else '停用'}")
    flash(f"选项「{entry['label']}」已{'启用' if new_value else '停用'}。", "success")
    return redirect(url_for("dictionaries.list_dictionaries"))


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


@dictionaries_bp.route("/dictionaries/entries/<int:entry_id>/delete", methods=["POST"])
@role_required("admin")
def delete_entry(entry_id):
    db = get_db()
    entry = db.execute(
        "SELECT * FROM dict_entry WHERE id = ?", (entry_id,)
    ).fetchone()
    if entry is None:
        abort(404)
    refs = _entry_references(db, entry)
    total = sum(refs.values())
    if total:
        flash(
            f"选项「{entry['label']}」仍被 {total} 条记录使用，"
            "不能直接删除；如不再可选请将其停用。",
            "danger",
        )
        return redirect(url_for("dictionaries.list_dictionaries"))
    db.execute("DELETE FROM dict_entry WHERE id = ?", (entry_id,))
    db.commit()
    log_action("dict_entry", "delete", object_id=entry_id,
               detail=f"删除字典选项 {entry['type_code']}={entry['value']}")
    flash(f"选项「{entry['label']}」已删除。", "success")
    return redirect(url_for("dictionaries.list_dictionaries"))
