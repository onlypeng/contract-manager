"""Pure permission resolution kernel (v2 model).

Effective functional permissions are the union of active role packs only
(positive grants, implication closure applied, built-in ``admin`` wildcard).
Data visibility is resolved separately by :mod:`app.data_scope`; no
department / position / personal allow-or-deny rule layers exist anymore.

Runtime authorization, bootstrap and the explain/preview endpoints all call
:func:`resolve_permission_context`, so what is enforced and what is displayed
cannot drift apart.  This module performs no database or Flask access.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class PermissionSnapshot:
    """Inputs for one resolution.

    ``role_keys`` are already normalised catalog keys (without implication
    closure); ``data_scope`` comes from :func:`app.data_scope.scope_for_user`.
    """

    roles: tuple = ()
    role_keys: tuple = ()
    data_scope: str = "self"
    scope_source: str = "默认"
    department_path: tuple = ()
    position_scope: str = "shared"


@dataclass(frozen=True)
class KeyResolution:
    key: str
    default: bool
    effective: bool
    source: str
    # Legacy trace fields kept for the preview payload shape.
    department_rule: str | None = None
    position_rule: str | None = None
    position_restricted: bool = False
    user_rule: str | None = None


@dataclass(frozen=True)
class PermissionContext:
    roles: tuple
    role_keys: frozenset
    effective_keys: frozenset
    data_scope: str
    scope_source: str
    department_path: tuple
    position_scope: str
    keys: dict


def resolve_permission_context(snapshot, all_keys, expand=None):
    """Resolve one snapshot into effective keys, scope and per-key trace.

    ``expand`` is the implication-closure function from ``permission_catalog``;
    when omitted the keys are used as-is (kept for unit-level simplicity).
    """
    all_key_set = set(all_keys)
    roles = tuple(snapshot.roles or ())
    raw_role_keys = set(snapshot.role_keys or ())
    is_admin = "admin" in roles
    if is_admin:
        effective = set(all_key_set)
    else:
        expanded = set(expand(raw_role_keys)) if expand else set(raw_role_keys)
        effective = expanded & all_key_set

    keys = {}
    for key in all_keys:
        granted = key in effective
        keys[key] = KeyResolution(
            key=key,
            default=granted,
            effective=granted,
            source="角色" if granted else "未授予",
        )

    data_scope = "all" if is_admin else snapshot.data_scope
    return PermissionContext(
        roles=roles,
        role_keys=frozenset(raw_role_keys),
        effective_keys=frozenset(effective),
        data_scope=data_scope,
        scope_source="管理员" if is_admin else (snapshot.scope_source or "默认"),
        department_path=tuple(snapshot.department_path or ()),
        position_scope=snapshot.position_scope or "shared",
        keys=keys,
    )
