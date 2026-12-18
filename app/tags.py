"""Contract tag master helpers shared by contracts, dashboard and bootstrap."""


def tag_choices(db, include_inactive=True, current=None):
    """Return tag master rows for select boxes / management pages.

    A historical tag value that no longer exists in the master table is
    prepended so old contracts can still be edited without losing their tag.
    """
    sql = (
        "SELECT id, name, group_name, description, sort_order, is_active, renewal_enabled "
        "FROM contract_tag_master"
    )
    if not include_inactive:
        sql += " WHERE is_active = 1"
    sql += " ORDER BY CASE WHEN group_name IS NULL OR group_name = '' THEN 1 ELSE 0 END, group_name, sort_order, name"
    rows = [dict(row) for row in db.execute(sql).fetchall()]
    for row in rows:
        row["group_name"] = row.get("group_name") or ""
    if current and all(row["name"] != current for row in rows):
        rows.insert(0, {
            "id": None,
            "name": current,
            "group_name": "",
            "description": "历史标签（未在标签管理中定义）",
            "sort_order": -1,
            "is_active": 0,
            "renewal_enabled": 1,
        })
    return rows


def tag_options(db, include_inactive=True):
    """Frontend-friendly options: ``[{id, value, label, group, ...}]``."""
    return [
        {
            "id": row["id"],
            "value": row["name"],
            "label": row["name"],
            "group": row.get("group_name") or "",
            "description": row.get("description") or "",
            "is_active": bool(row.get("is_active", True)),
            "renewal_enabled": bool(row.get("renewal_enabled", 1)),
        }
        for row in tag_choices(db, include_inactive=include_inactive)
    ]


def tag_group_options(db, include_inactive=True):
    """Grouped options for el-option-group: [{name, tags: [...]}]."""
    groups = {}
    order = []
    for option in tag_options(db, include_inactive=include_inactive):
        name = option.get("group") or ""
        if name not in groups:
            groups[name] = []
            order.append(name)
        groups[name].append(option)
    # Keep named groups first, ungrouped last.
    order.sort(key=lambda item: (item == "", item))
    return [{"name": name, "tags": groups[name]} for name in order]


def tag_group_names(db):
    return {
        row["group_name"] for row in db.execute(
            "SELECT DISTINCT group_name FROM contract_tag_master "
            "WHERE group_name IS NOT NULL AND TRIM(group_name) != ''"
        ).fetchall()
    }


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
