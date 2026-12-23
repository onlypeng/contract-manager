"""Contract files: upload, authenticated download, versioning and soft delete."""
import mimetypes
import os

from flask import (
    Blueprint, abort, current_app, flash, redirect, request, send_file, url_for,
)

from .db import get_db
from .dictionaries import active_dict_values, dict_default, dict_options
from .system_config import get_int_config
from .permissions import (
    can_manage_contract, can_view_contract, contract_access_required,
    current_user, login_required,
)
from .utils import (
    allowed_file, file_sha256, log_action, make_stored_path, now_str,
    safe_upload_path,
)


MIME_BY_EXT = {
    "pdf": "application/pdf",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "png": "image/png",
    "gif": "image/gif",
    "webp": "image/webp",
    "bmp": "image/bmp",
    "doc": "application/msword",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xls": "application/vnd.ms-excel",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "ppt": "application/vnd.ms-powerpoint",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "csv": "text/csv",
    "txt": "text/plain; charset=utf-8",
    "zip": "application/zip",
    "rar": "application/vnd.rar",
    "7z": "application/x-7z-compressed",
}

# Minimal magic-number checks so a renamed executable cannot masquerade as a
# document/image/archive. Legacy text formats (txt/csv) have no signature.
_ZIP = lambda head: head.startswith((b"PK\x03\x04", b"PK\x05\x06"))
_OLE = lambda head: head.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1")
MAGIC = {
    "pdf": lambda head: head.startswith(b"%PDF"),
    "jpg": lambda head: head.startswith(b"\xff\xd8\xff"),
    "jpeg": lambda head: head.startswith(b"\xff\xd8\xff"),
    "png": lambda head: head.startswith(b"\x89PNG\r\n\x1a\n"),
    "gif": lambda head: head.startswith((b"GIF87a", b"GIF89a")),
    "bmp": lambda head: head.startswith(b"BM"),
    "webp": lambda head: len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP",
    "zip": _ZIP,
    "docx": _ZIP,
    "xlsx": _ZIP,
    "pptx": _ZIP,
    "rar": lambda head: head.startswith(b"Rar!\x1a\x07"),
    "7z": lambda head: head.startswith(b"7z\xbc\xaf\x27\x1c"),
    "doc": _OLE,
    "xls": _OLE,
    "ppt": _OLE,
}

DEFAULT_ATTACHMENT_EXTENSIONS = (
    "pdf", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "csv", "txt",
    "zip", "rar", "7z", "png", "jpg", "jpeg", "gif", "webp", "bmp",
)
ATTACHMENT_MAX_COUNT_FALLBACK = 20
ATTACHMENT_MAX_SIZE_MB_FALLBACK = 20
CONTRACT_MAX_SIZE_MB_FALLBACK = 500
# Non-attachment uploads (sealed scans, supplements, template bodies) keep a
# fixed per-file cap even though Flask's body ceiling is higher for batches.
STRICT_UPLOAD_MAX_BYTES = 20 * 1024 * 1024


def _positive_int(raw, fallback):
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        return fallback
    return value if value > 0 else fallback


def attachment_extensions(db):
    """Active extensions allowed for ordinary attachments (字典 attachment_ext)."""
    values = {
        str(value).strip().lower().lstrip(".")
        for value in active_dict_values(db, "attachment_ext")
        if str(value).strip()
    }
    values.discard("")
    return values or set(DEFAULT_ATTACHMENT_EXTENSIONS)


def attachment_limits(db):
    """Current attachment rules read from 数据字典 → 系统配置 (with fallbacks)."""
    extensions = attachment_extensions(db)
    max_count = get_int_config(db, "attachment_max_count", minimum=1, maximum=5000)
    max_size_mb = get_int_config(db, "attachment_max_size_mb", minimum=1, maximum=1024)
    ordered = sorted(extensions)
    return {
        "extensions": ordered,
        "max_count": max_count,
        "max_size_mb": max_size_mb,
        "max_size_bytes": max_size_mb * 1024 * 1024,
        "accept": ",".join("." + ext for ext in ordered),
    }


DEFAULT_SEALED_EXTENSIONS = ("pdf", "jpg", "jpeg", "png")


def sealed_scan_limits(db):
    """Allowed upload formats for stamped/sealed contract files (字典)."""
    rows = dict_options(db, "sealed_scan_ext")
    extensions = [
        str(row["value"]).strip().lower().lstrip(".")
        for row in rows
        if str(row.get("value") or "").strip()
    ]
    if not extensions:
        extensions = list(DEFAULT_SEALED_EXTENSIONS)
    return {
        "extensions": extensions,
        "accept": ",".join("." + ext for ext in extensions),
    }


def sealed_scan_extensions(db):
    return set(sealed_scan_limits(db)["extensions"])


def contract_file_limits(db):
    """Per-contract total file size cap (0 = unlimited)."""
    max_size_mb = get_int_config(db, "contract_max_size_mb", minimum=0, maximum=10240)
    return {
        "max_size_mb": max_size_mb,
        "max_size_bytes": max_size_mb * 1024 * 1024,
    }


