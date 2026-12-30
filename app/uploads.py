"""Independent (staged) file uploads.

Uploads are decoupled from form submission: selecting a file immediately
uploads it to a user-scoped staging area and returns a short-lived token.
When the contract form is saved, the backend binds those tokens to the new
contract inside the same transaction that creates the contract, reusing the
existing ``save_contract_file`` validation / versioning / quota logic.

The staging area lives under ``UPLOAD_FOLDER/_staging`` and is tracked in
``staged_upload``. Tokens are bound to the uploading user and their current
``token_version`` so a logout or password change invalidates them as well.
"""
import mimetypes
import os
import secrets
from datetime import datetime, timedelta

from werkzeug.datastructures import FileStorage

from .db import get_db
from .file_names import clean_display_name, name_from_payload
from .files import (
    MIME_BY_EXT, attachment_limits, save_contract_file, validate_contract_upload,
)
from .utils import file_sha256, now_str, safe_upload_path

STAGING_TTL_SECONDS = 2 * 3600
STAGING_CATEGORIES = ("sealed_scan", "attachment", "counterparty")


def _expiry(after_seconds=STAGING_TTL_SECONDS):
    return (datetime.now() + timedelta(seconds=after_seconds)).strftime("%Y-%m-%d %H:%M:%S")


def _remove_staged_file(relative_path):
    """Best-effort removal of one staged file from the upload root."""
    absolute = safe_upload_path(relative_path)
    if absolute and os.path.isfile(absolute):
        try:
            os.remove(absolute)
        except OSError:
            pass


def purge_expired_staged_uploads(db=None):
    """Delete expired or consumed staging records and their files."""
    db = db or get_db()
    now = now_str()
    rows = db.execute(
        "SELECT token, stored_path FROM staged_upload "
        "WHERE consumed_at IS NOT NULL OR expires_at < ?",
        (now,),
    ).fetchall()
    for row in rows:
        _remove_staged_file(row["stored_path"])
    if rows:
        db.execute(
            "DELETE FROM staged_upload WHERE consumed_at IS NOT NULL OR expires_at < ?",
            (now,),
        )
        db.commit()
    return len(rows)


def _owned_staged_row(db, token, user):
    """Fetch a live staged upload owned by ``user`` (or ``None``)."""
    row = db.execute(
        "SELECT * FROM staged_upload WHERE token = ?", (token,)
    ).fetchone()
    if row is None:
        return None
    if int(row["user_id"]) != int(user["id"]) or int(row["token_version"] or 0) != int(user["token_version"] or 0):
        return None
    if row["consumed_at"] or row["expires_at"] < now_str():
        return None
    return row


