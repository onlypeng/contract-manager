"""Contract template uploads and activation."""
import os
import uuid

from flask import current_app, send_file

from ..db import get_db
from ..templates import TEMPLATE_EXTS, TEMPLATE_MIME
from ..utils import log_action, now_str
from ._helpers import (
    api_bp, api_role_required, as_list, fail, ok, resolve_user,
)


@api_bp.get("/templates")
@api_role_required("legal")
def list_templates():
    db = get_db()
    rows = db.execute(
        """SELECT t.*, u.display_name AS creator_name
             FROM contract_template t
             LEFT JOIN user u ON u.id = t.created_by
            ORDER BY t.id DESC"""
    ).fetchall()
    return ok({"items": as_list(rows)})


@api_bp.post("/templates")
@api_role_required("legal")
def upload_template():
    from flask import request

    db = get_db()
    user = resolve_user()
    name = (request.form.get("name") or "").strip()
    contract_type = (request.form.get("contract_type") or "").strip()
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
        return fail("提交的信息有误。", 422, errors)

    ext = upload.filename.rsplit(".", 1)[-1].lower()
    relative = os.path.join("templates", f"{uuid.uuid4().hex}.{ext}")
    absolute = os.path.join(current_app.config["UPLOAD_FOLDER"], relative)
    os.makedirs(os.path.dirname(absolute), exist_ok=True)
    upload.save(absolute)

    cursor = db.execute(
        """INSERT INTO contract_template
             (name, contract_type, stored_path, original_name,
              is_active, created_by, created_at)
           VALUES (?, ?, ?, ?, 1, ?, ?)""",
        (name, contract_type, relative.replace("\\", "/"),
         upload.filename, user["id"], now_str()),
    )
    db.commit()
    log_action("template", "create", object_id=cursor.lastrowid,
               detail=f"上传模板 {name}")
    return ok({"id": cursor.lastrowid}, message="模板已上传。")


@api_bp.post("/templates/<int:template_id>/toggle")
@api_role_required("legal")
def toggle_template(template_id):
    db = get_db()
    template = db.execute(
        "SELECT * FROM contract_template WHERE id = ?", (template_id,)
    ).fetchone()
    if template is None:
        return fail("模板不存在。", 404)
    new_value = 0 if template["is_active"] else 1
    db.execute(
        "UPDATE contract_template SET is_active = ? WHERE id = ?",
        (new_value, template_id),
    )
    db.commit()
    log_action("template", "update", object_id=template_id,
               detail=f"模板 {template['name']} 启用状态改为 {new_value}")
    return ok({"is_active": bool(new_value)}, message="模板状态已更新。")


@api_bp.get("/templates/<int:template_id>/download")
@api_role_required("legal")
def download_template(template_id):
    db = get_db()
    template = db.execute(
        "SELECT * FROM contract_template WHERE id = ?", (template_id,)
    ).fetchone()
    if template is None:
        return fail("模板不存在。", 404)
    absolute = os.path.join(
        current_app.config["UPLOAD_FOLDER"], template["stored_path"]
    )
    if not os.path.isfile(absolute):
        return fail("模板文件已丢失。", 404)
    ext = template["stored_path"].rsplit(".", 1)[-1].lower()
    log_action("template", "download", object_id=template_id,
               detail=f"下载模板 {template['name']}")
    return send_file(
        absolute,
        mimetype=TEMPLATE_MIME.get(ext, "application/octet-stream"),
        as_attachment=True,
        download_name=template["original_name"],
    )
