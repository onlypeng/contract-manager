"""Authentication decorators and contract-level data-scope checks."""
from functools import wraps

from flask import abort, flash, g, redirect, request, session, url_for

from .db import get_db
from .org_hierarchy import department_id_by_name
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


def _user_department_id(db, user):
    keys = user.keys() if hasattr(user, "keys") else []
    dept_id = user["department_id"] if "department_id" in keys else None
    if dept_id:
        return dept_id
    name = user["department"] if "department" in keys else None
    return department_id_by_name(db, name) if name else None


def _explicit_manager_flags(db, user, contract):
    """Union of permission flags granted directly or through the department."""
    flags = {"view": False, "edit": False, "files": False, "delete": False}
    if user is None or contract is None:
        return flags
    dept_id = _user_department_id(db, user)
    rows = db.execute(
        """SELECT can_view, can_edit, can_manage_files, can_delete
             FROM contract_manager
            WHERE contract_id = ?
              AND (user_id = ? OR (? IS NOT NULL AND department_id = ?))""",
        (contract["id"], user["id"], dept_id, dept_id),
    ).fetchall()
    for row in rows:
        if row["can_view"]:
            flags["view"] = True
        if row["can_edit"]:
            flags["edit"] = True
        if row["can_manage_files"]:
            flags["files"] = True
        if row["can_delete"]:
            flags["delete"] = True
    # Any granted capability implies visibility of the contract.
    if flags["edit"] or flags["files"] or flags["delete"]:
        flags["view"] = True
    return flags


def contract_manager_flags(user, contract):
    """Effective capabilities of ``user`` on one contract.

    Owner / admin / legal keep full view+edit+file rights (delete still needs
    an admin or an explicit delete grant); managers get the union of grants
    matching them directly or through their department.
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
    return _explicit_manager_flags(get_db(), user, contract)


def is_contract_manager(user, contract):
    """True when the user holds an explicit manager grant on the contract."""
    if user is None or contract is None:
        return False
    flags = _explicit_manager_flags(get_db(), user, contract)
    return any(flags.values())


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
    return _explicit_manager_flags(get_db(), user, contract)["delete"]


def can_view_contract(user, contract):
    if user is None or contract is None:
        return False
    # Soft-deleted contracts are hidden from every view, including admin.
    keys = contract.keys() if hasattr(contract, "keys") else contract
    if "deleted_at" in keys and contract["deleted_at"]:
        return False
    if user["role"] in ("admin", "legal"):
        return True
    if contract_manager_flags(user, contract)["view"]:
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

    # Every non-privileged role can see contracts they were granted to manage,
    # either directly or through their department.
    manage_scope = (
        "(can_view = 1 OR can_edit = 1 OR can_manage_files = 1 OR can_delete = 1)"
    )
    conditions = [
        "c.id IN (SELECT contract_id FROM contract_manager "
        f"WHERE user_id = ? AND {manage_scope})"
    ]
    params = [user["id"]]
    dept_id = _user_department_id(get_db(), user)
    if dept_id:
        conditions.append(
            "c.id IN (SELECT contract_id FROM contract_manager "
            f"WHERE department_id = ? AND {manage_scope})"
        )
        params.append(dept_id)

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
