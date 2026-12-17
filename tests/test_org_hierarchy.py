"""Unit tests for org-tree traversal helpers (department hierarchy)."""
import sqlite3

import pytest

from app.org_hierarchy import (
    department_ancestor_ids,
    department_chain_rows,
    department_manager_ids,
    is_department_within,
)


@pytest.fixture()
def db():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE department (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            parent_id INTEGER,
            manager_id INTEGER,
            permissions TEXT DEFAULT '[]'
        );
        CREATE TABLE user (
            id INTEGER PRIMARY KEY,
            is_active INTEGER NOT NULL DEFAULT 1
        );
        """
    )
    conn.execute("INSERT INTO user (id, is_active) VALUES (1, 1), (2, 1), (3, 0)")
    conn.executemany(
        "INSERT INTO department (id, name, parent_id, manager_id, permissions) VALUES (?,?,?,?,?)",
        [
            (1, "总部", None, 1, '["menu_dashboard"]'),
            (2, "大区", 1, None, "[]"),
            (3, "办事处", 2, None, '["!contract_export"]'),
            (4, "独立部门", None, 2, "[]"),
        ],
    )
    yield conn
    conn.close()


def test_chain_rows_root_to_leaf(db):
    rows = department_chain_rows(db, 3)
    assert [r["id"] for r in rows] == [1, 2, 3]
    assert [r["name"] for r in rows] == ["总部", "大区", "办事处"]


def test_ancestor_ids_and_membership(db):
    assert department_ancestor_ids(db, 3) == [1, 2, 3]
    assert department_ancestor_ids(db, None) == []
    assert department_ancestor_ids(db, 999) == []
    assert is_department_within(db, 3, 1) is True
    assert is_department_within(db, 3, 2) is True
    assert is_department_within(db, 3, 3) is True
    assert is_department_within(db, 1, 3) is False
    assert is_department_within(db, 4, 1) is False
    assert is_department_within(db, None, 1) is False


def test_manager_walks_up_the_tree(db):
    # Own manager wins.
    assert department_manager_ids(db, 1) == [1]
    assert department_manager_ids(db, 4) == [2]
    # Leaf and mid have no manager: fall back to HQ's manager.
    assert department_manager_ids(db, 2) == [1]
    assert department_manager_ids(db, 3) == [1]


def test_inactive_manager_is_skipped(db):
    db.execute("UPDATE department SET manager_id = 3 WHERE id = 1")
    assert department_manager_ids(db, 3) == []
    db.execute("UPDATE department SET manager_id = 1 WHERE id = 1")
    assert department_manager_ids(db, 3) == [1]


def test_cycle_is_guarded(db):
    db.execute("UPDATE department SET parent_id = 3 WHERE id = 1")
    rows = department_chain_rows(db, 3)
    assert [r["id"] for r in rows] == [1, 2, 3]
    assert department_manager_ids(db, 3) == [1]
