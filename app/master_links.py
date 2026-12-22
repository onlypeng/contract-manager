"""Group / tag associations shared by counterparties and contract templates.

Contracts keep their own ``contract_tag`` rows; these two master records use
the parallel ``counterparty_tag`` / ``template_tag`` tables so each master list
can be filtered by the same group and tag vocabulary before a contract is
drafted. Tag names always follow ``contract_tag_master.name`` and group names
always follow ``contract_group.name``; the group/tag maintenance endpoints
synchronise every reference on rename and delete.
"""
import json

from .utils import now_str

LINK_TABLES = {
    "counterparty": ("counterparty_tag", "counterparty_id"),
    "template": ("template_tag", "template_id"),
}


def load_tags(db, entity, entity_id):
    """Return the tag names attached to one master record, in insertion order."""
    table, column = LINK_TABLES[entity]
    return [
        row["tag"]
        for row in db.execute(
            f"SELECT tag FROM {table} WHERE {column} = ? ORDER BY id",
            (entity_id,),
        ).fetchall()
    ]


def tag_map(db, entity, ids):
    """Map entity id -> [tag names] for a batch of rows."""
    table, column = LINK_TABLES[entity]
    cleaned = sorted({int(item) for item in ids if item is not None})
    result = {item: [] for item in cleaned}
    if not cleaned:
        return result
    placeholders = ",".join("?" for _ in cleaned)
    for row in db.execute(
        f"SELECT {column} AS entity_id, tag FROM {table} "
        f"WHERE {column} IN ({placeholders}) ORDER BY id",
        cleaned,
    ).fetchall():
        result[row["entity_id"]].append(row["tag"])
    return result


def save_tags(db, entity, entity_id, values):
    """Replace a master record's tag links, preserving existing row ids."""
    table, column = LINK_TABLES[entity]
    existing = {
        row["tag"]
        for row in db.execute(
            f"SELECT tag FROM {table} WHERE {column} = ?", (entity_id,)
        ).fetchall()
    }
    incoming = []
    for item in values or []:
        text = str(item or "").strip()
        if text and text not in incoming:
            incoming.append(text)
    wanted = set(incoming)
    for tag in existing - wanted:
        db.execute(
            f"DELETE FROM {table} WHERE {column} = ? AND tag = ?",
            (entity_id, tag),
        )
    stamp = now_str()
    for tag in incoming:
        if tag not in existing:
            db.execute(
                f"INSERT OR IGNORE INTO {table} ({column}, tag, created_at) "
                "VALUES (?, ?, ?)",
                (entity_id, tag, stamp),
            )


def link_filter(entity, alias, group_name, tags, strict_group=False):
    """Return ``(clause, params)`` filtering a master list by group and tags.

    An ungrouped record is treated as universal unless ``strict_group`` is on.
    When tags are selected a record must carry at least one of them (OR).
    """
    table, column = LINK_TABLES[entity]
    clauses = []
    params = []
    group = str(group_name or "").strip()
    if group:
        if strict_group:
            clauses.append(f"{alias}.group_name = ?")
            params.append(group)
        else:
            clauses.append(
                f"({alias}.group_name = ? OR {alias}.group_name IS NULL "
                f"OR {alias}.group_name = '')"
            )
            params.append(group)
    selected = []
    for item in tags or []:
        text = str(item or "").strip()
        if text and text not in selected:
            selected.append(text)
    if selected:
        placeholders = ",".join("?" for _ in selected)
        clauses.append(
            f"EXISTS (SELECT 1 FROM {table} lt "
            f"WHERE lt.{column} = {alias}.id AND lt.tag IN ({placeholders}))"
        )
        params.extend(selected)
    return " AND ".join(clauses) if clauses else "1 = 1", params


def parse_tag_input(raw):
    """Accept JSON-encoded tag arrays from FormData as well as arrays/lists."""
    if isinstance(raw, (list, tuple)):
        result = []
        for item in raw:
            parsed = parse_tag_input(item)
            if isinstance(parsed, (list, tuple)):
                result.extend(parsed)
            else:
                result.append(parsed)
        return result
    if isinstance(raw, str):
        text = raw.strip()
        if text.startswith("["):
            try:
                parsed = json.loads(text)
                if isinstance(parsed, list):
                    return parsed
            except ValueError:
                pass
    return raw


def parse_links(db, group_name, raw_tags, errors=None,
                current_group=None, current_tags=None):
    """Validate group + tags for a counterparty or template form.

    Groups must belong to the group master; tags must be active tag-master
    entries. Existing values on an edited record stay valid so legacy data
    remains editable after a group/tag is disabled.
    """
    from .contracts import _check_group, normalize_tags
    from .groups import active_group_names

    errors = [] if errors is None else errors
    group = str(group_name or "").strip()
    allowed_groups = active_group_names(db)
    if current_group:
        allowed_groups.add(current_group)
    _check_group(group, allowed_groups, errors)
    tags = normalize_tags(
        db, parse_tag_input(raw_tags), errors, allowed_legacy=current_tags
    )
    return group or None, tags, errors


def reference_counts(db, group_name=None, tag_name=None):
    """Counts of counterparties/templates referencing a group or a tag."""
    out = {"counterparties": 0, "templates": 0}
    if group_name is not None:
        out["counterparties"] = db.execute(
            "SELECT COUNT(*) FROM counterparty WHERE group_name = ?",
            (group_name,),
        ).fetchone()[0]
        out["templates"] = db.execute(
            "SELECT COUNT(*) FROM contract_template WHERE group_name = ?",
            (group_name,),
        ).fetchone()[0]
    if tag_name is not None:
        out["counterparties"] = db.execute(
            "SELECT COUNT(*) FROM counterparty_tag WHERE tag = ?", (tag_name,)
        ).fetchone()[0]
        out["templates"] = db.execute(
            "SELECT COUNT(*) FROM template_tag WHERE tag = ?", (tag_name,)
        ).fetchone()[0]
    return out
