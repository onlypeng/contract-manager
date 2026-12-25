"""HTTP endpoints for staged (independent) file uploads."""
from flask import request

from ..db import get_db
from ..utils import now_str
from ..uploads import (
    STAGING_CATEGORIES, discard_staged_upload, purge_expired_staged_uploads,
    stage_upload,
)
from ._helpers import (
    api_bp, api_permission_required, fail, ok, resolve_user,
)

STAGE_PERMS = ("contract:external", "contract:signed_entry", "contract:create")


@api_bp.post("/uploads/staged")
@api_permission_required(*STAGE_PERMS)
def upload_staged():
    """Upload one file immediately on selection; return a short-lived token."""
    db = get_db()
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
    meta, error = stage_upload(storage, category, user, sort_order=sort_order)
    if error:
        return fail(error, 422)
    return ok(meta, message="文件已上传。")


@api_bp.get("/uploads/staged")
@api_permission_required(*STAGE_PERMS)
def list_staged():
    """List the caller's unconsumed, unexpired staged uploads."""
    db = get_db()
    user = resolve_user()
    purge_expired_staged_uploads(db)
    rows = db.execute(
        """SELECT token, file_category, original_name, file_size, sort_order, created_at
             FROM staged_upload
            WHERE user_id = ? AND token_version = ? AND consumed_at IS NULL
              AND expires_at >= ?
            ORDER BY sort_order, rowid""",
        (user["id"], int(user["token_version"] or 0), now_str()),
    ).fetchall()
    return ok([dict(row) for row in rows])


@api_bp.delete("/uploads/staged/<token>")
@api_permission_required(*STAGE_PERMS)
def delete_staged(token):
    """Discard a staged upload (when the user removes it before saving)."""
    user = resolve_user()
    if not discard_staged_upload(token, user):
        return fail("上传文件不存在或无权操作。", 404)
    return ok({"message": "已移除上传文件。"})
