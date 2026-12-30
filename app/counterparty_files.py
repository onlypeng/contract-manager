"""Counterparty qualification attachments (upload, rename, soft delete).

Reuses the contract attachment validation rules (dictionary-driven extensions,
per-file size limit and magic-number checks) while keeping files isolated under
``counterparty_<id>/`` and allowing the displayed filename to be changed
without touching the UUID-based physical file.
"""
import mimetypes
import os

from .file_names import (
    BAD_NAME_CHARS, MAX_DISPLAY_NAME, clean_display_name, split_ext,
)
from .files import MIME_BY_EXT, attachment_limits, validate_contract_upload
from .permissions import current_user
from .utils import file_sha256, make_stored_path, now_str, safe_upload_path


def _extension(filename):
    return split_ext(filename)[1]


def serialize(row):
    """Public representation of one attachment (no internal storage details)."""
    return {
        "id": row["id"],
        "counterparty_id": row["counterparty_id"],
        "original_name": row["original_name"],
        "file_size": row["file_size"],
        "mime_type": row["mime_type"],
        "remark": row["remark"],
        "uploaded_by": row["uploaded_by"],
        "uploader_name": row["uploader_name"] if "uploader_name" in row.keys() else None,
        "uploaded_at": row["uploaded_at"],
        "updated_at": row["updated_at"],
    }


def list_files(db, counterparty_id):
    rows = db.execute(
        """SELECT f.*, u.display_name AS uploader_name
             FROM counterparty_file f
             LEFT JOIN user u ON u.id = f.uploaded_by
            WHERE f.counterparty_id = ? AND f.deleted_at IS NULL
            ORDER BY f.uploaded_at DESC, f.id DESC""",
        (counterparty_id,),
    ).fetchall()
    return [serialize(row) for row in rows]


def get_file(db, counterparty_id, file_id):
    return db.execute(
        """SELECT * FROM counterparty_file
            WHERE id = ? AND counterparty_id = ? AND deleted_at IS NULL""",
        (file_id, counterparty_id),
    ).fetchone()


def save_files(db, counterparty_id, storages, remark=None):
    """Validate the whole batch, then persist each file.

    Returns ``(serialized_items, error_message)``.
    """
    uploads = [item for item in storages if item is not None and (item.filename or "").strip()]
    if not uploads:
        return None, "未选择文件。"
    limits = attachment_limits(db)
    existing = db.execute(
        "SELECT COUNT(*) AS c FROM counterparty_file "
        "WHERE counterparty_id = ? AND deleted_at IS NULL",
        (counterparty_id,),
    ).fetchone()["c"]
    if existing + len(uploads) > limits["max_count"]:
        return None, (
            f"该相对方附件上限为 {limits['max_count']} 个"
            f"（已有 {existing} 个，本次选择 {len(uploads)} 个），"
            "可在数据字典「系统配置」中调整附件数量上限。"
        )
    # Validate every file before writing anything to disk.
    for index, item in enumerate(uploads, start=1):
        _ext, error = validate_contract_upload(item, "attachment", db=db, limits=limits)
        if error:
            prefix = f"第 {index} 个文件（{item.filename}）：" if len(uploads) > 1 else ""
            return None, prefix + error

    user = current_user()
    now = now_str()
    saved_ids = []
    for item in uploads:
        ext = _extension(item.filename)
        relative_path = make_stored_path(f"counterparty_{counterparty_id}", item.filename)
        abs_path = safe_upload_path(relative_path)
        if not abs_path:
            return None, "文件存储路径无效。"
        os.makedirs(os.path.dirname(abs_path), exist_ok=True)
        item.save(abs_path)
        cursor = db.execute(
            """INSERT INTO counterparty_file
                 (counterparty_id, original_name, stored_path, file_size, mime_type,
                  file_hash, remark, uploaded_by, uploaded_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                counterparty_id, item.filename.strip(),
                relative_path.replace("\\", "/"), os.path.getsize(abs_path),
                MIME_BY_EXT.get(ext) or mimetypes.guess_type(item.filename)[0]
                or "application/octet-stream",
                file_sha256(abs_path), remark or None,
                user["id"], now, now,
            ),
        )
        saved_ids.append(cursor.lastrowid)
    db.commit()
    rows = db.execute(
        """SELECT f.*, u.display_name AS uploader_name
             FROM counterparty_file f
             LEFT JOIN user u ON u.id = f.uploaded_by
            WHERE f.id IN (%s) ORDER BY f.id""" % ",".join("?" for _ in saved_ids),
        saved_ids,
    ).fetchall()
    return [serialize(row) for row in rows], None


def rename_file(db, counterparty_id, file_id, raw_name):
    """Rename the displayed filename; the underlying file is never moved."""
    row = get_file(db, counterparty_id, file_id)
    if row is None:
        return None, "文件不存在。"
    new_name, error = clean_display_name(raw_name, row["original_name"])
    if error:
        return None, error
    if new_name == row["original_name"]:
        return serialize(row), None
    db.execute(
        "UPDATE counterparty_file SET original_name = ?, updated_at = ? WHERE id = ?",
        (new_name, now_str(), file_id),
    )
    db.commit()
    updated = get_file(db, counterparty_id, file_id)
    return serialize(updated), None


def soft_delete(db, counterparty_id, file_id):
    row = get_file(db, counterparty_id, file_id)
    if row is None:
        return None, "文件不存在。"
    db.execute(
        "UPDATE counterparty_file SET deleted_at = ? WHERE id = ?",
        (now_str(), file_id),
    )
    db.commit()
    return row, None
