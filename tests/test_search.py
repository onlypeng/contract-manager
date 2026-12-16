"""Unit tests for full-text search helpers."""
import sqlite3

from app.search import can_fts_match, ensure_schema, fts_available, phrase


def test_fts_availability_detection():
    conn = sqlite3.connect(":memory:")
    assert isinstance(fts_available(conn), bool)


def test_short_keyword_falls_back():
    assert not can_fts_match("AB")
    assert not can_fts_match("")
    assert can_fts_match("技术服务")


def test_phrase_escaping():
    assert phrase('技术服务') == '"技术服务"'
    assert phrase('a"b') == '"a""b"'


def test_schema_and_triggers(tmp_path):
    conn = sqlite3.connect(":memory:")
    conn.execute("""CREATE TABLE contract(id INTEGER PRIMARY KEY, title TEXT, contract_no TEXT,
                    counterparty TEXT, remark TEXT, template_values TEXT)""")
    if ensure_schema(conn):
        conn.execute("INSERT INTO contract VALUES(1,'技术服务合同','HT-1','甲方','备注','{\"内容\":\"系统部署\"}')")
        rows = conn.execute(
            "SELECT rowid FROM contract_fts WHERE contract_fts MATCH ?", (phrase("系统部署"),)
        ).fetchall()
        assert rows == [(1,)]
