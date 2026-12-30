"""Counterparty qualification attachment endpoints."""
import os

from flask import make_response, request, send_file

from .. import counterparty_files as cp_files
from ..db import get_db
from ..file_preview import OFFICE_RENDERERS
from ..permission_catalog import user_permission_keys
from ..utils import log_action, safe_upload_path
from ._helpers import (
    allow_ticket, api_bp, api_login_required, api_permission_required, body,
    fail, ok, resolve_user,
)

INLINE_PREVIEW_EXTS = {
    "pdf", "png", "jpg", "jpeg", "gif", "webp", "bmp", "txt", "csv",
}


def _party(db, cp_id):
    return db.execute(
        "SELECT id, name FROM counterparty WHERE id = ?", (cp_id,)
    ).fetchone()


def _can_read(db, user):
    if user is None:
        return False
    return bool({"counterparty:read", "counterparty:manage"} & user_permission_keys(db, user))


def _can_manage(db, user):
    if user is None:
        return False
    return "counterparty:manage" in user_permission_keys(db, user)


@api_bp.get("/counterparties/<int:cp_id>/files")
@api_login_required
def list_party_files(cp_id):
    db = get_db()
    if not _can_read(db, resolve_user()):
        return fail("你没有权限查看该相对方的资质附件。", 403)
    if _party(db, cp_id) is None:
        return fail("相对方不存在。", 404)
    return ok({
        "items": cp_files.list_files(db, cp_id),
        "can_manage": _can_manage(db, resolve_user()),
    })


@api_bp.post("/counterparties/<int:cp_id>/files")
@api_permission_required("counterparty:manage")
def upload_party_files(cp_id):
    db = get_db()
    party = _party(db, cp_id)
    if party is None:
        return fail("相对方不存在。", 404)
    from ..validators import validate_fields
    field_errors = validate_fields(dict(request.form), labels={"remark": "文件备注"})
    if field_errors:
        return fail("提交的信息有误，请检查。", 422, field_errors)
    remark = (request.form.get("remark") or "").strip() or None
    items, error = cp_files.save_files(db, cp_id, request.files.getlist("file"), remark=remark)
    if error:
        return fail(error, 422)
    for item in items:
        log_action("counterparty_file", "upload", object_id=item["id"],
                   detail=f"相对方「{party['name']}」上传资质附件：{item['original_name']}")
    return ok({
        "items": items,
        "ids": [item["id"] for item in items],
        "count": len(items),
    }, message=f"已上传 {len(items)} 个资质附件。" if len(items) > 1 else "资质附件已上传。")


@api_bp.patch("/counterparties/<int:cp_id>/files/<int:file_id>")
@api_bp.put("/counterparties/<int:cp_id>/files/<int:file_id>")
@api_permission_required("counterparty:manage")
def rename_party_file(cp_id, file_id):
    db = get_db()
    party = _party(db, cp_id)
    if party is None:
        return fail("相对方不存在。", 404)
    payload = body()
    raw = payload.get("name")
    if raw is None:
        raw = payload.get("original_name")
    try:
        item, error = cp_files.rename_file(db, cp_id, file_id, raw)
    except (TypeError, ValueError):
        return fail("提交的信息有误。", 422)
    if error:
        return fail(error, 422)
    log_action("counterparty_file", "rename", object_id=file_id,
               detail=f"相对方「{party['name']}」附件改名为：{item['original_name']}")
    return ok(item, message=f"文件名已改为「{item['original_name']}」。")


@api_bp.delete("/counterparties/<int:cp_id>/files/<int:file_id>")
@api_permission_required("counterparty:manage")
def delete_party_file(cp_id, file_id):
    db = get_db()
    party = _party(db, cp_id)
    if party is None:
        return fail("相对方不存在。", 404)
    row, error = cp_files.soft_delete(db, cp_id, file_id)
    if error:
        return fail(error, 404)
    log_action("counterparty_file", "delete", object_id=file_id,
               detail=f"相对方「{party['name']}」删除资质附件：{row['original_name']}")
    return ok({"message": "附件已删除。"})


@api_bp.get("/counterparties/<int:cp_id>/files/<int:file_id>")
@allow_ticket("preview", lambda cp_id, file_id: f"cp:{cp_id}:{file_id}")
def download_party_file(cp_id, file_id):
    db = get_db()
    if not _can_read(db, resolve_user()):
        return fail("你没有权限下载该附件。", 403)
    if _party(db, cp_id) is None:
        return fail("相对方不存在。", 404)
    row = cp_files.get_file(db, cp_id, file_id)
    if row is None:
        return fail("文件不存在。", 404)
    absolute = safe_upload_path(row["stored_path"])
    if not absolute or not os.path.isfile(absolute):
        return fail("文件已丢失，请联系管理员。", 404)
    log_action("counterparty_file", "download", object_id=file_id,
               detail=f"下载相对方资质附件：{row['original_name']}")
    return send_file(
        absolute,
        mimetype=row["mime_type"] or "application/octet-stream",
        as_attachment=True,
        download_name=row["original_name"],
    )


@api_bp.get("/counterparties/<int:cp_id>/files/<int:file_id>/view")
@allow_ticket("preview", lambda cp_id, file_id: f"cp:{cp_id}:{file_id}")
def view_party_file(cp_id, file_id):
    """Inline preview using the same renderers as contract attachments."""
    db = get_db()
    if not _can_read(db, resolve_user()):
        return fail("你没有权限查看该附件。", 403)
    if _party(db, cp_id) is None:
        return fail("相对方不存在。", 404)
    row = cp_files.get_file(db, cp_id, file_id)
    if row is None:
        return fail("文件不存在。", 404)
    absolute = safe_upload_path(row["stored_path"])
    if not absolute or not os.path.isfile(absolute):
        return fail("文件已丢失，请联系管理员。", 404)

    name = row["original_name"] or ""
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if ext in INLINE_PREVIEW_EXTS:
        log_action("counterparty_file", "view", object_id=file_id,
                   detail=f"在线查看相对方资质附件：{name}")
        mimetype = row["mime_type"] or "application/octet-stream"
        if ext in ("txt", "csv"):
            mimetype = "text/plain; charset=utf-8"
        response = send_file(
            absolute, mimetype=mimetype, as_attachment=False, download_name=name,
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    renderer = OFFICE_RENDERERS.get(ext)
    if renderer is not None:
        html = renderer(absolute, name)
        if html is not None:
            log_action("counterparty_file", "view", object_id=file_id,
                       detail=f"在线查看相对方资质附件：{name}")
            response = make_response(html)
            response.headers["Content-Type"] = "text/html; charset=utf-8"
            response.headers["X-Content-Type-Options"] = "nosniff"
            return response

    return fail(
        "该文件格式暂不支持在线预览，请下载后查看。" if ext not in ("doc", "xls", "ppt")
        else "旧版 Office 格式暂不支持在线预览，请下载后查看。",
        422,
    )
