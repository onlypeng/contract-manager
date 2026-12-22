"""Standalone CRUD helpers for the counterparty (customer/supplier) master.

Contracts keep a free-text ``counterparty`` value so historical queries and
exports stay intact. This module owns the master list of known counterparties
and the helpers used to populate selectors and guard deletions.
"""


def counterparty_choices(db, current=None, include_inactive=False):
    """Return master rows for selector widgets.

    A historical free-text value missing from the master table is prepended so
    old contracts can still be edited without losing their counterparty.
    """
    # The full profile travels with the choice so templates can fill company /
    # counterparty variables on the client without extra requests.
    sql = (
        "SELECT id, name, category, group_name, contact_person, contact_phone, "
        "email, address, tax_no, bank_name, bank_account, is_active FROM counterparty"
    )
    if not include_inactive:
        sql += " WHERE is_active = 1"
    sql += " ORDER BY name"
    rows = [dict(row) for row in db.execute(sql).fetchall()]
    if current and all(row["name"] != current for row in rows):
        rows.insert(0, {
            "id": None,
            "name": current,
            "category": None,
            "group_name": None,
            "contact_person": None,
            "contact_phone": None,
            "email": None,
            "address": None,
            "tax_no": None,
            "bank_name": None,
            "bank_account": None,
            "is_active": 0,
            "historical": True,
        })
    return rows


def active_counterparty_names(db):
    """Names offered when creating or editing a contract."""
    return {
        row["name"]
        for row in db.execute(
            "SELECT name FROM counterparty WHERE is_active = 1"
        ).fetchall()
    }


def counterparty_references(db, name):
    """Counts of contract rows still using a counterparty name."""
    total = db.execute(
        "SELECT COUNT(*) AS c FROM contract WHERE counterparty = ?", (name,)
    ).fetchone()["c"]
    active = db.execute(
        """SELECT COUNT(*) AS c FROM contract
            WHERE counterparty = ? AND status NOT IN ('archived', 'terminated')""",
        (name,),
    ).fetchone()["c"]
    return {"contracts": total, "active": active}
