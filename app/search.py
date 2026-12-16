"""SQLite FTS5 full-text search for contracts.

The index is an external-content FTS5 table over the ``contract`` table, kept
in sync by triggers. It covers title, contract number, counterparty, remark and
the serialized ``template_values`` (the filled contract body), so a keyword can
match text that the simple LIKE filter never sees.

The trigram tokenizer is used so Chinese substrings match. Trigram needs at
least 3 characters per term; shorter keywords fall back to the existing LIKE
path. All builds are feature-detected: on SQLite without FTS5 the module is a
no-op and callers keep the LIKE behaviour.
"""
import re

FTS_TABLE = "contract_fts"
MIN_TRIGRAM = 3


def fts_available(db):
    """True when this SQLite build can create FTS5 virtual tables."""
    try:
        db.execute(
            "CREATE VIRTUAL TABLE IF NOT EXISTS __fts_probe "
            "USING fts5(x, tokenize='trigram')"
        )
        db.execute("DROP TABLE __fts_probe")
        return True
    except Exception:
        return False


def ensure_schema(conn):
    """Create the FTS index + sync triggers if FTS5 is available (idempotent)."""
    if not fts_available(conn):
        return False
    conn.execute(
        f"""CREATE VIRTUAL TABLE IF NOT EXISTS {FTS_TABLE} USING fts5(
              title, contract_no, counterparty, remark, template_values,
              content='contract', content_rowid='id', tokenize='trigram'
            )"""
    )
    for suffix, sql in (
        ("ai", f"""CREATE TRIGGER IF NOT EXISTS contract_fts_ai AFTER INSERT ON contract BEGIN
              INSERT INTO {FTS_TABLE}(rowid,title,contract_no,counterparty,remark,template_values)
              VALUES(new.id,new.title,new.contract_no,new.counterparty,new.remark,new.template_values);
            END"""),
        ("ad", f"""CREATE TRIGGER IF NOT EXISTS contract_fts_ad AFTER DELETE ON contract BEGIN
              INSERT INTO {FTS_TABLE}({FTS_TABLE},rowid,title,contract_no,counterparty,remark,template_values)
              VALUES('delete',old.id,old.title,old.contract_no,old.counterparty,old.remark,old.template_values);
            END"""),
        ("au", f"""CREATE TRIGGER IF NOT EXISTS contract_fts_au AFTER UPDATE ON contract BEGIN
              INSERT INTO {FTS_TABLE}({FTS_TABLE},rowid,title,contract_no,counterparty,remark,template_values)
              VALUES('delete',old.id,old.title,old.contract_no,old.counterparty,old.remark,old.template_values);
              INSERT INTO {FTS_TABLE}(rowid,title,contract_no,counterparty,remark,template_values)
              VALUES(new.id,new.title,new.contract_no,new.counterparty,new.remark,new.template_values);
            END"""),
    ):
        conn.execute(sql)
    return True


def rebuild(conn):
    """Rebuild the index from the contract table (after schema upgrade/import)."""
    if not fts_available(conn):
        return
    conn.execute(f"INSERT INTO {FTS_TABLE}({FTS_TABLE}) VALUES('rebuild')")


def phrase(keyword):
    """Quote a keyword as an FTS5 phrase, escaping embedded double quotes."""
    keyword = re.sub(r"\s+", " ", keyword).strip()
    return '"' + keyword.replace('"', '""') + '"'


def can_fts_match(keyword):
    """Trigram cannot match terms shorter than 3 characters."""
    return bool(keyword) and len(keyword.strip()) >= MIN_TRIGRAM


def fts_condition(keyword):
    """Return (sql_fragment, params) for an FTS match, or (None, [])."""
    if not can_fts_match(keyword):
        return None, []
    return (
        f"c.id IN (SELECT rowid FROM {FTS_TABLE} WHERE {FTS_TABLE} MATCH ?)",
        [phrase(keyword)],
    )
