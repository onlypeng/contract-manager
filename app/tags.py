"""Contract tag master helpers shared by contracts, dashboard and bootstrap."""


def tag_choices(db, include_inactive=True, current=None):
    """Return tag master rows for select boxes / management pages.

    A historical tag value that no longer exists in the master table is
    prepended so old contracts can still be edited without losing their tag.
    """
    sql = (
        "SELECT id, name, description, sort_order, is_active "
        "FROM contract_tag_master"
    )
    if not include_inactive:
        sql += " WHERE is_active = 1"
    sql += " ORDER BY sort_order, name"
    rows = [dict(row) for row in db.execute(sql).fetchall()]
    if current and all(row["name"] != current for row in rows):
        rows.insert(0, {
            "id": None,
            "name": current,
            "description": "历史标签（未在标签管理中定义）",
            "sort_order": -1,
            "is_active": 0,
        })
    return rows


def tag_options(db, include_inactive=True):
    """Frontend-friendly options: ``[{id, value, label, ...}]``."""
    return [
        {
            "id": row["id"],
            "value": row["name"],
            "label": row["name"],
            "description": row.get("description") or "",
            "is_active": bool(row.get("is_active", True)),
        }
        for row in tag_choices(db, include_inactive=include_inactive)
    ]


def active_tag_names(db):
    """Names that may be newly attached to a contract."""
    return {
        row["name"] for row in db.execute(
            "SELECT name FROM contract_tag_master WHERE is_active = 1"
        ).fetchall()
    }


def all_tag_names(db):
    return {
        row["name"] for row in db.execute(
            "SELECT name FROM contract_tag_master"
        ).fetchall()
    }
