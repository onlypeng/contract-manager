"""Single source of truth for contract visibility.

A :class:`VisibilitySpec` captures the viewer's identity, data scope and
grant-matching anchors, then compiles one SQL predicate that covers every
visibility path:

* contract owner;
* explicit ``contract_manager`` grants matching the user directly, through
  their department (own + ancestors) or through their position (with the
  optional anchor department), including grants whose target lies inside the
  viewer's data-scope department subtree;
* approval-node assignees (excluding transferred nodes);
* the viewer's data-scope department (own or subtree) and legacy department
  names for rows created before ``department_id`` existed.

List queries call :func:`visible_contract_where`; single-record checks run the
very same predicate with ``c.id = ?``. There is no second in-memory copy of the
inclusion rules to keep in sync.
"""
from dataclasses import dataclass

from .authz import (
    grant_any_sql, grant_subject_clauses, subject_type_sql,
    user_department_scope_ids, user_department_scope_targets, user_position_id,
)
from .db import get_db
from .permission_catalog import user_permission_context


@dataclass(frozen=True)
class VisibilitySpec:
    user_id: int | None
    unrestricted: bool
    scope: str = "self"
    grant_dept_ids: tuple = ()
    position_id: int | None = None
    scope_ids: tuple = ()
    scope_names: tuple = ()

    def predicate(self, alias="c"):
        """Compile the visibility spec into a SQL predicate + params."""
        deleted = f"{alias}.deleted_at IS NULL"
        if self.user_id is None:
            return f"{deleted} AND 0", []
        if self.unrestricted:
            return deleted, []

        subject = subject_type_sql("cm")
        grant_any = grant_any_sql("cm")
        conditions = []
        params = []

        # Explicit grants shared with matching_manager_grants.
        clauses, grant_params = grant_subject_clauses(
            self.user_id, self.grant_dept_ids, self.position_id, "cm"
        )
        conditions.append(
            f"{alias}.id IN (SELECT cm.contract_id FROM contract_manager cm "
            f"WHERE ({' OR '.join(clauses)}) AND {grant_any})"
        )
        params.extend(grant_params)

        # Any user assigned to an approval node may see that contract.
        conditions.append(
            f"{alias}.id IN (SELECT i.contract_id FROM approval_instance i "
            "JOIN approval_node n ON n.instance_id = i.id "
            "WHERE n.approver_id = ? AND n.result != 'transferred')"
        )
        params.append(self.user_id)

        conditions.append(f"{alias}.owner_id = ?")
        params.append(self.user_id)

        if self.scope in ("department_tree", "department"):
            ids = list(self.scope_ids)
            names = list(self.scope_names)
            if ids:
                ph = ",".join("?" for _ in ids)
                conditions.append(
                    f"({alias}.department_id IN ({ph}) OR "
                    f"{alias}.id IN (SELECT cm.contract_id FROM contract_manager cm "
                    f"WHERE {subject} IN ('department', 'position') "
                    f"AND cm.department_id IN ({ph}) AND {grant_any}))"
                )
                params.extend(ids)
                params.extend(ids)
                conditions.append(
                    f"{alias}.id IN (SELECT cm.contract_id FROM contract_manager cm "
                    "JOIN user u ON u.position_id = cm.position_id "
                    f"WHERE {subject} = 'position' AND cm.department_id IS NULL "
                    "AND u.is_active = 1 "
                    f"AND u.department_id IN ({ph}) AND {grant_any})"
                )
                params.extend(ids)
                conditions.append(
                    f"{alias}.id IN (SELECT cm.contract_id FROM contract_manager cm "
                    "JOIN user u ON u.id = cm.user_id "
                    f"WHERE {subject} = 'user' "
                    f"AND u.department_id IN ({ph}) AND {grant_any})"
                )
                params.extend(ids)
            if names:
                ph = ",".join("?" for _ in names)
                conditions.append(
                    f"({alias}.department_id IS NULL AND {alias}.department IN ({ph}))"
                )
                params.extend(names)
                conditions.append(
                    f"{alias}.id IN (SELECT cm.contract_id FROM contract_manager cm "
                    "JOIN user u ON u.position_id = cm.position_id "
                    f"WHERE {subject} = 'position' AND cm.department_id IS NULL "
                    "AND u.is_active = 1 AND u.department_id IS NULL "
                    f"AND u.department IN ({ph}) AND {grant_any})"
                )
                params.extend(names)
                conditions.append(
                    f"{alias}.id IN (SELECT cm.contract_id FROM contract_manager cm "
                    "JOIN user u ON u.id = cm.user_id "
                    f"WHERE {subject} = 'user' AND u.department_id IS NULL "
                    f"AND u.department IN ({ph}) AND {grant_any})"
                )
                params.extend(names)

        return f"{deleted} AND (" + " OR ".join(conditions) + ")", params


def contract_data_scope(user):
    """Effective contract visibility scope: self / department / department_tree / all."""
    if user is None:
        return "self"
    return user_permission_context(get_db(), user).data_scope


def _department_scope_targets(db, user, include_children=False):
    """``(department_ids, department_names)`` covered by the user's scope."""
    return user_department_scope_targets(
        db, user, include_children=include_children
    )


def build_visibility_spec(user):
    """Load viewer facts once and return the compiled-source spec."""
    if user is None:
        return VisibilitySpec(user_id=None, unrestricted=False)
    db = get_db()
    user_id = user["id"] if hasattr(user, "keys") and "id" in user.keys() else None
    scope = user_permission_context(db, user).data_scope
    if scope == "all":
        return VisibilitySpec(user_id=user_id, unrestricted=True, scope="all")
    grant_dept_ids = tuple(sorted(user_department_scope_ids(db, user)))
    position_id = user_position_id(user)
    scope_ids = ()
    scope_names = ()
    if scope in ("department", "department_tree"):
        ids, names = _department_scope_targets(
            db, user, include_children=(scope == "department_tree")
        )
        scope_ids = tuple(sorted(ids))
        scope_names = tuple(sorted(names))
    return VisibilitySpec(
        user_id=user_id,
        unrestricted=False,
        scope=scope,
        grant_dept_ids=grant_dept_ids,
        position_id=position_id,
        scope_ids=scope_ids,
        scope_names=scope_names,
    )


def visible_contract_where(user):
    """Return ``(sql_fragment, params)`` for contract list WHERE clauses."""
    return build_visibility_spec(user).predicate("c")


def is_contract_visible(user, contract_id):
    """Single-record visibility via the exact same predicate as list queries."""
    if user is None or contract_id in (None, ""):
        return False
    db = get_db()
    spec = build_visibility_spec(user)
    if spec.unrestricted:
        row = db.execute(
            "SELECT 1 FROM contract WHERE id = ? AND deleted_at IS NULL",
            (contract_id,),
        ).fetchone()
        return row is not None
    sql, params = spec.predicate("c")
    row = db.execute(
        f"SELECT 1 FROM contract c WHERE c.id = ? AND {sql}",
        [contract_id, *params],
    ).fetchone()
    return row is not None


def can_view_contract(user, contract):
    """Whether ``user`` can view the persisted contract row/dict."""
    if user is None or contract is None:
        return False
    keys = contract.keys() if hasattr(contract, "keys") else contract
    # Soft-deleted contracts are hidden from every view, including admin.
    if "deleted_at" in keys and contract["deleted_at"]:
        return False
    contract_id = contract["id"] if "id" in keys else None
    if contract_id is None:
        return False
    return is_contract_visible(user, contract_id)
