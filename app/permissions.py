"""Authentication decorators and contract-level data-scope checks."""
from functools import wraps

from flask import abort, flash, g, redirect, request, session, url_for

from .authz import (
    data_scope_from_keys, flatten_grant_flags, matching_manager_grants,
    user_department_id, user_department_scope_ids, user_position_id,
)
from .db import get_db
from .permission_catalog import has_permission, user_permission_keys


def current_user():
    """Return the logged-in user row (cached per request) or ``None``.

    The JSON API authenticates with a bearer token and stores the resolved row
    on ``g._api_user``. A session cookie is also accepted for compatibility, so
    every permission helper works unchanged.
    """
    if not hasattr(g, "_current_user"):
        user = getattr(g, "_api_user", None)
        if user is None:
            user_id = session.get("user_id")
            if user_id is not None:
                user = get_db().execute(
                    "SELECT * FROM user WHERE id = ? AND is_active = 1", (user_id,)
                ).fetchone()
        g._current_user = user
    return g._current_user


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if current_user() is None:
            flash("请先登录。", "warning")
            target = request.full_path.rstrip("?")
            return redirect(url_for("auth.login", next=target))
        return view(*args, **kwargs)

    return wrapped


def role_required(*roles):
    """Restrict a view to the given roles; admins always pass."""

    def decorator(view):
        @wraps(view)
        @login_required
        def wrapped(*args, **kwargs):
            user = current_user()
            if user["role"] != "admin" and user["role"] not in roles:
                abort(403)
            return view(*args, **kwargs)

        return wrapped

    return decorator


def _explicit_manager_flags(user, contract):
    """Union of permission flags granted via user / department / position."""
    if user is None or contract is None:
        return {"view": False, "edit": False, "files": False, "delete": False}
    rows = matching_manager_grants(get_db(), user, contract["id"])
    return flatten_grant_flags(rows)


def contract_manager_flags(user, contract):
    """Effective capabilities of ``user`` on one contract.

    Owner / admin / legal keep full view+edit+file rights (delete still needs
    an admin or an explicit delete grant); managers get the union of grants
    matching them directly, through their department (own + ancestors) or
    through their position.
    """
    flags = {"view": False, "edit": False, "files": False, "delete": False}
    if user is None or contract is None:
        return flags
    keys = contract.keys() if hasattr(contract, "keys") else contract
    if "deleted_at" in keys and contract["deleted_at"]:
        return flags
    if user["role"] in ("admin", "legal") or contract["owner_id"] == user["id"]:
        flags.update(view=True, edit=True, files=True)
        return flags
    return _explicit_manager_flags(user, contract)


def is_contract_manager(user, contract):
    """True when the user holds an explicit manager grant on the contract."""
    if user is None or contract is None:
        return False
    return any(_explicit_manager_flags(user, contract).values())


def can_manage_contract(user, contract):
    """Owner or explicitly granted manager (any capability)."""
    if user is None or contract is None:
        return False
    return contract["owner_id"] == user["id"] or is_contract_manager(user, contract)


def can_operate_contract(user, contract):
    """Who may run edit-like lifecycle actions (submit / sign / archive / payments).

    Owners, admin/legal and managers granted the ``edit`` capability pass.
    View-only or file-only grants do not.
    """
    if user is None or contract is None:
        return False
    if user["role"] in ("admin", "legal"):
        return True
    if contract["owner_id"] == user["id"]:
        return True
    return contract_manager_flags(user, contract)["edit"]


def can_manage_contract_files(db, user, contract):
    """Who may upload / replace / delete files of a contract.

    Explicit manager grants with the ``files`` flag are scoped to that
    contract; owners additionally need the global ``contract_manage_files``
    permission key.
    """
    if user is None or contract is None:
        return False
    if user["role"] in ("admin", "legal"):
        return True
    if contract["owner_id"] == user["id"]:
        return has_permission(db, user, "contract_manage_files")
    return contract_manager_flags(user, contract)["files"]


def can_delete_contract(user, contract):
    """Soft-delete rights: admin with the key, or a manager granted ``delete``."""
    if user is None or contract is None:
        return False
    if user["role"] == "admin":
        return has_permission(get_db(), user, "contract_delete")
    return _explicit_manager_flags(user, contract)["delete"]


def contract_data_scope(user):
    """Effective contract visibility scope: self / department / department_tree / all.

    Derived from the resolved permission keys (role → department → position
    with department bounds → personal) so positions and department rules can
    grant or narrow contract visibility without touching role code.
    """
    if user is None:
        return "self"
    if user["role"] in ("admin", "legal"):
        return "all"
    return data_scope_from_keys(user_permission_keys(get_db(), user))


def _department_scope_names(db, user, include_children=False):
    """Department names covered by the user's own department (optionally subtree)."""
    names = set()
    dept_id = user_department_id(db, user)
    keys = user.keys() if hasattr(user, "keys") else []
    own_name = user["department"] if "department" in keys else None
    if own_name:
        names.add(own_name)
    if not dept_id:
        return names
    if not include_children:
        if not names:
            row = db.execute(
                "SELECT name FROM department WHERE id = ?", (dept_id,)
            ).fetchone()
            if row:
                names.add(row["name"])
        return names
    rows = db.execute("SELECT id, name, parent_id FROM department").fetchall()
    children = {}
    name_by_id = {}
    for row in rows:
        children.setdefault(row["parent_id"], []).append(row["id"])
        name_by_id[row["id"]] = row["name"]
    stack = [dept_id]
    seen = set()
    while stack:
        current = stack.pop()
        if current in seen:
            continue
        seen.add(current)
        if current in name_by_id:
            names.add(name_by_id[current])
        stack.extend(children.get(current, []))
    return names


