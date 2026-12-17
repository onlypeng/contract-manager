"""Contract template upload and activation management."""
import json
import os
import uuid

from flask import (
    Blueprint, abort, current_app, flash, redirect, render_template,
    request, send_file, url_for,
)

from .db import get_db
from .dictionaries import active_dict_values, dict_options
from .permissions import current_user, role_required
from .utils import log_action, now_str, safe_upload_path

templates_bp = Blueprint("templates", __name__)

TEMPLATE_EXTS = {"pdf", "doc", "docx"}
TEMPLATE_MIME = {
    "pdf": "application/pdf",
    "doc": "application/msword",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}
# Minimal magic checks so a renamed executable cannot be stored as a template.
# DOC is an OLE2 compound file, DOCX is a ZIP container, PDF has a fixed header.
TEMPLATE_MAGIC = {
    "pdf": lambda head: head.startswith(b"%PDF"),
    "doc": lambda head: head.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"),
    "docx": lambda head: head.startswith(b"PK"),
}


def read_required_fields(template):
    """Return the template's configured mandatory field names.

    Tolerates legacy rows, an empty value and malformed JSON so a broken
    setting degrades to "no mandatory fields" instead of blocking creation.
    """
    if template is None:
        return []
    try:
        raw = template["required_fields"]
    except (KeyError, IndexError, TypeError):
        return []
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return []
    if not isinstance(parsed, list):
        return []
    names = []
    for item in parsed:
        name = str(item).strip()
        if name and name not in names:
            names.append(name)
    return names


def write_required_fields(db, template_id, names):
    """Persist the mandatory field list; an empty list clears the setting."""
    payload = json.dumps(names, ensure_ascii=False) if names else None
    db.execute(
        "UPDATE contract_template SET required_fields = ? WHERE id = ?",
        (payload, template_id),
    )


def validate_template_type(db, value, errors, current=None):
    """Check a template's contract type against the active dictionary.

    ``current`` keeps a legacy value valid while editing an old template whose
    type has since been removed from the dictionary.
    """
    value = (value or "").strip()
    if not value:
        errors.append("适用合同类型必填，请先在字典中维护合同类型。")
        return None
    allowed = active_dict_values(db, "contract_type")
    if current:
        allowed.add(current)
    if value not in allowed:
        errors.append(f"合同类型「{value}」不在启用字典中，请从下拉框选择。")
    return value


def validate_template_file(upload, errors, required=True):
    """Validate extension and magic bytes; return the lowercase ext or None."""
    if upload is None or not (upload.filename or "").strip():
        if required:
            errors.append("请选择模板文件。")
        return None
    filename = upload.filename.strip()
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext not in TEMPLATE_EXTS:
        errors.append("模板仅支持 PDF / DOC / DOCX。")
        return None
    upload.stream.seek(0, os.SEEK_END)
    size = upload.stream.tell()
    upload.stream.seek(0)
    if size <= 0:
        errors.append("模板文件内容为空。")
        return None
    if size > 20 * 1024 * 1024:
        errors.append("模板文件不能超过 20MB。")
        return None
    head = upload.stream.read(8)
    upload.stream.seek(0)
    if not TEMPLATE_MAGIC[ext](head):
        errors.append("文件内容与扩展名不符，请上传有效的 PDF / DOC / DOCX 文件。")
        return None
    return ext


def store_template_file(upload, ext):
    """Persist an upload under a UUID name and return its relative path."""
    relative = os.path.join("templates", f"{uuid.uuid4().hex}.{ext}")
    absolute = safe_upload_path(relative)
    if not absolute:
        raise ValueError("invalid template storage path")
    os.makedirs(os.path.dirname(absolute), exist_ok=True)
    upload.save(absolute)
    return relative.replace("\\", "/")


def remove_template_file(stored_path):
    """Best-effort removal of a stored template file."""
    if not stored_path:
        return
    absolute = safe_upload_path(stored_path)
    if not absolute:
        return
    try:
        os.remove(absolute)
    except OSError:
        pass  # already missing / locked — the DB row is removed regardless


@templates_bp.route("/templates", methods=["GET", "POST"])
@role_required("legal", "admin")
def list_templates():
    db = get_db()
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        contract_type = request.form.get("contract_type", "").strip()
        upload = request.files.get("file")
        errors = []
        if not name:
            errors.append("模板名称必填。")
        validate_template_type(db, contract_type, errors)
        ext = validate_template_file(upload, errors)
        if errors:
            for error in errors:
                flash(error, "danger")
            return render_template(
                "templates/form.html", form=request.form,
                type_options=dict_options(db, "contract_type"),
            )

        relative = store_template_file(upload, ext)
        cursor = db.execute(
            """INSERT INTO contract_template
                 (name, contract_type, stored_path, original_name,
                  is_active, created_by, created_at)
               VALUES (?, ?, ?, ?, 1, ?, ?)""",
            (name, contract_type, relative, upload.filename.strip(),
             current_user()["id"], now_str()),
        )
        db.commit()
        log_action("template", "create", object_id=cursor.lastrowid,
                   detail=f"上传模板 {name}")
        flash("模板已上传。", "success")
        return redirect(url_for("templates.list_templates"))

    rows = db.execute(
        """SELECT t.*, u.display_name AS creator_name
             FROM contract_template t
             LEFT JOIN user u ON u.id = t.created_by
            ORDER BY t.id DESC"""
    ).fetchall()
    return render_template("templates/list.html", templates=rows)


