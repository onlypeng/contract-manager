"""Standalone CRUD for contract groups (project / business line / customer cluster).

Contracts still store a ``group_name`` text value, which keeps all historical
queries and exports working. This module owns the master list of valid names.
"""
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from .db import get_db
from .permissions import (
    current_user, login_required, role_required, visible_contract_where,
)
from .utils import log_action, now_str

MANAGERS = ("admin", "legal")


def group_choices(db, current=None, include_inactive=True):
    """Return dict rows for group select boxes.

    A historical free-text value that no longer exists in the master table is
    prepended so old contracts can still be edited without losing their group.
    """
    sql = "SELECT id, name, description, is_active FROM contract_group"
    if not include_inactive:
        sql += " WHERE is_active = 1"
    sql += " ORDER BY sort_order, name"
    rows = [dict(row) for row in db.execute(sql).fetchall()]
    if current and current != "__none__" and all(
        row["name"] != current for row in rows
    ):
        rows.insert(0, {
            "id": None,
            "name": current,
            "description": "历史分组（未在分组管理中定义）",
            "is_active": 0,
        })
    return rows


def active_group_names(db):
    """Names that may be selected when creating a contract."""
    return {
        row["name"]
        for row in db.execute(
            "SELECT name FROM contract_group WHERE is_active = 1"
        ).fetchall()
    }


