"""Department master data: hierarchy, manager assignment and safe deletion."""
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from .db import get_db
from .permissions import current_user, login_required, role_required
from .utils import log_action, now_str


def department_choices(db, exclude_id=None, include_inactive=True):
    """Return ``(row, depth)`` pairs in hierarchy order for select boxes."""
    sql = "SELECT * FROM department"
    if not include_inactive:
        sql += " WHERE is_active = 1"
    rows = db.execute(sql + " ORDER BY sort_order, name").fetchall()
    by_parent = {}
    for row in rows:
        if row["id"] == exclude_id:
            continue
        by_parent.setdefault(row["parent_id"], []).append(row)

    result = []

    def walk(parent_id, depth, seen):
        for row in by_parent.get(parent_id, []):
            if row["id"] in seen:
                continue
            result.append((row, depth))
            walk(row["id"], depth + 1, seen | {row["id"]})

    walk(None, 0, set())
    # Helpdesk: rows whose parent was deleted are shown at the top level.
    known = {row["id"] for row in rows}
    for row in rows:
        if row["parent_id"] is not None and row["parent_id"] not in known:
            result.append((row, 0))
    return result


def active_department_names(db):
    return {
        row["name"] for row in db.execute(
            "SELECT name FROM department WHERE is_active = 1"
        ).fetchall()
    }


def _descendant_ids(db, department_id):
    """All descendant ids (used to refuse cycles when changing parent)."""
    found = set()
    frontier = [department_id]
    while frontier:
        rows = db.execute(
            "SELECT id FROM department WHERE parent_id = ?", (frontier.pop(),)
        ).fetchall()
        for row in rows:
            if row["id"] not in found:
                found.add(row["id"])
                frontier.append(row["id"])
    return found


def _references(db, department_id):
    """Count live references that must be migrated before deletion."""
    return {
        "children": db.execute(
            "SELECT COUNT(*) AS c FROM department WHERE parent_id = ?",
            (department_id,),
        ).fetchone()["c"],
        "users": db.execute(
            "SELECT COUNT(*) AS c FROM user WHERE department_id = ?",
            (department_id,),
        ).fetchone()["c"],
        "contracts": db.execute(
            "SELECT COUNT(*) AS c FROM contract WHERE department_id = ?",
            (department_id,),
        ).fetchone()["c"],
        "flow_nodes": db.execute(
            "SELECT COUNT(*) AS c FROM approval_flow_node WHERE department_id = ?",
            (department_id,),
        ).fetchone()["c"],
        "managers": db.execute(
            "SELECT COUNT(*) AS c FROM department WHERE manager_id IN "
            "(SELECT id FROM user WHERE department_id = ?)",
            (department_id,),
        ).fetchone()["c"],
    }


def _form_context(db, form):
    return {
        "choices": department_choices(db),
        "users": db.execute(
            "SELECT id, display_name, role FROM user WHERE is_active = 1 "
            "ORDER BY display_name"
        ).fetchall(),
        "form": form,
    }


