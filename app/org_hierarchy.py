"""Organization-tree helpers shared by permissions, positions and approvals.

The department table is a tree (``parent_id``). This module centralises the
downward-looking traversal rules:

* permission rules cascade from a parent department to all descendants
  (applied top-down, so a child department can override its parent);
* positions have three organizational scopes (see ``authz.py``): department
  shared (any department), department-only (owning department + descendants)
  and independent (no department affiliation);
* a ``department_manager`` approval node uses the department's own manager,
  walking up the tree when the department has none.
"""
from .db import get_db  # noqa: F401  (re-exported for convenience in tests)


def department_chain_rows(db, department_id):
    """Rows from the root ancestor down to ``department_id`` (inclusive)."""
    if not department_id:
        return []
    rows = []
    seen = set()
    current = department_id
    while current and current not in seen:
        row = db.execute(
            "SELECT id, name, parent_id, permissions FROM department WHERE id = ?",
            (current,),
        ).fetchone()
        if row is None:
            break
        rows.append(row)
        seen.add(row["id"])
        current = row["parent_id"]
    rows.reverse()
    return rows


def department_ancestor_ids(db, department_id):
    """Ids from the root ancestor down to the department itself."""
    return [row["id"] for row in department_chain_rows(db, department_id)]


def department_descendant_ids(db, department_id):
    """Ids of ``department_id`` and all departments below it."""
    if not department_id:
        return []
    rows = db.execute("SELECT id, parent_id FROM department").fetchall()
    children = {}
    for row in rows:
        children.setdefault(row["parent_id"], []).append(row["id"])
    out, stack = [], [department_id]
    while stack:
        current = stack.pop()
        if current in out:
            continue
        out.append(current)
        stack.extend(children.get(current, []))
    return out


def department_id_by_name(db, name):
    if not name:
        return None
    row = db.execute(
        "SELECT id FROM department WHERE name = ? "
        "ORDER BY is_active DESC, id LIMIT 1",
        (name,),
    ).fetchone()
    return row["id"] if row else None


def is_department_within(db, department_id, owner_department_id):
    """True when ``department_id`` is ``owner_department_id`` or below it."""
    if not department_id or not owner_department_id:
        return False
    return owner_department_id in department_ancestor_ids(db, department_id)


def department_manager_ids(db, department_id):
    """Active manager for the department, walking up the tree when missing."""
    current = department_id
    seen = set()
    while current and current not in seen:
        seen.add(current)
        row = db.execute(
            """SELECT d.manager_id FROM department d
                 JOIN user u ON u.id = d.manager_id
                WHERE d.id = ? AND u.is_active = 1""",
            (current,),
        ).fetchone()
        if row is not None and row["manager_id"]:
            return [row["manager_id"]]
        parent = db.execute(
            "SELECT parent_id FROM department WHERE id = ?", (current,)
        ).fetchone()
        current = parent["parent_id"] if parent is not None else None
    return []