@templates_bp.route("/templates/new")
@role_required("legal", "admin")
def new_template():
    """Standalone upload form, also used inside the global dialog."""
    return render_template(
        "templates/form.html", form={},
        type_options=dict_options(get_db(), "contract_type"),
    )


@templates_bp.route("/templates/<int:template_id>/edit", methods=["GET", "POST"])
@role_required("legal", "admin")
def edit_template(template_id):
    db = get_db()
    template = db.execute(
        "SELECT * FROM contract_template WHERE id = ?", (template_id,)
    ).fetchone()
    if template is None:
        abort(404)

    if request.method == "POST":
        name = request.form.get("name", "").strip()
        contract_type = request.form.get("contract_type", "").strip()
        upload = request.files.get("file")
        errors = []
        if not name:
            errors.append("模板名称必填。")
        validate_template_type(db, contract_type, errors, current=template["contract_type"])
        ext = validate_template_file(upload, errors, required=False)
        if errors:
            for error in errors:
                flash(error, "danger")
            return render_template(
                "templates/form.html", form=request.form, template=template,
                type_options=dict_options(
                    db, "contract_type", current=template["contract_type"]
                ),
            )

        if ext:
            new_path = store_template_file(upload, ext)
            new_name = upload.filename.strip()
            remove_template_file(template["stored_path"])
        else:
            new_path = template["stored_path"]
            new_name = template["original_name"]
        db.execute(
            """UPDATE contract_template
                  SET name = ?, contract_type = ?, stored_path = ?, original_name = ?
                WHERE id = ?""",
            (name, contract_type, new_path, new_name, template_id),
        )
        db.commit()
        log_action("template", "update", object_id=template_id,
                   detail=f"编辑模板 {name}" + ("（已替换文件）" if ext else ""))
        flash("模板已更新。", "success")
        return redirect(url_for("templates.list_templates"))

    return render_template(
        "templates/form.html",
        form={"name": template["name"], "contract_type": template["contract_type"]},
        template=template,
        type_options=dict_options(db, "contract_type", current=template["contract_type"]),
    )


@templates_bp.route("/templates/<int:template_id>/delete", methods=["POST"])
@role_required("legal", "admin")
def delete_template(template_id):
    db = get_db()
    template = db.execute(
        "SELECT * FROM contract_template WHERE id = ?", (template_id,)
    ).fetchone()
    if template is None:
        abort(404)
    db.execute("UPDATE contract SET template_id = NULL WHERE template_id = ?", (template_id,))
    db.execute("DELETE FROM contract_template WHERE id = ?", (template_id,))
    db.commit()
    remove_template_file(template["stored_path"])
    log_action("template", "delete", object_id=template_id,
               detail=f"删除模板 {template['name']}")
    flash("模板已删除，引用该模板的合同已解除关联。", "success")
    return redirect(url_for("templates.list_templates"))


@templates_bp.route("/templates/<int:template_id>/toggle", methods=["POST"])
@role_required("legal", "admin")
def toggle_template(template_id):
    db = get_db()
    template = db.execute(
        "SELECT * FROM contract_template WHERE id = ?", (template_id,)
    ).fetchone()
    if template is None:
        abort(404)
    new_value = 0 if template["is_active"] else 1
    db.execute(
        "UPDATE contract_template SET is_active = ? WHERE id = ?",
        (new_value, template_id),
    )
    db.commit()
    log_action("template", "update", object_id=template_id,
               detail=f"模板 {template['name']} 启用状态改为 {new_value}")
    flash("模板状态已更新。", "success")
    return redirect(url_for("templates.list_templates"))


@templates_bp.route("/templates/<int:template_id>/download")
@role_required("legal", "admin")
def download_template(template_id):
    db = get_db()
    template = db.execute(
        "SELECT * FROM contract_template WHERE id = ?", (template_id,)
    ).fetchone()
    if template is None:
        abort(404)
    absolute = safe_upload_path(template["stored_path"])
    if not absolute or not os.path.isfile(absolute):
        abort(404)
    ext = template["stored_path"].rsplit(".", 1)[-1].lower()
    log_action("template", "download", object_id=template_id,
               detail=f"下载模板 {template['name']}")
    return send_file(
        absolute,
        mimetype=TEMPLATE_MIME.get(ext, "application/octet-stream"),
        as_attachment=True,
        download_name=template["original_name"],
    )