def stage_upload(storage, category, user, sort_order=0, remark=None):
    """Validate and store one file in the staging area.

    Returns ``(metadata, error_message)``. ``metadata`` carries the opaque
    ``token`` that the form later submits instead of the raw file bytes.
    """
    if category not in STAGING_CATEGORIES:
        return None, "不支持的文件类别，仅可上传盖章扫描件或附件。"
    db = get_db()
    # Counterparty qualification files use the shared attachment rules.
    validation_category = "attachment" if category == "counterparty" else category
    ext, error = validate_contract_upload(storage, validation_category, db=db)
    if error:
        return None, error

    token = secrets.token_urlsafe(24)
    relative = os.path.join("_staging", str(user["id"]), f"{token}.{ext}")
    absolute = safe_upload_path(relative)
    if not absolute:
        return None, "文件存储路径无效。"
    os.makedirs(os.path.dirname(absolute), exist_ok=True)
    storage.save(absolute)

    name = (storage.filename or "").strip()
    file_hash = file_sha256(absolute)
    file_size = os.path.getsize(absolute)
    mime = (
        MIME_BY_EXT.get(ext)
        or mimetypes.guess_type(name)[0]
        or "application/octet-stream"
    )
    now = now_str()
    clean_remark = (remark or "").strip() or None
    db.execute(
        """INSERT INTO staged_upload
             (token, user_id, token_version, file_category, original_name,
              stored_path, file_size, mime_type, file_hash, remark, sort_order,
              created_at, expires_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            token, user["id"], int(user["token_version"] or 0), category, name,
            relative.replace("\\", "/"), file_size, mime, file_hash, clean_remark,
            int(sort_order or 0), now, _expiry(),
        ),
    )
    db.commit()
    purge_expired_staged_uploads(db)
    return {
        "token": token,
        "file_category": category,
        "name": name,
        "size": file_size,
        "remark": clean_remark,
        "sort_order": int(sort_order or 0),
    }, None


def rename_staged_upload(token, user, payload):
    """Change the display name of a staged upload before its form is saved."""
    db = get_db()
    row = _owned_staged_row(db, token, user)
    if row is None:
        return None, "上传文件不存在或无权操作。"
    new_name, error = clean_display_name(name_from_payload(payload), row["original_name"])
    if error:
        return None, error
    if new_name != row["original_name"]:
        db.execute(
            "UPDATE staged_upload SET original_name = ? WHERE token = ?",
            (new_name, token),
        )
        db.commit()
    return {
        "token": token,
        "file_category": row["file_category"],
        "name": new_name,
        "size": row["file_size"],
        "remark": row["remark"],
        "sort_order": row["sort_order"],
    }, None


def discard_staged_upload(token, user):
    """Remove one staged upload owned by ``user`` (file removed from upload list)."""
    db = get_db()
    row = _owned_staged_row(db, token, user)
    if row is None:
        return False
    db.execute("DELETE FROM staged_upload WHERE token = ?", (token,))
    db.commit()
    _remove_staged_file(row["stored_path"])
    return True


def resolve_staged_tokens(db, raw_tokens, user, errors):
    """Resolve and authorize a JSON list of staged upload tokens in order.

    Returns a list of ``sqlite3.Row`` in the exact order supplied by the form
    (so sealed-scan page order follows the upload list).
    """
    if raw_tokens in (None, "", []):
        return []
    try:
        import json
        tokens = json.loads(raw_tokens) if isinstance(raw_tokens, str) else raw_tokens
    except (TypeError, ValueError):
        errors.append("上传文件标识格式无效，请重新选择文件。")
        return []
    if not isinstance(tokens, list):
        errors.append("上传文件标识格式无效，请重新选择文件。")
        return []
    tokens = [str(t).strip() for t in tokens if str(t).strip()]
    if not tokens:
        return []
    if len(tokens) != len(set(tokens)):
        errors.append("同一个上传文件不能重复绑定，请检查文件列表。")
        return []
    unique = list(dict.fromkeys(tokens))
    placeholders = ",".join("?" for _ in unique)
    rows = db.execute(
        f"SELECT * FROM staged_upload WHERE token IN ({placeholders})",
        unique,
    ).fetchall()
    by_token = {row["token"]: row for row in rows}
    now = now_str()
    version = int(user["token_version"] or 0)
    resolved = []
    for token in tokens:
        row = by_token.get(token)
        if row is None:
            errors.append("部分上传文件已失效，请重新选择文件后保存。")
            continue
        if int(row["user_id"]) != int(user["id"]) or int(row["token_version"] or 0) != version:
            errors.append("无权使用其他会话上传的文件，请重新选择文件。")
            continue
        if row["consumed_at"] or row["expires_at"] < now:
            errors.append("部分上传文件已过期或被使用，请重新选择文件。")
            continue
        resolved.append(row)
    return resolved


def _persist_staged_row(db, row, contract_id, category, file_type, remark, warnings, label):
    """Bind one staged file to a contract via the standard file service."""
    absolute = safe_upload_path(row["stored_path"])
    if not absolute or not os.path.isfile(absolute):
        warnings.append(f"{label}「{row['original_name']}」暂存文件已丢失，请重新上传。")
        return None
    try:
        with open(absolute, "rb") as handle:
            storage = FileStorage(stream=handle, filename=row["original_name"])
            file_id, error = save_contract_file(
                contract_id, storage, category, file_type, remark or row["remark"]
            )
    except OSError:
        file_id, error = None, "文件读取失败，请重新上传。"
    if error:
        warnings.append(f"{label}「{row['original_name']}」保存失败：{error}")
    db.execute("UPDATE staged_upload SET consumed_at = ? WHERE token = ?", (now_str(), row["token"]))
    db.commit()
    _remove_staged_file(row["stored_path"])
    return file_id


def bind_staged_uploads(db, rows, contract_id, warnings, sealed_label):
    """Bind resolved staged uploads to ``contract_id`` in selection order.

    Sealed scans keep the same page semantics as direct multipart uploads
    (first = ``main``, others = ``page2``, ``page3``...). Ordinary attachments
    respect the dictionary ``attachment_max_count`` with the same warning text
    as the legacy direct-upload path.
    """
    sealed = [row for row in rows if row["file_category"] == "sealed_scan"]
    attachments = [row for row in rows if row["file_category"] == "attachment"]
    for index, row in enumerate(sealed, start=1):
        file_type = "main" if index == 1 else f"page{index}"
        remark = sealed_label if index == 1 else f"{sealed_label}第 {index} 页"
        _persist_staged_row(
            db, row, contract_id, "sealed_scan", file_type, remark, warnings,
            f"第 {index} 页",
        )
    limits = attachment_limits(db)
    if len(attachments) > limits["max_count"]:
        warnings.append(f"其他附件最多 {limits['max_count']} 个，超出部分未保存。")
        attachments = attachments[:limits["max_count"]]
    for row in attachments:
        _persist_staged_row(
            db, row, contract_id, "attachment", None, None, warnings, "附件"
        )
    return len(sealed), len(attachments)


def prepare_counterparty_staged_uploads(db, rows, counterparty_id, existing_count=None):
    """Validate a batch of staged counterparty files before saving the form.

    Returns an error message if any file is missing, invalid or exceeds the
    configured attachment quota; ``None`` when all files can be bound.
    """
    from .files import validate_contract_upload

    limits = attachment_limits(db)
    existing = existing_count if existing_count is not None else db.execute(
        "SELECT COUNT(*) AS c FROM counterparty_file "
        "WHERE counterparty_id = ? AND deleted_at IS NULL",
        (counterparty_id,),
    ).fetchone()["c"]
    if existing + len(rows) > limits["max_count"]:
        return (
            f"该相对方附件上限为 {limits['max_count']} 个"
            f"（已有 {existing} 个，本次选择 {len(rows)} 个），"
            "可在数据字典「系统配置」中调整附件数量上限。"
        )
    for row in rows:
        absolute = safe_upload_path(row["stored_path"])
        if not absolute or not os.path.isfile(absolute):
            return f"暂存文件「{row['original_name']}」已丢失，请重新上传。"
        with open(absolute, "rb") as handle:
            storage = FileStorage(stream=handle, filename=row["original_name"])
            _ext, error = validate_contract_upload(storage, "attachment", db=db, limits=limits)
        if error:
            return f"「{row['original_name']}」：{error}"
    return None


def bind_counterparty_staged_uploads(db, rows, counterparty_id, warnings):
    """Persist staged counterparty files using the standard attachment service.

    Returns the list of serialized saved items.
    """
    from . import counterparty_files as cp_files

    saved = []
    for row in rows:
        absolute = safe_upload_path(row["stored_path"])
        if not absolute or not os.path.isfile(absolute):
            warnings.append(f"「{row['original_name']}」暂存文件已丢失，请重新上传。")
            continue
        try:
            with open(absolute, "rb") as handle:
                storage = FileStorage(stream=handle, filename=row["original_name"])
                items, error = cp_files.save_files(
                    db, counterparty_id, [storage], remark=row["remark"]
                )
        except OSError:
            items, error = None, "文件读取失败，请重新上传。"
        if error:
            warnings.append(f"「{row['original_name']}」保存失败：{error}")
        else:
            saved.extend(items or [])
        db.execute("UPDATE staged_upload SET consumed_at = ? WHERE token = ?", (now_str(), row["token"]))
        db.commit()
        _remove_staged_file(row["stored_path"])
    return saved
