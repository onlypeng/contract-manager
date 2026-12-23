"""Contract template upload and activation management."""
import json
import os
import uuid

from flask import (
    Blueprint, abort, current_app, flash, redirect, render_template,
    request, send_file, url_for,
)

from .db import get_db
from .dictionaries import active_dict_values, dict_options
from .permissions import current_user, role_required
from .utils import log_action, now_str, safe_upload_path


TEMPLATE_EXTS = {"pdf", "doc", "docx"}
TEMPLATE_MIME = {
    "pdf": "application/pdf",
    "doc": "application/msword",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}
# Minimal magic checks so a renamed executable cannot be stored as a template.
# DOC is an OLE2 compound file, DOCX is a ZIP container, PDF has a fixed header.
TEMPLATE_MAGIC = {
    "pdf": lambda head: head.startswith(b"%PDF"),
    "doc": lambda head: head.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"),
    "docx": lambda head: head.startswith(b"PK"),
}


def read_required_fields(template):
    """Return the template's configured mandatory field names.

    Tolerates legacy rows, an empty value and malformed JSON so a broken
    setting degrades to "no mandatory fields" instead of blocking creation.
    """
    if template is None:
        return []
    try:
        raw = template["required_fields"]
    except (KeyError, IndexError, TypeError):
        return []
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return []
    if not isinstance(parsed, list):
        return []
    names = []
    for item in parsed:
        name = str(item).strip()
        if name and name not in names:
            names.append(name)
    return names


def write_required_fields(db, template_id, names):
    """Persist the mandatory field list; an empty list clears the setting."""
    payload = json.dumps(names, ensure_ascii=False) if names else None
    db.execute(
        "UPDATE contract_template SET required_fields = ? WHERE id = ?",
        (payload, template_id),
    )


def validate_template_type(db, value, errors, current=None):
    """Check a template's contract type against the active dictionary.

    ``current`` keeps a legacy value valid while editing an old template whose
    type has since been removed from the dictionary.
    """
    value = (value or "").strip()
    if not value:
        errors.append("适用合同类型必填，请先在字典中维护合同类型。")
        return None
    allowed = active_dict_values(db, "contract_type")
    if current:
        allowed.add(current)
    if value not in allowed:
        errors.append(f"合同类型「{value}」不在启用字典中，请从下拉框选择。")
    return value


def validate_template_file(upload, errors, required=True):
    """Validate extension and magic bytes; return the lowercase ext or None."""
    if upload is None or not (upload.filename or "").strip():
        if required:
            errors.append("请选择模板文件。")
        return None
    filename = upload.filename.strip()
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext not in TEMPLATE_EXTS:
        errors.append("模板仅支持 PDF / DOC / DOCX。")
        return None
    upload.stream.seek(0, os.SEEK_END)
    size = upload.stream.tell()
    upload.stream.seek(0)
    if size <= 0:
        errors.append("模板文件内容为空。")
        return None
    if size > 20 * 1024 * 1024:
        errors.append("模板文件不能超过 20MB。")
        return None
    head = upload.stream.read(8)
    upload.stream.seek(0)
    if not TEMPLATE_MAGIC[ext](head):
        errors.append("文件内容与扩展名不符，请上传有效的 PDF / DOC / DOCX 文件。")
        return None
    return ext


def store_template_file(upload, ext):
    """Persist an upload under a UUID name and return its relative path."""
    relative = os.path.join("templates", f"{uuid.uuid4().hex}.{ext}")
    absolute = safe_upload_path(relative)
    if not absolute:
        raise ValueError("invalid template storage path")
    os.makedirs(os.path.dirname(absolute), exist_ok=True)
    upload.save(absolute)
    return relative.replace("\\", "/")


def remove_template_file(stored_path):
    """Best-effort removal of a stored template file."""
    if not stored_path:
        return
    absolute = safe_upload_path(stored_path)
    if not absolute:
        return
    try:
        os.remove(absolute)
    except OSError:
        pass  # already missing / locked — the DB row is removed regardless


