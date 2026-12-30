"""Shared display-filename validation for uploaded files.

Renaming only changes ``original_name`` in the database. The UUID-based
physical file, its real extension, MIME type and magic-number checks stay
untouched, so downloads, previews and quota accounting remain consistent.
"""
import re

# Windows / POSIX unsafe characters plus control characters.
BAD_NAME_CHARS = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
MAX_DISPLAY_NAME = 120


def split_ext(filename):
    """Return ``(main, lower_extension_without_dot)`` for a display name."""
    name = (filename or "").strip()
    if "." not in name:
        return name, ""
    at = name.rfind(".")
    return name[:at], name[at + 1:].lower()


def clean_display_name(raw, current_name, max_len=MAX_DISPLAY_NAME):
    """Build a safe display filename preserving ``current_name``'s extension.

    ``raw`` is the new main filename (without extension). If a client sends the
    full name including the same extension it is stripped first, so users never
    end up with ``营业执照.pdf.pdf``. Changing the extension is rejected
    implicitly: the real extension is always re-applied.
    """
    _main, ext = split_ext(current_name)
    name = "" if raw is None else str(raw).strip()
    if ext and name.lower().endswith("." + ext):
        name = name[: -(len(ext) + 1)].strip()
    if not name:
        return None, "文件名不能为空。"
    if BAD_NAME_CHARS.search(name) or name.endswith("."):
        return None, "文件名不能包含 \\ / : * ? \" < > | 等非法字符，也不能以小数点结尾。"
    if name in (".", ".."):
        return None, "文件名无效。"
    full = f"{name}.{ext}" if ext else name
    if len(full) > max_len:
        return None, f"文件名不能超过 {max_len} 个字符。"
    return full, None


def name_from_payload(payload):
    """Read a rename request's new name from either ``name`` or ``original_name``."""
    if not isinstance(payload, dict):
        return None
    raw = payload.get("name")
    if raw is None:
        raw = payload.get("original_name")
    return raw
