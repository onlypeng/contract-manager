"""Authentication decorators and contract-level data-scope checks."""
from functools import wraps

from flask import abort, flash, g, redirect, request, session, url_for

from .db import get_db
from .permission_catalog import has_permission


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


def is_contract_manager(user, contract):
    """True when the user was explicitly granted management of the contract."""
    if user is None or contract is None:
        return False
    return get_db().execute(
        "SELECT 1 FROM contract_manager WHERE contract_id = ? AND user_id = ?",
        (contract["id"], user["id"]),
    ).fetchone() is not None


def can_manage_contract(user, contract):
    """Owner or explicitly granted manager (admin/legal pass independently)."""
    if user is None or contract is None:
        return False
    return contract["owner_id"] == user["id"] or is_contract_manager(user, contract)


def can_view_contract(user, contract):
    if user is None or contract is None:
        return False
    # Soft-deleted contracts are hidden from every view, including admin.
    keys = contract.keys() if hasattr(contract, "keys") else contract
    if "deleted_at" in keys and contract["deleted_at"]:
        return False
    if user["role"] in ("admin", "legal"):
        return True
    if can_manage_contract(user, contract):
        return True
    # Anyone assigned to an approval node of this contract may view it, except
    # approvers who transferred the node away (they no longer act on it).
    node = get_db().execute(
        """SELECT 1 FROM approval_node n
             JOIN approval_instance i ON n.instance_id = i.id
            WHERE i.contract_id = ? AND n.approver_id = ?
              AND n.result != 'transferred' LIMIT 1""",
        (contract["id"], user["id"]),
    ).fetchone()
    if node:
        return True
    if user["role"] in ("business", "viewer") and user["department"]:
        return contract["department"] == user["department"]
    return False


def can_edit_contract(user, contract):
    if user is None or contract is None:
        return False
    # Archived and terminated contracts are read-only for everyone, including
    # admin/legal. This mirrors the file-level guards and the product contract.
    if contract["status"] in ("archived", "terminated"):
        return False
    if not has_permission(get_db(), user, "contract_edit"):
        return False
    if user["role"] in ("admin", "legal"):
        return True
    if not can_manage_contract(user, contract):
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

    # Every non-privileged role can see contracts they were granted to manage.
    conditions = [
        "c.id IN (SELECT contract_id FROM contract_manager WHERE user_id = ?)"
    ]
    params = [user["id"]]

    if user["role"] == "approver":
        conditions.append(
            "c.id IN (SELECT i.contract_id FROM approval_instance i "
            "JOIN approval_node n ON n.instance_id = i.id "
            "WHERE n.approver_id = ? AND n.result != 'transferred')"
        )
        params.append(user["id"])
    else:
        conditions.append("c.owner_id = ?")
        params.append(user["id"])
        if user["department"]:
            conditions.append("c.department = ?")
            params.append(user["department"])

    return "c.deleted_at IS NULL AND (" + " OR ".join(conditions) + ")", params