def can_view_contract(user, contract):
    if user is None or contract is None:
        return False
    # Soft-deleted contracts are hidden from every view, including admin.
    keys = contract.keys() if hasattr(contract, "keys") else contract
    if "deleted_at" in keys and contract["deleted_at"]:
        return False
    if user["role"] in ("admin", "legal"):
        return True
    db = get_db()
    scope = contract_data_scope(user)
    if scope == "all":
        return True
    if contract_manager_flags(user, contract)["view"]:
        return True
    # Anyone assigned to an approval node of this contract may view it, except
    # approvers who transferred the node away (they no longer act on it).
    node = db.execute(
        """SELECT 1 FROM approval_node n
             JOIN approval_instance i ON n.instance_id = i.id
            WHERE i.contract_id = ? AND n.approver_id = ?
              AND n.result != 'transferred' LIMIT 1""",
        (contract["id"], user["id"]),
    ).fetchone()
    if node:
        return True
    if contract["owner_id"] == user["id"]:
        return True
    if scope == "department_tree":
        return contract["department"] in _department_scope_names(db, user, True)
    if scope == "department":
        return contract["department"] in _department_scope_names(db, user, False)
    return False


def can_edit_contract(user, contract):
    if user is None or contract is None:
        return False
    # Archived and terminated contracts are read-only for everyone, including
    # admin/legal. This mirrors the file-level guards and the product contract.
    if contract["status"] in ("archived", "terminated"):
        return False
    db = get_db()
    if user["role"] in ("admin", "legal"):
        return has_permission(db, user, "contract_edit")
    if contract["owner_id"] != user["id"]:
        # An explicit manager grant with ``edit`` is scoped to this contract,
        # so it does not additionally require the global contract_edit key.
        if not contract_manager_flags(user, contract)["edit"]:
            return False
    elif not has_permission(db, user, "contract_edit"):
        return False
    if contract["status"] == "draft":
        return True
    # External contracts are registered already signed; allow managers to
    # correct their recorded dates/group until the contract is archived.
    # Signed-entry contracts behave the same way (entered already executed).
    return (contract["source"] in ("external", "signed")
            and contract["status"] in ("approved", "signed"))


def contract_access_required(param="contract_id", action="view"):
    """Load a contract and enforce the same scope used by list queries.

    The loaded row is available to the view as ``g.contract``.
    """

    def decorator(view):
        @wraps(view)
        @login_required
        def wrapped(*args, **kwargs):
            contract_id = kwargs.get(param)
            contract = get_db().execute(
                "SELECT * FROM contract WHERE id = ?", (contract_id,)
            ).fetchone()
            if contract is None:
                abort(404)
            user = current_user()
            allowed = (can_view_contract(user, contract) if action == "view"
                       else can_edit_contract(user, contract))
            if not allowed:
                abort(403)
            g.contract = contract
            return view(*args, **kwargs)

        return wrapped

    return decorator


def visible_contract_where(user):
    """Return ``(sql_fragment, params)`` for the WHERE clause of contract lists.

    Kept in sync with :func:`can_view_contract` so the file download route
    cannot leak rows that never appear in a user's list.
    """
    if user["role"] in ("admin", "legal"):
        return "c.deleted_at IS NULL", []

    db = get_db()
    scope = contract_data_scope(user)
    if scope == "all":
        return "c.deleted_at IS NULL", []

    # Every non-privileged role can see contracts granted to it directly,
    # through its department (own + ancestors) or through its position.
    manage_scope = (
        "(can_view = 1 OR can_edit = 1 OR can_manage_files = 1 OR can_delete = 1)"
    )
    conditions = [
        "c.id IN (SELECT contract_id FROM contract_manager "
        f"WHERE user_id = ? AND {manage_scope})"
    ]
    params = [user["id"]]
    dept_ids = user_department_scope_ids(db, user)
    if dept_ids:
        placeholders = ",".join("?" for _ in dept_ids)
        conditions.append(
            "c.id IN (SELECT contract_id FROM contract_manager "
            f"WHERE department_id IN ({placeholders}) AND {manage_scope})"
        )
        params.extend(dept_ids)
    position_id = user_position_id(user)
    if position_id:
        conditions.append(
            "c.id IN (SELECT contract_id FROM contract_manager "
            f"WHERE position_id = ? AND {manage_scope})"
        )
        params.append(position_id)

    if user["role"] == "approver":
        conditions.append(
            "c.id IN (SELECT i.contract_id FROM approval_instance i "
            "JOIN approval_node n ON n.instance_id = i.id "
            "WHERE n.approver_id = ? AND n.result != 'transferred')"
        )
        params.append(user["id"])

    conditions.append("c.owner_id = ?")
    params.append(user["id"])

    if scope == "department_tree":
        names = sorted(_department_scope_names(db, user, True))
        if names:
            placeholders = ",".join("?" for _ in names)
            conditions.append(f"c.department IN ({placeholders})")
            params.extend(names)
    elif scope == "department":
        names = sorted(_department_scope_names(db, user, False))
        if names:
            placeholders = ",".join("?" for _ in names)
            conditions.append(f"c.department IN ({placeholders})")
            params.extend(names)

    return "c.deleted_at IS NULL AND (" + " OR ".join(conditions) + ")", params
