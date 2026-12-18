"""Shared format validators for characteristic fields.

These are intentionally format-only (phone, email, credit code, bank account,
amount, date, code, host, URL, text length). They are used by the JSON APIs;
the Vue front end mirrors the same rules in ``web/src/validators.js`` so users
get immediate feedback. Empty values are valid — required-ness is enforced
separately by each form/endpoint.

``FIELD_RULES`` is the one place where *field key -> format rule* lives on the
server. Endpoints call :func:`validate_fields` with their payload and get a
list of friendly, de-duplicated errors back, so the same field (e.g. an
e-mail address, an amount, a date) is validated identically everywhere.
"""
import re
from datetime import date

# Mobile (mainland China) or landline with optional area code / extension.
PHONE_RE = re.compile(
    r"^(?:1[3-9]\d{9}|0\d{2,3}-?\d{7,8}(?:-\d{1,6})?)$"
)
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
# 18-digit unified social credit code (letters I/O/S/V/Z excluded).
CREDIT_CODE_RE = re.compile(r"^[0-9A-HJ-NPQRTUWXY]{18}$")
# Bank account: 8-25 digits, spaces allowed (grouped).
BANK_ACCOUNT_RE = re.compile(r"^\d[\d ]{6,24}\d$")
# Decimal amount, optionally negative, up to 2 decimals by default.
AMOUNT_RE = re.compile(r"^-?\d+(?:\.\d{1,2})?$")
# Codes: department / position / dictionary type / supplement number.
CODE_RE = re.compile(r"^[A-Za-z0-9_.-]{1,60}$")
# Login names: no whitespace or control characters.
USERNAME_RE = re.compile(r"^[^\s@]{2,64}$")
# Host name or IPv4, optionally with a port (SMTP host / proxy host).
HOST_RE = re.compile(
    r"^(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*"
    r"|\d{1,3}(?:\.\d{1,3}){3})$"
)
HTTP_URL_RE = re.compile(r"^https?://[^\s/$.?#].[^\s]*$", re.IGNORECASE)
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
INT_RE = re.compile(r"^-?\d+$")

# Long free-text fields are truncated by some endpoints; reject overlong input
# early instead of silently chopping it at the database boundary.
TEXT_LIMITS = {
    "title": 200,
    "counterparty": 100,
    "name": 100,
    "display_name": 50,
    "label": 100,
    "node_name": 100,
    "stage": 60,
    "supplement_no": 60,
    "contact_person": 50,
    "bank_name": 100,
    "address": 200,
    "signer": 50,
    "smtp_user": 100,
    "method": 40,
    "category": 50,
    "description": 500,
    "remark": 500,
    "note": 500,
    "reason": 500,
    "comment": 500,
    "notify_message": 500,
    "keyword": 200,
    "importCsv": 1_000_000,
}


def _text(value):
    return str(value if value is not None else "").strip()


def is_phone(value):
    return bool(PHONE_RE.fullmatch(_text(value)))


def is_email(value):
    return bool(EMAIL_RE.fullmatch(_text(value)))


def is_email_list(value):
    """E-mail list: comma/semicolon/newline separated text, or a JSON array."""
    from .reminders import parse_recipients

    if isinstance(value, (list, tuple, set)):
        return all(is_email(item) for item in value)
    return all(is_email(item) for item in parse_recipients(_text(value)))


def is_credit_code(value):
    return bool(CREDIT_CODE_RE.fullmatch(_text(value).upper().replace(" ", "")))


def is_bank_account(value):
    return bool(BANK_ACCOUNT_RE.fullmatch(_text(value).replace(" ", "")))


def is_amount(value):
    text = _text(value).replace(",", "")
    return bool(text) and bool(AMOUNT_RE.fullmatch(text))


def is_non_negative_amount(value):
    text = _text(value).replace(",", "")
    return bool(text) and bool(AMOUNT_RE.fullmatch(text)) and float(text) >= 0


def is_positive_amount(value):
    text = _text(value).replace(",", "")
    return bool(text) and bool(AMOUNT_RE.fullmatch(text)) and float(text) > 0


def is_amount_delta(value):
    """Amount change may be negative (supplement agreements)."""
    return is_amount(value)


def is_date(value):
    text = _text(value)[:10]
    if not DATE_RE.fullmatch(text):
        return False
    try:
        date.fromisoformat(text)
    except ValueError:
        return False
    return True


def is_code(value):
    return bool(CODE_RE.fullmatch(_text(value)))


def is_username(value):
    return bool(USERNAME_RE.fullmatch(_text(value)))


def is_password(value):
    text = str(value if value is not None else "")
    return 6 <= len(text) <= 128 and not any(ch.isspace() for ch in text)


def is_host(value):
    return bool(HOST_RE.fullmatch(_text(value)))


def is_http_url(value):
    return bool(HTTP_URL_RE.fullmatch(_text(value)))


def is_port(value):
    text = _text(value)
    if not INT_RE.fullmatch(text):
        return False
    return 1 <= int(text) <= 65535


def is_int_range(value, low, high):
    text = _text(value)
    if not INT_RE.fullmatch(text):
        return False
    return low <= int(text) <= high


