"""Unit tests for characteristic-field validators."""
from app import validators as v


def test_phone():
    assert v.is_phone("13800138000")
    assert v.is_phone("010-12345678")
    assert v.is_phone("0755-12345678-123")
    assert not v.is_phone("12345")
    assert not v.is_phone("23800138000")
    assert not v.is_phone("abc")


def test_email():
    assert v.is_email("a@b.com")
    assert not v.is_email("a@b")
    assert not v.is_email("bad@@x.com")
    assert not v.is_email("")


def test_credit_code():
    assert v.is_credit_code("91350100M000100Y43")  # 18 chars
    assert v.is_credit_code("123456789012345678")
    assert not v.is_credit_code("91350100M000100Y4")  # 17
    assert not v.is_credit_code("91350100M000100Y4I")  # excluded letter
    assert not v.is_credit_code("")


def test_bank_account():
    assert v.is_bank_account("6222021234567890123")
    assert v.is_bank_account("6222 0212 3456 7890 123")
    assert not v.is_bank_account("12345")
    assert not v.is_bank_account("6222abcd7890")


def test_amount():
    assert v.is_amount("100")
    assert v.is_amount("100.50")
    assert v.is_amount("-3.5")
    assert not v.is_amount("100.123")
    assert not v.is_amount("abc")


def test_validate_profile_fields():
    errors = v.validate_profile_fields({
        "contact_phone": "123",
        "email": "bad@",
        "tax_no": "12345",
        "bank_account": "12345",
    })
    assert len(errors) == 4

    # Empty values are accepted.
    assert v.validate_profile_fields({
        "contact_phone": "", "email": "", "tax_no": "", "bank_account": "",
    }) == []

    # Valid values pass.
    assert v.validate_profile_fields({
        "contact_phone": "13800138000",
        "email": "a@b.com",
        "tax_no": "123456789012345678",
        "bank_account": "6222021234567890123",
    }) == []