def storage_size(storage):
    return _stream_size(storage) if storage is not None else 0


def _stream_size(storage):
    stream = storage.stream
    stream.seek(0, os.SEEK_END)
    size = stream.tell()
    stream.seek(0)
    return size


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


def validate_contract_upload(storage, category="attachment", db=None, limits=None):
    """Validate one upload -> ``(ext, error_message)``.

    Ordinary attachments follow the dictionary rules (allowed extensions,
    per-file size); sealed scans / drafts / supplements remain restricted to
    PDF/JPG/PNG with strict magic checks and a fixed 20 MiB cap.
    """
    if storage is None or not (storage.filename or "").strip():
        return None, "未选择文件。"
    filename = storage.filename.strip()
    if "." not in filename:
        return None, "文件缺少扩展名，无法识别类型。"
    ext = filename.rsplit(".", 1)[1].lower()

    if category == "attachment":
        if db is None:
            db = get_db()
        limits = limits or attachment_limits(db)
        if ext not in limits["extensions"]:
            return None, (
                f"「{filename}」格式不受支持，允许的类型："
                + " / ".join(limits["extensions"])
                + "。可在数据字典「附件允许类型」中调整。"
            )
        size = _stream_size(storage)
        if size <= 0:
            return None, f"「{filename}」内容为空。"
        if size > limits["max_size_bytes"]:
            return None, (
                f"「{filename}」大小 {size / 1024 / 1024:.1f}MB，超过单个附件上限 "
                f"{limits['max_size_mb']}MB（可在数据字典「系统配置」中调整附件大小上限）。"
            )
        checker = MAGIC.get(ext)
        if checker:
            head = storage.stream.read(16)
            storage.stream.seek(0)
            if not checker(head):
                return None, f"「{filename}」内容与扩展名不符，请上传有效的文件。"
        else:
            storage.stream.seek(0)
        return ext, None

    if category == "sealed_scan":
        if db is None:
            db = get_db()
        extensions = sealed_scan_extensions(db)
        if ext not in extensions:
            return None, (
                f"「{filename}」格式不受支持，盖章合同文件允许的格式："
                + " / ".join(sorted(ext.upper() for ext in extensions))
                + "。可在数据字典「合同文件上传类型」中调整。"
            )
        size = _stream_size(storage)
        if size <= 0:
            return None, "文件内容为空。"
        if size > STRICT_UPLOAD_MAX_BYTES:
            return None, "单个文件不能超过 20MB。"
        checker = MAGIC.get(ext)
        if checker:
            head = storage.stream.read(16)
            storage.stream.seek(0)
            if not checker(head):
                return None, f"「{filename}」内容与扩展名不符，请上传有效的文件。"
        else:
            storage.stream.seek(0)
        return ext, None

    if not allowed_file(filename):
        return None, "文件类型不受支持，仅允许 PDF / JPG / JPEG / PNG。"
    size = _stream_size(storage)
    if size <= 0:
        return None, "文件内容为空。"
    if size > STRICT_UPLOAD_MAX_BYTES:
        return None, "单个文件不能超过 20MB。"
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
    db = get_db()
    ext, error = validate_contract_upload(storage, category, db=db)
    if error:
        return None, error
    incoming_size = _stream_size(storage)

    if category == "attachment":
        limit_count = attachment_limits(db)["max_count"]
        current_count = db.execute(
            "SELECT COUNT(*) AS c FROM contract_file "
            "WHERE contract_id = ? AND file_category = 'attachment' "
            "AND deleted_at IS NULL",
            (contract_id,),
        ).fetchone()["c"]
        if current_count >= limit_count:
            return None, (
                f"该合同普通附件已达上限 {limit_count} 个"
                "（可在数据字典「系统配置」中调整附件数量上限）。"
            )

    size_limit = contract_file_limits(db)
    if size_limit["max_size_bytes"] > 0:
        current_total = db.execute(
            "SELECT COALESCE(SUM(file_size), 0) AS total FROM contract_file "
            "WHERE contract_id = ? AND deleted_at IS NULL",
            (contract_id,),
        ).fetchone()["total"] or 0
        if current_total + incoming_size > size_limit["max_size_bytes"]:
            return None, (
                f"该合同文件总大小将超过上限 {size_limit['max_size_mb']}MB"
                "（可在数据字典「系统配置」中调整合同大小上限）。"
            )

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
            relative_path.replace("\\", "/"), file_size,
            MIME_BY_EXT.get(ext) or mimetypes.guess_type(storage.filename)[0]
            or "application/octet-stream",
            file_hash, version_no, remark or None, current_user()["id"], now_str(),
        ),
    )
    db.commit()
    log_action("file", "upload", object_id=cursor.lastrowid,
               contract_id=contract_id,
               detail=f"上传 {category}/{file_type or '-'}：{storage.filename} v{version_no}")
    return cursor.lastrowid, None


