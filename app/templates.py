"""Contract template upload and activation management."""
import os
import uuid

from flask import (
    Blueprint, abort, current_app, flash, redirect, render_template,
    request, send_file, url_for,
)

from .db import get_db
from .dictionaries import dict_options
from .permissions import current_user, role_required
from .utils import log_action, now_str

templates_bp = Blueprint("templates", __name__)

TEMPLATE_EXTS = {"pdf", "doc", "docx"}
TEMPLATE_MIME = {
    "pdf": "application/pdf",
    "doc": "application/msword",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}


@templates_bp.route("/templates", methods=["GET", "POST"])
@role_required("legal", "admin")
def list_templates():
    db = get_db()
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        contract_type = request.form.get("contract_type", "").strip()
        upload = request.files.get("file")
        errors = []
        if not name or not contract_type:
            errors.append("模板名称和适用合同类型均为必填项。")
        elif upload is None or not upload.filename:
            errors.append("请选择模板文件。")
        else:
            ext = upload.filename.rsplit(".", 1)[-1].lower()
            if ext not in TEMPLATE_EXTS:
                errors.append("模板仅支持 PDF / DOC / DOCX。")
        if errors:
            for error in errors:
                flash(error, "danger")
            return render_template(
                "templates/form.html", form=request.form,
                type_options=dict_options(db, "contract_type"),
            )

        ext = upload.filename.rsplit(".", 1)[-1].lower()
        relative = os.path.join("templates", f"{uuid.uuid4().hex}.{ext}")
        absolute = os.path.join(
            current_app.config["UPLOAD_FOLDER"], relative
        )
        os.makedirs(os.path.dirname(absolute), exist_ok=True)
        upload.save(absolute)
        cursor = db.execute(
            """INSERT INTO contract_template
                 (name, contract_type, stored_path, original_name,
                  is_active, created_by, created_at)
               VALUES (?, ?, ?, ?, 1, ?, ?)""",
            (
                name, contract_type, relative.replace("\\", "/"),
                upload.filename, current_user()["id"], now_str(),
            ),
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
    absolute = os.path.join(
        current_app.config["UPLOAD_FOLDER"], template["stored_path"]
    )
    if not os.path.isfile(absolute):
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
