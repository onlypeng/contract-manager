"""Authentication decorators and contract-level data-scope checks."""
from functools import wraps

from flask import abort, flash, g, redirect, request, session, url_for

from .authz import (
    flatten_grant_flags, is_admin, matching_manager_grants,
    user_department_scope_targets,
)
from .db import get_db
from .permission_catalog import (
    has_permission, user_permission_context, user_permission_keys,
)
from .visibility import (
    can_view_contract, contract_data_scope, visible_contract_where,
)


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


def _explicit_grant_rows(user, contract, db=None):
    if user is None or contract is None:
        return []
    return matching_manager_grants(db or get_db(), user, contract["id"])


def _explicit_manager_flags(user, contract):
    """Union of permission flags granted via user / department / position."""
    if user is None or contract is None:
        return {"view": False, "edit": False, "files": False, "delete": False}
    return flatten_grant_flags(_explicit_grant_rows(user, contract))


def _has_oversight(user, db=None):
    """Whether the user holds the cross-owner contract management key."""
    if user is None:
        return False
    return has_permission(db or get_db(), user, "contract:manage_all")


def _in_org_scope(user, contract, db=None):
    """Whether the contract belongs to the user's org data-scope ledger."""
    if user is None or contract is None:
        return False
    db = db or get_db()
    scope = user_permission_context(db, user).data_scope
    if scope == "all":
        return True
    if scope not in ("department", "department_tree"):
        return False
    ids, names = user_department_scope_targets(
        db, user, include_children=(scope == "department_tree")
    )
    keys = contract.keys() if hasattr(contract, "keys") else ()
    dept_id = contract["department_id"] if "department_id" in keys else None
    if dept_id:
        return dept_id in ids
    name = contract["department"] if "department" in keys else None
    return bool(name and name in names)


def contract_manager_flags(user, contract, db=None):
    """Single source of truth for local capabilities of ``user`` on one contract.

    Decision order (v2 model):

    1. super-admin or contract owner → all four local capabilities;
    2. ``contract:manage_all`` holder → view/edit/files on any visible contract;
       delete requires either ``contract:delete`` or an explicit delete ACL
       grant on that contract (the resource exception wins over the role key);
    3. an explicit contract ACL grant matching the user → union of its flags
       (the explicit share is authoritative for that contract);
    4. otherwise the role path: role functional keys apply to contracts inside
       the user's org data scope (containment / approval visibility is read-only).

    ``actor_flag_ceiling`` derives grantable capabilities from this function so
    "what I can do" and "what I can hand out" can never diverge.
    """
    flags = {"view": False, "edit": False, "files": False, "delete": False}
    if user is None or contract is None:
        return flags
    keys = contract.keys() if hasattr(contract, "keys") else contract
    if "deleted_at" in keys and contract["deleted_at"]:
        return flags
    if is_admin(user) or contract["owner_id"] == user["id"]:
        flags.update(view=True, edit=True, files=True, delete=True)
        return flags
    db = db or get_db()
    rows = _explicit_grant_rows(user, contract, db)
    if _has_oversight(user, db):
        flags.update(view=True, edit=True, files=True)
        if rows:
            flags["delete"] = bool(flatten_grant_flags(rows)["delete"])
        else:
            flags["delete"] = has_permission(db, user, "contract:delete")
        return flags
    if rows:
        return flatten_grant_flags(rows)
    if not can_view_contract(user, contract):
        return flags
    flags["view"] = True
    if not _in_org_scope(user, contract, db):
        return flags
    flags.update(
        edit=has_permission(db, user, "contract:update"),
        files=has_permission(db, user, "contract_file:manage"),
        delete=has_permission(db, user, "contract:delete"),
    )
    return flags


def contract_capability_ceiling(db, user):
    """Role-level contract capability ceiling when no concrete contract exists.

    Used by permission diagnostics and preview options before a contract is
    created. Once a contract is known, ``contract_manager_flags`` is the only
    authority (it also accounts for ownership, ACL exceptions and data scope).
    """
    if user is None:
        return {"view": False, "edit": False, "files": False, "delete": False}
    if is_admin(user):
        return {"view": True, "edit": True, "files": True, "delete": True}
    keys = user_permission_keys(db, user)
    oversight = "contract:manage_all" in keys
    return {
        "view": True,
        "edit": oversight or "contract:update" in keys,
        "files": oversight or "contract_file:manage" in keys,
        "delete": "contract:delete" in keys,
    }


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

    Owners, admins, ``contract:manage_all`` holders and managers granted the
    ``edit`` capability pass. View-only or file-only grants do not.
    """
    if user is None or contract is None:
        return False
    return contract_manager_flags(user, contract)["edit"]


def can_manage_contract_files(db, user, contract):
    """Who may upload / replace / delete files of a contract.

    Contract-local capability: owner / super-admin / explicit ``files`` grant
    or the role key ``contract_file:manage`` on a visible contract.
    """
    if user is None or contract is None:
        return False
    return contract_manager_flags(user, contract, db)["files"]


def can_grant_managers(user, contract):
    """Who may add / adjust / remove contract managers.

    The contract owner, admin or a ``contract:manage_all`` holder who also
    holds ``contract:grant`` may grant rights. Managers who were granted edit or
    file capabilities cannot re-grant them to others (no delegation chain).
    Grantable flags are bounded by ``actor_flag_ceiling``, which derives from
    the actor's own contract-local capabilities. Contract status
    (archived/terminated) is checked by the caller so a status conflict can
    still surface as 409.
    """
    if user is None or contract is None:
        return False
    db = get_db()
    if not has_permission(db, user, "contract:grant"):
        return False
    return (contract["owner_id"] == user["id"] or _has_oversight(user, db))


def can_delete_contract(user, contract):
    """Soft-delete rights: contract-local ``delete`` capability."""
    if user is None or contract is None:
        return False
    return contract_manager_flags(user, contract)["delete"]


def can_edit_contract(user, contract):
    if user is None or contract is None:
        return False
    # Archived and terminated contracts are read-only for everyone, including
    # admin.
    if contract["status"] in ("archived", "terminated"):
        return False
    if not contract_manager_flags(user, contract)["edit"]:
        return False
    if contract["status"] == "draft":
        return True
    # External and signed-entry contracts are registered already signed/executed;
    # allow managers to correct their recorded dates/group until archived.
    return (contract["source"] in ("external", "signed")
            and contract["status"] in ("approved", "signed"))


def contract_capabilities(user, contract):
    """Single capability snapshot shared by detail API and write endpoints.

    Keeping this in one function avoids the detail page and the backend
    disagreeing about what a manager may do.
    """
    db = get_db()
    keys = user_permission_keys(db, user)

    def can(key):
        return key in keys

    editable = contract["status"] not in ("archived", "terminated")
    flags = contract_manager_flags(user, contract, db)
    can_operate = flags["edit"]
    return {
        "editable": editable,
        "privileged": _has_oversight(user, db),
        "can_manage": flags["view"],
        "can_edit": can_edit_contract(user, contract),
        "can_grant": editable and can_grant_managers(user, contract),
        "can_write_files": editable and flags["files"],
        "can_submit": (contract["status"] == "draft"
                       and can_operate and can("contract:submit")),
        "can_sign": (contract["status"] == "approved"
                     and can_operate and can("contract:sign")),
        "can_archive": (contract["status"] == "signed"
                        and can_operate and can("contract:archive")),
        "can_renew": (contract["status"] in ("approved", "signed", "archived")
                      and can_operate and can("contract:renew")),
        "can_terminate": (editable and can_operate and can("contract:terminate")),
        "can_delete": flags["delete"],
    }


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