def is_text_within(value, limit, key=""):
    text = _text(value)
    if len(text) > limit:
        return False
    # Control characters (except tab / newline in long text) break exports.
    return not any(ord(ch) < 32 and ch not in "\t\r\n" for ch in text)


# field key -> (check function, human label)
FIELD_RULES = {
    "contact_phone": (is_phone, "联系电话"),
    "company_phone": (is_phone, "联系电话"),
    "phone": (is_phone, "联系电话"),
    "email": (is_email, "联系邮箱"),
    "company_email": (is_email, "电子邮箱"),
    "smtp_from": (is_email, "发件邮箱"),
    "test_recipient": (is_email, "测试收件邮箱"),
    "reminder_recipients": (is_email_list, "提醒收件人"),
    "notify_emails": (is_email_list, "外部通知邮箱"),
    "tax_no": (is_credit_code, "统一社会信用代码"),
    "company_credit_code": (is_credit_code, "统一社会信用代码"),
    "bank_account": (is_bank_account, "银行账号"),
    "company_bank_account": (is_bank_account, "银行账号"),
    "amount": (is_non_negative_amount, "金额"),
    "amount_delta": (is_amount_delta, "金额变动"),
    "smtp_port": (is_port, "SMTP 端口"),
    "smtp_host": (is_host, "SMTP 服务器地址"),
    "proxy": (is_http_url, "代理地址"),
    "github_proxy": (is_http_url, "GitHub 代理地址"),
    "username": (is_username, "用户名"),
    "to_username": (is_username, "转交用户名"),
    "manager_username": (is_username, "管理人名"),
    "password": (is_password, "密码"),
    "new_password": (is_password, "新密码"),
    "old_password": (is_password, "原密码"),
    "confirm_password": (is_password, "确认密码"),
    "code": (is_code, "编码"),
    "sort_order": (lambda v: is_int_range(v, 0, 99999), "排序号"),
    "due_date": (is_date, "计划日期"),
    "paid_date": (is_date, "收付日期"),
    "date_from": (is_date, "开始日期"),
    "date_to": (is_date, "结束日期"),
}


def validate_fields(values, errors=None, labels=None, limits=None):
    """Validate characteristic fields in any payload dict.

    Only keys present in ``values`` with a non-empty value are checked, so the
    helper can be dropped into every create/update endpoint without breaking
    partial updates. Returns the (de-duplicated) errors list; an existing list
    is extended in place when supplied via ``errors``.     ``labels`` may override
    the human label for a field key, ``limits`` the text length for a field
    (e.g. tag names are 50 characters while counterparty names are 100).
    """
    errors = [] if errors is None else errors
    labels = labels or {}
    limits = {**TEXT_LIMITS, **(limits or {})}
    if not isinstance(values, dict):
        return errors
    for key, (check, default_label) in FIELD_RULES.items():
        if key not in values:
            continue
        raw_value = values.get(key)
        if isinstance(raw_value, (list, tuple, set)):
            if not raw_value:
                continue
            # Only e-mail list rules accept arrays (approval notification
            # recipients arrive as a JSON list from the multi-select).
            if check is is_email_list and check(raw_value):
                continue
        else:
            text = _text(raw_value)
            if not text:
                continue
            if check(text):
                continue
        label = labels.get(key, default_label)
        if key in limits:
            message = f"{label}不能超过 {limits[key]} 个字符。"
        elif key in ("smtp_port", "sort_order"):
            message = f"{label}必须是有效数字。"
        elif key == "password" or key.endswith("_password"):
            message = f"{label}长度需为 6–128 位且不能包含空格。"
        elif key.endswith("_date") or key.startswith("date_"):
            message = f"{label}格式不正确，应为 YYYY-MM-DD。"
        elif key in ("amount", "amount_delta"):
            message = f"{label}必须是数字，最多两位小数" + (
                "，且不能为负数。" if key == "amount" else "。"
            )
        elif key in ("smtp_host", "proxy", "github_proxy", "code", "username",
                     "to_username", "manager_username"):
            message = f"{label}格式不正确。"
        else:
            message = f"{label}格式不正确。"
        if message not in errors:
            errors.append(message)
    for key, limit in limits.items():
        if key not in values:
            continue
        text = _text(values.get(key))
        if text and not is_text_within(text, limit, key):
            label = labels.get(key, key)
            message = f"{label}内容过长或含有非法字符（上限 {limit} 字符）。"
            if message not in errors:
                errors.append(message)
    return errors


def validate_profile_fields(values, mapping=None, errors=None):
    """Backward-compatible wrapper around :func:`validate_fields`.

    ``mapping`` maps field key -> human label. Only present, non-empty values
    are checked. Returns the errors list (created if omitted).
    """
    labels = dict(mapping or {})
    # The old helper used fixed labels for the company profile keys.
    labels.setdefault("company_phone", "联系电话")
    labels.setdefault("company_email", "电子邮箱")
    labels.setdefault("company_credit_code", "统一社会信用代码")
    labels.setdefault("company_bank_account", "银行账号")
    return validate_fields(values, errors=errors, labels=labels)
