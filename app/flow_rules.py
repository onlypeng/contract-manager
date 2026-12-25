"""Approval-flow rules: conditional gates and multi-approver sign modes.

All rules are additive and backward compatible: a node with no sign_mode or
no condition behaves exactly like the original single-approver, always-on node.

Sign modes
----------
* ``single`` (default): one approver, one vote.
* ``or``    (或签): several approvers share a node; the first approval clears
            the whole node (peers are marked ``skipped``). A rejection still
            rejects the instance.
* ``and``   (会签): several approvers share a node; the node is approved only
            when every peer has approved. Any single rejection ends the flow.

Conditional gates
-----------------
A node may carry ``condition_field`` / ``condition_op`` / ``condition_value``.
When the condition does not match the contract, the node is skipped at instance
creation (no approval_node row), so it never blocks the flow. Supported fields
are scalar contract columns (amount, contract_type, counterparty, source,
department, group_name) and supported ops are eq/ne/gt/gte/lt/lte/contains.
"""
from decimal import Decimal, InvalidOperation

from .org_hierarchy import department_manager_ids

VALID_MODES = ("single", "or", "and")
VALID_OPS = ("eq", "ne", "gt", "gte", "lt", "lte", "contains")


def normalize_mode(value):
    return value if value in VALID_MODES else "single"


def condition_matches(node, contract):
    """True when the node's optional condition passes for this contract."""
    field = (node["condition_field"] if "condition_field" in node.keys() else None)
    op = (node["condition_op"] if "condition_op" in node.keys() else None)
    expected = (node["condition_value"] if "condition_value" in node.keys() else None)
    if not field:
        return True

    keys = contract.keys() if hasattr(contract, "keys") else {}
    actual = contract[field] if field in keys else None
    op = (op or "eq").strip()
    expected = "" if expected is None else str(expected).strip()

    if op == "contains":
        return expected in str(actual or "")
    if op in ("gt", "gte", "lt", "lte"):
        try:
            left, right = Decimal(str(actual)), Decimal(expected)
        except (InvalidOperation, ValueError, TypeError):
            return False
        return {
            "gt": left > right, "gte": left >= right,
            "lt": left < right, "lte": left <= right,
        }[op]
    left = "" if actual is None else str(actual).strip()
    if op == "ne":
        return left != expected
    return left == expected  # eq (default)


def contract_department_id(db, contract):
    """Resolve the contract's own department id for approver lookup."""
    from .org_hierarchy import department_id_by_name

    keys = contract.keys() if hasattr(contract, "keys") else {}
    if "department_id" in keys and contract["department_id"]:
        return contract["department_id"]
    name = contract["department"] if "department" in keys else None
    return department_id_by_name(db, name) if name else None


def resolve_approver_detail(node_config, db, contract=None):
    """Single resolver shared by preview and approval-instance creation.

    Returns ``{"ids": [...], "fallback": bool, "matched": str}`` where
    ``fallback`` is True when the node could not match its configured target
    and had to use the safety fallback (any manager / active admin).
    """
    approver_type = (node_config.get("approver_type") or "").strip()

    if approver_type == "department_manager":
        department_id = node_config.get("department_id") or (
            contract_department_id(db, contract) if contract is not None else None
        )
        if department_id:
            # Own manager first; when the department has none, walk up the org
            # tree to the nearest ancestor department that has one.
            manager_ids = department_manager_ids(db, department_id)
            if manager_ids:
                return {"ids": manager_ids, "fallback": False, "matched": "manager"}
        rows = db.execute(
            """SELECT u.id FROM department d JOIN user u ON u.id = d.manager_id
                WHERE u.is_active = 1 ORDER BY d.id, u.id"""
        ).fetchall()
        ids = [row["id"] for row in rows]
        return {
            "ids": ids,
            "fallback": bool(ids),
            "matched": "manager_fallback" if ids else "none",
        }

    # Legacy JSON nodes could point at a concrete username.
    username = (node_config.get("username") or "").strip()
    if username:
        row = db.execute(
            "SELECT id FROM user WHERE username = ? AND is_active = 1",
            (username,),
        ).fetchone()
        if row:
            return {"ids": [row["id"]], "fallback": False, "matched": "username"}

    role = (node_config.get("approver_role") or node_config.get("role") or "").strip()
    if role:
        department_id = (contract_department_id(db, contract)
                         if contract is not None else None)
        from .authz import role_match_sql

        match = role_match_sql("u")
        rows = []
        if department_id:
            rows = db.execute(
                f"""SELECT u.id FROM user u WHERE {match} AND u.department_id = ?
                     AND u.is_active = 1 ORDER BY u.id""",
                (role, role, department_id),
            ).fetchall()
        if not rows:
            rows = db.execute(
                f"""SELECT u.id FROM user u WHERE {match}
                     AND u.is_active = 1 ORDER BY u.id""",
                (role, role),
            ).fetchall()
        ids = [row["id"] for row in rows]
        if ids:
            return {"ids": ids, "fallback": False, "matched": "role"}

    # Last-resort fallback: any active admin (primary or secondary role).
    from .authz import role_match_sql

    row = db.execute(
        f"""SELECT u.id FROM user u WHERE {role_match_sql("u")}
             AND u.is_active = 1 ORDER BY u.id LIMIT 1""",
        ("admin", "admin"),
    ).fetchone()
    ids = [row["id"]] if row else []
    return {
        "ids": ids,
        "fallback": bool(ids) and role != "admin",
        "matched": "admin_fallback" if ids else "none",
    }


def resolve_approvers(node_config, db, contract=None):
    """Return all matching approver ids for a node (may be more than one).

    ``single`` callers only use the first id. ``or``/``and`` modes use the full
    list so one logical node can carry several votes.
    """
    return resolve_approver_detail(node_config, db, contract)["ids"]
