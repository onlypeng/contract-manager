"""HTTP endpoints for staged (independent) file uploads."""
import os

from flask import request, send_file

from ..db import get_db
from ..utils import now_str, safe_upload_path
from ..uploads import (
    STAGING_CATEGORIES, _owned_staged_row, discard_staged_upload,
    purge_expired_staged_uploads, rename_staged_upload, stage_upload,
)
from ._helpers import (
    api_bp, api_permission_required, body, fail, ok, resolve_user,
)

STAGE_PERMS = (
    "contract:external", "contract:signed_entry", "contract:create",
    "counterparty:manage",
)


@api_bp.post("/uploads/staged")
@api_permission_required(*STAGE_PERMS)
def upload_staged():
    """Upload one file immediately on selection; return a short-lived token."""
    user = resolve_user()
    category = (request.form.get("file_category") or "sealed_scan").strip()
    if category not in STAGING_CATEGORIES:
        return fail("不支持的文件类别，仅可上传盖章扫描件或附件。", 422)
    storage = request.files.get("file")
    if storage is None or not (storage.filename or "").strip():
        return fail("未选择文件。", 422)
    try:
        sort_order = int(request.form.get("sort_order") or 0)
    except (TypeError, ValueError):
        sort_order = 0
    meta, error = stage_upload(
        storage, category, user, sort_order=sort_order,
        remark=request.form.get("remark"),
    )
    if error:
        return fail(error, 422)
    return ok(meta, message="文件已上传。")


@api_bp.patch("/uploads/staged/<token>")
@api_bp.put("/uploads/staged/<token>")
@api_permission_required(*STAGE_PERMS)
def rename_staged(token):
    """Rename the display name of a staged file before its form is saved."""
    meta, error = rename_staged_upload(token, resolve_user(), body())
    if error:
        return fail(error, 404 if "不存在" in error else 422)
    return ok(meta, message=f"文件名已改为「{meta['name']}」。")


@api_bp.get("/uploads/staged")
@api_permission_required(*STAGE_PERMS)
def list_staged():
    """List the caller's unconsumed, unexpired staged uploads."""
    db = get_db()
    user = resolve_user()
    purge_expired_staged_uploads(db)
    rows = db.execute(
        """SELECT token, file_category, original_name, file_size, remark,
                  sort_order, created_at
             FROM staged_upload
            WHERE user_id = ? AND token_version = ? AND consumed_at IS NULL
              AND expires_at >= ?
            ORDER BY sort_order, rowid""",
        (user["id"], int(user["token_version"] or 0), now_str()),
    ).fetchall()
    return ok([dict(row) for row in rows])


@api_bp.get("/uploads/staged/<token>/download")
@api_permission_required(*STAGE_PERMS)
def download_staged(token):
    """Download a staged file before it is bound to a saved record."""
    db = get_db()
    row = _owned_staged_row(db, token, resolve_user())
    if row is None:
        return fail("上传文件不存在或无权操作。", 404)
    absolute = safe_upload_path(row["stored_path"])
    if not absolute or not os.path.isfile(absolute):
        return fail("文件已丢失，请重新上传。", 404)
    return send_file(
        absolute,
        mimetype=row["mime_type"] or "application/octet-stream",
        as_attachment=True,
        download_name=row["original_name"],
    )


@api_bp.delete("/uploads/staged/<token>")
@api_permission_required(*STAGE_PERMS)
def delete_staged(token):
    """Discard a staged upload (when the user removes it before saving)."""
    user = resolve_user()
    if not discard_staged_upload(token, user):
        return fail("上传文件不存在或无权操作。", 404)
    return ok({"message": "已移除上传文件。"})
