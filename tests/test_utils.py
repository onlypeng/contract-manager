"""Unit tests for pure utility helpers."""
import pytest

from app.utils import make_stored_path, parse_amount, parse_form_date, validate_date_order, verify_password, hash_password


def test_parse_amount_valid():
    errors = []
    assert parse_amount("1234.56", errors) == 1234.56
    assert not errors


def test_parse_amount_invalid():
    errors = []
    assert parse_amount("abc", errors) is None
    assert errors


def test_parse_form_date():
    errors = []
    assert parse_form_date("2026-01-02", "签订日期", errors) == "2026-01-02"
    assert parse_form_date("", "签订日期", errors) in (None, "")
    assert not errors


def test_date_order_invalid():
    errors = []
    validate_date_order("2026-05-01", "2026-04-01", "2026-03-01", errors)
    assert errors


def test_password_hash_roundtrip():
    hashed = hash_password("Secret@123")
    assert hashed != "Secret@123"
    assert verify_password("Secret@123", hashed)
    assert not verify_password("wrong", hashed)


def test_make_stored_path():
    import os
    path = make_stored_path(7, "扫描件.PDF")
    parts = path.replace("\\", "/").split("/")
    assert parts[0] == "7"
    assert path.endswith(".pdf")
    assert len(parts[-1]) == 32 + 4  # uuid4 hex (32) + .pdf (4)
