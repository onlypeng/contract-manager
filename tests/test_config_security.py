"""Unit tests for the production secret-key guard."""
from config import INSECURE_SECRET_KEYS, secret_key_is_insecure


def test_defaults_are_insecure():
    for key in INSECURE_SECRET_KEYS:
        assert secret_key_is_insecure(key)


def test_short_key_insecure():
    assert secret_key_is_insecure("shortkey")
    assert secret_key_is_insecure("")


def test_strong_key_ok():
    assert not secret_key_is_insecure("a-very-long-random-secret-key-2026-xyz")
