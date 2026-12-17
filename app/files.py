"""Contract files: upload, authenticated download, versioning and soft delete."""
import os

from flask import (
    Blueprint, abort, current_app, flash, redirect, request, send_file, url_for,
)

from .db import get_db
from .permissions import (
    can_manage_contract, can_view_contract, contract_access_required,
    current_user, login_required,
)
from .utils import (
    allowed_file, file_sha256, log_action, make_stored_path, now_str,
    safe_upload_path,
)

files_bp = Blueprint("files", __name__)

MIME_BY_EXT = {
    "pdf": "application/pdf",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "png": "image/png",
}
# Minimal magic-number checks so a renamed exe cannot pass as a PDF.
MAGIC = {
    "pdf": lambda head: head.startswith(b"%PDF"),
    "jpg": lambda head: head.startswith(b"\xff\xd8\xff"),
    "jpeg": lambda head: head.startswith(b"\xff\xd8\xff"),
    "png": lambda head: head.startswith(b"\x89PNG\r\n\x1a\n"),
}


def has_current_sealed_scan(contract_id):
    """True when the contract has a live, current sealed scan."""
    row = get_db().execute(
        """SELECT 1 FROM contract_file
            WHERE contract_id = ? AND file_category = 'sealed_scan'
              AND is_current = 1 AND deleted_at IS NULL LIMIT 1""",
        (contract_id,),
    ).fetchone()
    return row is not None


def _type_clause(file_type):
    """Use COALESCE so NULL file_type compares equal in SQL."""
    value = file_type or ""
    return "COALESCE(file_type, '') = COALESCE(?, '')", value


def validate_contract_upload(storage):
    """Validate one upload (name + extension + magic bytes) -> (ext, error)."""
    if storage is None or not storage.filename:
        return None, "未选择文件。"
    if not allowed_file(storage.filename):
        return None, "文件类型不受支持，仅允许 PDF / JPG / JPEG / PNG。"

    ext = storage.filename.rsplit(".", 1)[1].lower()
    head = storage.stream.read(16)
    storage.stream.seek(0)
    if ext not in MAGIC or not MAGIC[ext](head):
        return None, "文件内容与扩展名不符，请上传有效的图片或 PDF 文件。"
    return ext, None


def save_contract_file(contract_id, storage, category, file_type=None, remark=None):
    """Persist one uploaded file and return ``(file_id, error_message)``.

    Handles UUID renaming, magic-number validation, SHA-256 and version
    numbering. ``sealed_scan`` / ``draft`` files are versioned per
    category+type (newer uploads demote older ones); ``attachment`` files are
    independent attachments, so uploading a new one never hides previous
    attachments as "history".
    """
    ext, error = validate_contract_upload(storage)
    if error:
        return None, error

    db = get_db()
    type_sql, type_value = _type_clause(file_type)
    if category == "attachment":
        version_no = 1
    else:
        version_row = db.execute(
            f"""SELECT MAX(version_no) AS max_version FROM contract_file
                 WHERE contract_id = ? AND file_category = ? AND {type_sql}""",
            (contract_id, category, type_value),
        ).fetchone()
        version_no = (version_row["max_version"] or 0) + 1
        # Demote every previous version of this category/type.
        db.execute(
            f"""UPDATE contract_file SET is_current = 0
                 WHERE contract_id = ? AND file_category = ? AND {type_sql}
                   AND deleted_at IS NULL""",
            (contract_id, category, type_value),
        )

    relative_path = make_stored_path(contract_id, storage.filename)
    abs_path = safe_upload_path(relative_path)
    if not abs_path:
        return None, "文件存储路径无效。"
    os.makedirs(os.path.dirname(abs_path), exist_ok=True)
    storage.save(abs_path)

    file_hash = file_sha256(abs_path)
    file_size = os.path.getsize(abs_path)
    cursor = db.execute(
        """INSERT INTO contract_file
             (contract_id, file_category, file_type, original_name, stored_path,
              file_size, mime_type, file_hash, version_no, is_current, remark,
              uploaded_by, uploaded_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?)""",
        (
            contract_id, category, file_type or None, storage.filename,
            relative_path.replace("\\", "/"), file_size, MIME_BY_EXT[ext],
            file_hash, version_no, remark or None, current_user()["id"], now_str(),
        ),
    )
    db.commit()
    log_action("file", "upload", object_id=cursor.lastrowid,
               contract_id=contract_id,
               detail=f"上传 {category}/{file_type or '-'}：{storage.filename} v{version_no}")
    return cursor.lastrowid, None


