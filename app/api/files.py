"""Contract file upload, download and version management."""
import os

from flask import current_app, make_response, request, send_file

from ..db import get_db
from ..file_names import clean_display_name, name_from_payload
from ..file_preview import OFFICE_RENDERERS
from ..files import (
    _type_clause, attachment_limits, contract_file_limits, save_contract_file,
    storage_size, validate_contract_upload,
)
from ..permission_catalog import CONTRACT_READ_PERMS, has_permission
from ..permissions import can_manage_contract_files, can_view_contract
from ..utils import log_action, now_str, safe_upload_path
from ..supplements import can_manage_supplements
from ._helpers import (
    allow_ticket, api_bp, api_permission_required, body, fail, ok, resolve_user,
)


def _load(contract_id, file_id):
    db = get_db()
    row = db.execute(
        """SELECT * FROM contract_file
            WHERE id = ? AND contract_id = ? AND deleted_at IS NULL""",
        (file_id, contract_id),
    ).fetchone()
    return db, row


def _load_contract(contract_id):
    return get_db().execute(
        "SELECT * FROM contract WHERE id = ?", (contract_id,)
    ).fetchone()


def _can_write_contract_files(db, user, contract):
    """Overlay rule shared by set-current / delete / upload.

    Owners / admins / contract_manage_all holders need the global
    contract_manage_files key; managers pass when their grant carries the files
    capability.
    Uploader identity alone never grants write access after rights are revoked.
    """
    return can_manage_contract_files(db, user, contract)


@api_bp.post("/contracts/<int:contract_id>/files")
@api_permission_required(*CONTRACT_READ_PERMS)
def upload_file(contract_id):
    db = get_db()
    user = resolve_user()
    contract = db.execute(
        "SELECT * FROM contract WHERE id = ?", (contract_id,)
    ).fetchone()
    if contract is None:
        return fail("合同不存在。", 404)
    if not can_view_contract(user, contract):
        return fail("你没有权限访问这份合同。", 403)
    if not _can_write_contract_files(db, user, contract):
        return fail("你没有权限上传文件。", 403)
    if contract["status"] in ("archived", "terminated"):
        return fail("合同已归档或终止，文件为只读。", 409)

    category = (request.form.get("file_category") or "attachment").strip()
    # ``draft`` is server-managed only (template body archive); accepting it
    # from clients would let a hand-made PDF be frozen as the signed body.
    if category not in ("attachment", "sealed_scan"):
        return fail("不支持的文件类别，仅可上传附件或盖章扫描件。", 422)
    file_type = (request.form.get("file_type") or "").strip() or None
    if category == "sealed_scan":
        import re as _re
        if not file_type:
            file_type = "main"
        if not _re.match(r"^(main|page[1-9]\d*)$", file_type):
            return fail("盖章扫描件页码类型无效。", 422)
    else:
        file_type = None
    remark = (request.form.get("remark") or "").strip() or None
    from ..validators import validate_fields
    field_errors = validate_fields(dict(request.form), labels={"remark": "文件备注"})
    if field_errors:
        return fail("提交的信息有误，请检查。", 422, field_errors)

    if category == "attachment":
        uploads = [
            item for item in request.files.getlist("file")
            if item is not None and item.filename
        ]
        if not uploads:
            return fail("未选择文件。", 422)
        limits = attachment_limits(db)
        if len(uploads) > limits["max_count"]:
            return fail(
                f"一次最多上传 {limits['max_count']} 个附件，请分批上传"
                "（可在数据字典「系统配置」中调整附件数量上限）。",
                422,
            )
        # Validate the whole batch before persisting anything so a bad file
        # never leaves a half-uploaded selection behind.
        for index, item in enumerate(uploads, start=1):
            _ext, error = validate_contract_upload(
                item, "attachment", db=db, limits=limits
            )
            if error:
                prefix = f"第 {index} 个文件（{item.filename}）：" if len(uploads) > 1 else ""
                return fail(prefix + error, 422)
        existing_attachments = db.execute(
            "SELECT COUNT(*) AS c FROM contract_file "
            "WHERE contract_id = ? AND file_category = 'attachment' "
            "AND deleted_at IS NULL",
            (contract_id,),
        ).fetchone()["c"]
        if existing_attachments + len(uploads) > limits["max_count"]:
            return fail(
                f"该合同普通附件上限为 {limits['max_count']} 个"
                f"（已有 {existing_attachments} 个，本次选择 {len(uploads)} 个），"
                "可在数据字典「系统配置」中调整附件数量上限。",
                422,
            )
        size_limit = contract_file_limits(db)
        if size_limit["max_size_bytes"] > 0:
            existing_total = db.execute(
                "SELECT COALESCE(SUM(file_size), 0) AS total FROM contract_file "
                "WHERE contract_id = ? AND deleted_at IS NULL",
                (contract_id,),
            ).fetchone()["total"] or 0
            incoming_total = sum(storage_size(item) for item in uploads)
            if existing_total + incoming_total > size_limit["max_size_bytes"]:
                return fail(
                    f"该合同文件总大小将超过上限 {size_limit['max_size_mb']}MB"
                    "（可在数据字典「系统配置」中调整合同大小上限）。",
                    422,
                )
        file_ids = []
        for item in uploads:
            file_id, error = save_contract_file(
                contract_id, item, category, None, remark
            )
            if error:
                return fail(f"{item.filename}：{error}", 422)
            file_ids.append(file_id)
        message = (
            f"已上传 {len(file_ids)} 个附件。"
            if len(file_ids) > 1 else "文件已上传。"
        )
        return ok({"id": file_ids[0], "ids": file_ids, "count": len(file_ids)},
                  message=message)

    file_id, error = save_contract_file(
        contract_id, request.files.get("file"), category, file_type, remark
    )
    if error:
        return fail(error, 422)
    return ok({"id": file_id, "ids": [file_id], "count": 1}, message="文件已上传。")


