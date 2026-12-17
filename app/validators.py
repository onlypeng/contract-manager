"""Shared format validators for characteristic fields.

These are intentionally format-only (phone, email, credit code, bank account,
amount). They are used by the JSON APIs; the Vue front end mirrors the same
regular expressions so users get immediate feedback. Empty values are valid —
required-ness is enforced separately by each form/endpoint.
"""
import re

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


def is_phone(value):
    return bool(PHONE_RE.fullmatch(str(value or "").strip()))


def is_email(value):
    return bool(EMAIL_RE.fullmatch(str(value or "").strip()))


def is_credit_code(value):
    text = str(value or "").strip().upper().replace(" ", "")
    return bool(CREDIT_CODE_RE.fullmatch(text))


def is_bank_account(value):
    text = str(value or "").strip().replace(" ", "")
    return bool(BANK_ACCOUNT_RE.fullmatch(text))


def is_amount(value):
    text = str(value if value is not None else "").strip().replace(",", "")
    if not text:
        return False
    return bool(AMOUNT_RE.fullmatch(text))


def validate_profile_fields(values, mapping=None, errors=None):
    """Validate characteristic fields in a profile dict.

    ``mapping`` maps field key -> human label. Only present, non-empty values
    are checked. Returns the errors list (created if omitted).
    """
    errors = [] if errors is None else errors
    mapping = mapping or {}
    checks = (
        ("contact_phone", "company_phone", "联系电话", is_phone),
        ("email", "company_email", "电子邮箱", is_email),
        ("tax_no", "company_credit_code", "统一社会信用代码", is_credit_code),
        ("bank_account", "company_bank_account", "银行账号", is_bank_account),
    )
    for key, company_key, default_label, check in checks:
        field = key if key in values else (company_key if company_key in values else None)
        if not field:
            continue
        value = str(values.get(field) or "").strip()
        if not value:
            continue
        label = mapping.get(field, default_label)
        if not check(value):
            errors.append(f"{label}格式不正确。")
    return errors
