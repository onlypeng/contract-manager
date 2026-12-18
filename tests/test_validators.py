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



def test_strict_amount_rules():
    assert v.is_non_negative_amount("100.50")
    assert v.is_non_negative_amount("0")
    assert not v.is_non_negative_amount("-1")
    assert v.is_amount_delta("-3.5")
    assert not v.is_amount_delta("1e3")
    assert not v.is_amount("nan")
    assert not v.is_amount("0.001")
    assert v.is_positive_amount("0.01")
    assert not v.is_positive_amount("0")


def test_date_and_code_rules():
    assert v.is_date("2026-12-31")
    assert not v.is_date("2026-02-30")
    assert not v.is_date("2026/12/31")
    assert v.is_code("T_1")
    assert not v.is_code("bad code!")
    assert v.is_username("only_peng")
    assert not v.is_username("a b")
    assert v.is_password("Pass@123")
    assert not v.is_password("short")


def test_host_port_and_url_rules():
    assert v.is_host("smtp.qq.com")
    assert v.is_host("127.0.0.1")
    assert not v.is_host("bad host!")
    assert v.is_port("25")
    assert not v.is_port("99999")
    assert v.is_http_url("http://127.0.0.1:8080")
    assert not v.is_http_url("ftp://127.0.0.1")


def test_validate_fields_shared_rules():
    errors = v.validate_fields({
        "smtp_port": "99999", "smtp_host": "bad host!", "smtp_from": "nope",
        "reminder_recipients": "a@b.com;oops", "amount": "1e3",
        "due_date": "2026-02-30",
    })
    assert len(errors) == 6, errors
    # Human labels and per-scenario limits are overridable.
    errors = v.validate_fields({"name": "x" * 51},
                               labels={"name": "标签名称"}, limits={"name": 50})
    assert errors == ["标签名称内容过长或含有非法字符（上限 50 字符）。"], errors
    # JSON arrays (approval notification recipients) are supported.
    assert v.validate_fields({"notify_emails": ["a@b.com"]}) == []
    assert len(v.validate_fields({"notify_emails": ["bad@"]})) == 1
    # Empty values never fail; errors are de-duplicated.
    assert v.validate_fields({"email": "", "amount": None}) == []