@files_bp.route("/contracts/<int:contract_id>/files/upload", methods=["POST"])
@login_required
def upload_file(contract_id):
    db = get_db()
    user = current_user()
    contract = db.execute(
        "SELECT * FROM contract WHERE id = ?", (contract_id,)
    ).fetchone()
    if contract is None:
        abort(404)
    if not can_view_contract(user, contract):
        abort(403)
    if user["role"] not in ("admin", "legal") and not can_manage_contract(user, contract):
        abort(403)
    if contract["status"] in ("archived", "terminated"):
        flash("合同已归档或终止，文件为只读。", "warning")
        return redirect(url_for("contracts.detail", contract_id=contract_id))

    category = request.form.get("file_category", "attachment")
    if category not in ("attachment", "sealed_scan"):
        flash("不支持的文件类别，仅可上传附件或盖章扫描件。", "danger")
        return redirect(url_for("contracts.detail", contract_id=contract_id))
    file_type = request.form.get("file_type", "").strip() or None
    if category == "sealed_scan":
        import re as _re
        if not file_type:
            file_type = "main"
        if not _re.match(r"^(main|page[1-9]\d*)$", file_type):
            flash("盖章扫描件页码类型无效。", "danger")
            return redirect(url_for("contracts.detail", contract_id=contract_id))
    else:
        file_type = None
    remark = request.form.get("remark", "").strip() or None

    _file_id, error = save_contract_file(
        contract_id, request.files.get("file"), category, file_type, remark
    )
    if error:
        flash(error, "danger")
    else:
        flash("文件已上传。", "success")
    # ``tab`` tells the detail page to reopen the files pane after the redirect.
    return redirect(url_for("contracts.detail", contract_id=contract_id, tab="files"))


@files_bp.route("/contracts/<int:contract_id>/files/<int:file_id>")
@login_required
def download_file(contract_id, file_id):
    """Download a file only after contract visibility has been verified."""
    db = get_db()
    user = current_user()
    contract = db.execute(
        "SELECT * FROM contract WHERE id = ?", (contract_id,)
    ).fetchone()
    if contract is None:
        abort(404)
    if not can_view_contract(user, contract):
        abort(403)

    file_row = db.execute(
        """SELECT * FROM contract_file
            WHERE id = ? AND contract_id = ? AND deleted_at IS NULL""",
        (file_id, contract_id),
    ).fetchone()
    if file_row is None:
        abort(404)

    abs_path = safe_upload_path(file_row["stored_path"])
    if not abs_path or not os.path.isfile(abs_path):
        abort(404)

    log_action("file", "download", object_id=file_id, contract_id=contract_id,
               detail=f"下载文件 {file_row['original_name']}")
    return send_file(
        abs_path,
        mimetype=file_row["mime_type"] or "application/octet-stream",
        as_attachment=True,
        download_name=file_row["original_name"],
    )


@files_bp.route(
    "/contracts/<int:contract_id>/files/<int:file_id>/set-current", methods=["POST"]
)
@login_required
def set_current(contract_id, file_id):
    db = get_db()
    user = current_user()
    contract = db.execute(
        "SELECT status FROM contract WHERE id = ?", (contract_id,)
    ).fetchone()
    if contract is None:
        abort(404)
    if contract["status"] in ("archived", "terminated"):
        flash("合同已归档或终止，文件为只读。", "warning")
        return redirect(url_for("contracts.detail", contract_id=contract_id))
    file_row = db.execute(
        """SELECT * FROM contract_file
            WHERE id = ? AND contract_id = ? AND deleted_at IS NULL""",
        (file_id, contract_id),
    ).fetchone()
    if file_row is None:
        abort(404)
    if file_row["file_category"] != "sealed_scan":
        flash("只有已盖章扫描件可以设为当前版本。", "warning")
        return redirect(url_for("contracts.detail", contract_id=contract_id))
    if user["role"] not in ("admin", "legal") and file_row["uploaded_by"] != user["id"]:
        abort(403)

    type_sql, type_value = _type_clause(file_row["file_type"])
    db.execute(
        f"""UPDATE contract_file SET is_current = 0
             WHERE contract_id = ? AND file_category = 'sealed_scan'
               AND {type_sql} AND id != ?""",
        (contract_id, type_value, file_id),
    )
    db.execute("UPDATE contract_file SET is_current = 1 WHERE id = ?", (file_id,))
    db.commit()
    log_action("file", "set_current", object_id=file_id, contract_id=contract_id,
               detail=f"设为当前盖章件：{file_row['original_name']}")
    flash("已设为当前版本。", "success")
    return redirect(url_for("contracts.detail", contract_id=contract_id))


@files_bp.route("/contracts/<int:contract_id>/files/<int:file_id>/delete", methods=["POST"])
@login_required
def delete_file(contract_id, file_id):
    db = get_db()
    user = current_user()
    file_row = db.execute(
        """SELECT * FROM contract_file
            WHERE id = ? AND contract_id = ? AND deleted_at IS NULL""",
        (file_id, contract_id),
    ).fetchone()
    if file_row is None:
        abort(404)
    # Per spec: uploader or admin may delete; legal cannot.
    if user["role"] != "admin" and file_row["uploaded_by"] != user["id"]:
        abort(403)
    contract = db.execute(
        "SELECT status FROM contract WHERE id = ?", (contract_id,)
    ).fetchone()
    if contract and contract["status"] in ("archived", "terminated"):
        flash("合同已归档或终止，文件为只读。", "warning")
        return redirect(url_for("contracts.detail", contract_id=contract_id))

    was_current = file_row["is_current"]
    db.execute(
        "UPDATE contract_file SET deleted_at = ?, is_current = 0 WHERE id = ?",
        (now_str(), file_id),
    )
    db.commit()
    log_action("file", "delete", object_id=file_id, contract_id=contract_id,
               detail=f"逻辑删除文件：{file_row['original_name']}")
    if was_current and file_row["file_category"] == "sealed_scan":
        flash("文件已删除，该类型暂无当前盖章件。", "warning")
    else:
        flash("文件已删除。", "success")
    return redirect(url_for("contracts.detail", contract_id=contract_id))