@api_bp.get("/contracts/<int:contract_id>/files/<int:file_id>")
@allow_ticket("preview", lambda contract_id, file_id: f"f:{contract_id}:{file_id}")
def download_file(contract_id, file_id):
    db = get_db()
    user = resolve_user()
    contract = db.execute(
        "SELECT * FROM contract WHERE id = ?", (contract_id,)
    ).fetchone()
    if contract is None:
        return fail("合同不存在。", 404)
    if not can_view_contract(user, contract):
        return fail("你没有权限下载该文件。", 403)

    db, row = _load(contract_id, file_id)
    if row is None:
        return fail("文件不存在。", 404)
    absolute = safe_upload_path(row["stored_path"])
    if not absolute or not os.path.isfile(absolute):
        return fail("文件已丢失，请联系管理员。", 404)
    log_action("file", "download", object_id=file_id, contract_id=contract_id,
               detail=f"下载文件：{row['original_name']}")
    return send_file(
        absolute,
        mimetype=row["mime_type"] or "application/octet-stream",
        as_attachment=True,
        download_name=row["original_name"],
    )


INLINE_PREVIEW_EXTS = {
    "pdf", "png", "jpg", "jpeg", "gif", "webp", "bmp", "txt", "csv",
}


@api_bp.get("/contracts/<int:contract_id>/files/<int:file_id>/view")
@allow_ticket("preview", lambda contract_id, file_id: f"f:{contract_id}:{file_id}")
def view_file(contract_id, file_id):
    """Inline preview of an uploaded contract file (no ``attachment`` header).

    PDF / images / plain text are served as-is; DOCX / XLSX / PPTX are
    converted to a safe HTML page. Other formats tell the user to download,
    because browsers cannot render them reliably.
    """
    db = get_db()
    user = resolve_user()
    contract = db.execute(
        "SELECT * FROM contract WHERE id = ?", (contract_id,)
    ).fetchone()
    if contract is None:
        return fail("合同不存在。", 404)
    if not can_view_contract(user, contract):
        return fail("你没有权限查看该文件。", 403)

    db, row = _load(contract_id, file_id)
    if row is None:
        return fail("文件不存在。", 404)
    absolute = safe_upload_path(row["stored_path"])
    if not absolute or not os.path.isfile(absolute):
        return fail("文件已丢失，请联系管理员。", 404)

    name = row["original_name"] or ""
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""

    if ext in INLINE_PREVIEW_EXTS:
        log_action("file", "view", object_id=file_id, contract_id=contract_id,
                   detail=f"在线查看文件：{name}")
        mimetype = row["mime_type"] or "application/octet-stream"
        if ext in ("txt", "csv"):
            # Force text/plain so the browser renders it instead of downloading.
            mimetype = "text/plain; charset=utf-8"
        response = send_file(
            absolute,
            mimetype=mimetype,
            as_attachment=False,
            download_name=name,
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    renderer = OFFICE_RENDERERS.get(ext)
    if renderer is not None:
        html = renderer(absolute, name)
        if html is not None:
            log_action("file", "view", object_id=file_id,
                       contract_id=contract_id,
                       detail=f"在线查看文件：{name}")
            response = make_response(html)
            response.headers["Content-Type"] = "text/html; charset=utf-8"
            response.headers["X-Content-Type-Options"] = "nosniff"
            return response

    return fail(
        "该文件格式暂不支持在线预览，请下载后查看。" if ext not in ("doc", "xls", "ppt")
        else "旧版 Office 格式暂不支持在线预览，请下载后查看。",
        422,
    )


@api_bp.post("/contracts/<int:contract_id>/files/<int:file_id>/set-current")
@api_permission_required(*CONTRACT_READ_PERMS)
def set_current(contract_id, file_id):
    db = get_db()
    user = resolve_user()
    contract = _load_contract(contract_id)
    if contract is None:
        return fail("合同不存在。", 404)
    if not can_view_contract(user, contract):
        return fail("你没有权限访问这份合同。", 403)
    if not _can_write_contract_files(db, user, contract):
        return fail("你没有权限修改该文件。", 403)
    if contract["status"] in ("archived", "terminated"):
        return fail("合同已归档或终止，文件为只读。", 409)

    db, row = _load(contract_id, file_id)
    if row is None:
        return fail("文件不存在。", 404)
    if row["file_category"] != "sealed_scan":
        return fail("只有已盖章扫描件可以设为当前版本。", 409)

    type_sql, type_value = _type_clause(row["file_type"])
    db.execute(
        f"""UPDATE contract_file SET is_current = 0
             WHERE contract_id = ? AND file_category = 'sealed_scan'
               AND {type_sql} AND id != ?""",
        (contract_id, type_value, file_id),
    )
    db.execute("UPDATE contract_file SET is_current = 1 WHERE id = ?", (file_id,))
    db.commit()
    log_action("file", "set_current", object_id=file_id, contract_id=contract_id,
               detail=f"设为当前盖章件：{row['original_name']}")
    return ok({"message": "已设为当前版本。"})


@api_bp.patch("/contracts/<int:contract_id>/files/<int:file_id>")
@api_bp.put("/contracts/<int:contract_id>/files/<int:file_id>")
@api_permission_required(*CONTRACT_READ_PERMS)
def rename_file(contract_id, file_id):
    """Change the displayed filename of an uploaded contract file.

    The physical UUID file and its extension are never touched. System-generated
    body drafts are excluded because their names identify the frozen version.
    """
    db = get_db()
    user = resolve_user()
    contract = _load_contract(contract_id)
    if contract is None:
        return fail("合同不存在。", 404)
    if not can_view_contract(user, contract):
        return fail("你没有权限访问这份合同。", 403)
    if not _can_write_contract_files(db, user, contract):
        return fail("你没有权限修改该文件。", 403)
    if contract["status"] in ("archived", "terminated"):
        return fail("合同已归档或终止，文件为只读。", 409)
    db, row = _load(contract_id, file_id)
    if row is None:
        return fail("文件不存在。", 404)
    if row["file_category"] == "draft":
        return fail("合同正文版本由系统自动生成，不能改名。", 409)
    if row["file_category"] == "supplement" and not can_manage_supplements(user, contract):
        return fail("你没有权限修改补充协议附件。", 403)

    new_name, error = clean_display_name(name_from_payload(body()), row["original_name"])
    if error:
        return fail(error, 422)
    if new_name != row["original_name"]:
        db.execute(
            "UPDATE contract_file SET original_name = ? WHERE id = ?",
            (new_name, file_id),
        )
        db.commit()
        log_action("file", "rename", object_id=file_id, contract_id=contract_id,
                   detail=f"文件改名：{row['original_name']} → {new_name}")
    return ok(
        {"id": file_id, "original_name": new_name},
        message=f"文件名已改为「{new_name}」。",
    )


@api_bp.delete("/contracts/<int:contract_id>/files/<int:file_id>")
@api_permission_required(*CONTRACT_READ_PERMS)
def delete_file(contract_id, file_id):
    db = get_db()
    user = resolve_user()
    contract = _load_contract(contract_id)
    if contract is None:
        return fail("合同不存在。", 404)
    if not can_view_contract(user, contract):
        return fail("你没有权限访问这份合同。", 403)
    if not _can_write_contract_files(db, user, contract):
        return fail("你没有权限删除该文件。", 403)
    if contract["status"] in ("archived", "terminated"):
        return fail("合同已归档或终止，文件为只读。", 409)
    db, row = _load(contract_id, file_id)
    if row is None:
        return fail("文件不存在。", 404)

    was_current = row["is_current"]
    db.execute(
        "UPDATE contract_file SET deleted_at = ?, is_current = 0 WHERE id = ?",
        (now_str(), file_id),
    )
    db.commit()
    log_action("file", "delete", object_id=file_id, contract_id=contract_id,
               detail=f"逻辑删除文件：{row['original_name']}")
    message = ("文件已删除，该类型暂无当前盖章件。"
               if was_current and row["file_category"] == "sealed_scan"
               else "文件已删除。")
    return ok({"message": message})


# ---------------------------------------------------------------------------
# Contract body versions
# ---------------------------------------------------------------------------
@api_bp.get("/contracts/<int:contract_id>/body-versions")
@api_permission_required(*CONTRACT_READ_PERMS)
def body_versions(contract_id):
    """List archived body drafts (auto-generated PDFs) oldest first.

    Bodies are stored as ``file_category='draft', file_type='main'``. The one
    frozen at approval is the version that was actually signed; later drafts
    are new working versions.
    """
    db = get_db()
    user = resolve_user()
    contract = db.execute(
        "SELECT * FROM contract WHERE id = ?", (contract_id,)
    ).fetchone()
    if contract is None:
        return fail("合同不存在。", 404)
    if not can_view_contract(user, contract):
        return fail("你没有权限查看这份合同。", 403)
    rows = db.execute(
        """SELECT f.*, u.display_name AS uploader_name
             FROM contract_file f
             LEFT JOIN user u ON u.id = f.uploaded_by
            WHERE f.contract_id = ? AND f.file_category = 'draft'
              AND COALESCE(f.file_type, '') = 'main'
              AND f.deleted_at IS NULL
            ORDER BY f.version_no DESC, f.id DESC""",
        (contract_id,),
    ).fetchall()
    items = []
    for row in rows:
        item = dict(row)
        item["frozen"] = bool(row["frozen_at"])
        item["current"] = bool(row["is_current"])
        # Internal storage details are never needed by the browser.
        item.pop("stored_path", None)
        item.pop("file_hash", None)
        items.append(item)
    frozen = next((i for i in items if i["frozen"]), None)
    return ok({
        "items": items,
        "frozen_id": frozen["id"] if frozen else None,
        "total": len(items),
    })


@api_bp.get("/contracts/<int:contract_id>/body-versions/<int:file_id>/view")
@allow_ticket("preview", lambda contract_id, file_id: f"b:{contract_id}:{file_id}")
def view_body_version(contract_id, file_id):
    """Inline body PDF for preview (no attachment header)."""
    db = get_db()
    user = resolve_user()
    contract = db.execute(
        "SELECT * FROM contract WHERE id = ?", (contract_id,)
    ).fetchone()
    if contract is None:
        return fail("合同不存在。", 404)
    if not can_view_contract(user, contract):
        return fail("你没有权限查看该文件。", 403)
    db, row = _load(contract_id, file_id)
    if row is None:
        return fail("文件不存在。", 404)
    if row["file_category"] != "draft" or (row["file_type"] or "") != "main":
        return fail("该文件不是合同正文版本。", 409)
    absolute = safe_upload_path(row["stored_path"])
    if not absolute or not os.path.isfile(absolute):
        return fail("文件已丢失，请联系管理员。", 404)
    log_action("file", "view", object_id=file_id, contract_id=contract_id,
               detail=f"预览正文版本：{row['original_name']}")
    return send_file(
        absolute,
        mimetype=row["mime_type"] or "application/pdf",
        as_attachment=False,
        download_name=row["original_name"],
    )
