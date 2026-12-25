"""Unified authorization model: permission layers, subjects and position scopes.

The system has two authorization domains sharing one subject vocabulary
(**user / department / position**):

1. **Permission rules** (menus and action capabilities) resolve in layers:
   role baseline → department rules (ancestor cascade) → position rules →
   personal rules.

2. **Contract-level grants** (``contract_manager``) attach capabilities
   (``view`` / ``edit`` / ``files`` / ``delete``) to a subject:

   - ``user``: one specific account;
   - ``department``: every member of that department **and its descendants**
     (consistent with the department rule cascade);
   - ``position``: every holder of that position, regardless of department.

Positions themselves carry an organizational scope:

   - ``shared``（部门通用）: available to every department;
   - ``department``（部门独有）: tied to one department and its descendants;
   - ``independent``（独立于部门）: not attached to any department
     (e.g. the built-in 系统管理员 position).

This module is the single source of truth for "which subjects does this user
belong to" and "which contract capabilities were granted"; permission checks
in ``permissions.py`` and API validation both build on it.
"""
from .org_hierarchy import (
    department_ancestor_ids, department_descendant_ids, department_id_by_name,
    is_department_within,
)
from .roles import parse_role_codes, roles_for_user

POSITION_SCOPES = (
    ("shared", "部门通用"),
    ("department", "部门独有"),
    ("independent", "独立于部门"),
)
POSITION_SCOPE_LABELS = dict(POSITION_SCOPES)
SUBJECT_LABELS = {"user": "用户", "department": "部门", "position": "职位"}

def user_role_codes(user):
    """All role codes held by a user (delegates to the single parser)."""
    return roles_for_user(user)


# 仅保留管理员角色作为超级管理员兜底；其余角色的权限全部来自权限目录键、
# 角色权限包、部门 / 职位 / 个人规则（不再按角色名称硬编码业务权限）。
def is_admin(user):
    if user is None:
        return False
    return "admin" in user_role_codes(user)


def role_match_sql(alias="u", value_sql="?"):
    """SQL condition matching a role against primary and multi-role list.

    With the default ``value_sql="?"`` pass the same role code twice as
    params; pass a column expression (e.g. ``"r.role"``) for correlated
    subqueries that need no params.
    """
    return (
        f"({alias}.role = {value_sql} OR EXISTS (SELECT 1 FROM json_each("
        f"COALESCE(NULLIF({alias}.roles, ''), '[]')) je "
        f"WHERE je.value = {value_sql}))"
    )


# ---- 数据范围（可查看的合同范围）-------------------------------------------
# 功能权限（菜单 / 按钮）与数据范围分离：职位规则只决定“能不能做”，
# 数据范围决定“能看哪些合同”。三者按包含关系递增，取已授予的最高层级：
#   self（本人经办 + 被授权） < department（仅本部门）
#   < department_tree（本部门及下级部门） < all（全部部门）
# 部门内职位（shared / department）的规则不能突破所在部门的数据范围上限；
# 只有 independent 职位、部门规则或角色/个人规则可以显式授予跨部门范围。
DATA_SCOPE_KEY_LEVELS = {
    "data_scope_department": 1,
    "data_scope_department_tree": 2,
    "data_scope_all": 3,
}
DATA_SCOPE_LEVELS = {
    "self": 0,
    "department": 1,
    "department_tree": 2,
    "all": 3,
}
DATA_SCOPE_LABELS = {
    "self": "仅本人经办及被授权合同",
    "department": "本部门合同",
    "department_tree": "本部门及下级部门合同",
    "all": "全部部门合同",
}


def data_scope_from_keys(keys):
    """Resolve the highest data-scope level present in a permission set."""
    keys = set(keys or [])
    if "data_scope_all" in keys:
        return "all"
    if "data_scope_department_tree" in keys:
        return "department_tree"
    if "data_scope_department" in keys:
        return "department"
    return "self"


def normalize_position_scope(position):
    """Effective scope for a position row/dict (legacy fallback included)."""
    if position is None:
        return "shared"
    keys = position.keys() if hasattr(position, "keys") else position
    scope = position["scope"] if "scope" in keys else None
    if scope in POSITION_SCOPE_LABELS:
        return scope
    dept_id = position["department_id"] if "department_id" in keys else None
    return "department" if dept_id else "shared"


def position_applies_to_department(db, position, department_id):
    """Whether a user in ``department_id`` may hold ``position``."""
    scope = normalize_position_scope(position)
    if scope != "department":
        # shared and independent positions can be held in any department.
        return True
    owner = position["department_id"] if "department_id" in position.keys() else None
    if not owner:
        return True
    if not department_id:
        return False
    return is_department_within(db, department_id, owner)


def user_department_id(db, user):
    """Resolve a user's department id from ``department_id`` or legacy name."""
    keys = user.keys() if hasattr(user, "keys") else []
    dept_id = user["department_id"] if "department_id" in keys else None
    if dept_id:
        return dept_id
    name = user["department"] if "department" in keys else None
    return department_id_by_name(db, name) if name else None


def user_department_scope_ids(db, user):
    """Department ids whose grants cover the user: own department + ancestors."""
    dept_id = user_department_id(db, user)
    return department_ancestor_ids(db, dept_id) if dept_id else []


def user_department_scope_targets(db, user, include_children=False):
    """``(department_ids, department_names)`` covered by a user's data scope.

    Shared by list visibility and the assignable-scope context. Names include
    the user's legacy ``department`` text so rows created before ids existed
    still match.
    """
    ids = set()
    names = set()
    keys = user.keys() if hasattr(user, "keys") else ()
    own_name = user["department"] if "department" in keys else None
    if own_name:
        names.add(own_name)
    dept_id = user_department_id(db, user)
    if not dept_id:
        return ids, names
    if include_children:
        ids = set(department_descendant_ids(db, dept_id))
    else:
        ids.add(dept_id)
    if ids:
        placeholders = ",".join("?" for _ in ids)
        rows = db.execute(
            f"SELECT id, name FROM department WHERE id IN ({placeholders})",
            list(ids),
        ).fetchall()
        for row in rows:
            names.add(row["name"])
    return ids, names


def user_position_id(user):
    if user is None:
        return None
    keys = user.keys() if hasattr(user, "keys") else []
    return user["position_id"] if "position_id" in keys else None


def subject_type_sql(alias="contract_manager"):
    """SQL expression normalising legacy rows that lack ``subject_type``."""
    return (
        f"COALESCE(NULLIF({alias}.subject_type, ''), "
        f"CASE WHEN {alias}.user_id IS NOT NULL THEN 'user' "
        f"WHEN {alias}.position_id IS NOT NULL THEN 'position' "
        f"ELSE 'department' END)"
    )


def subject_type_of(row):
    """Python equivalent of :func:`subject_type_sql` for one row/dict."""
    keys = row.keys() if hasattr(row, "keys") else ()
    raw = (row["subject_type"] if "subject_type" in keys else "") or ""
    raw = str(raw).strip()
    if raw:
        return raw
    if row["user_id"]:
        return "user"
    if row["position_id"]:
        return "position"
    return "department"


def grant_any_sql(alias="cm"):
    """SQL condition: at least one capability flag is granted."""
    return (
        f"({alias}.can_view = 1 OR {alias}.can_edit = 1 "
        f"OR {alias}.can_manage_files = 1 OR {alias}.can_delete = 1)"
    )


def grant_subject_clauses(user_id, dept_ids=(), position_id=None, cm_alias="cm"):
    """SQL clauses/params matching explicit grants for one viewer.

    Shared by single-record grant lookup (``matching_manager_grants``) and the
    list visibility predicate so the explicit-grant rules live in one place.
    """
    subject = subject_type_sql(cm_alias)
    clauses = [f"({subject} = 'user' AND {cm_alias}.user_id = ?)"]
    params = [user_id]
    dept_ids = list(dept_ids or ())
    if dept_ids:
        placeholders = ",".join("?" for _ in dept_ids)
        clauses.append(
            f"({subject} = 'department' "
            f"AND {cm_alias}.department_id IN ({placeholders}))"
        )
        params.extend(dept_ids)
    if position_id:
        if dept_ids:
            placeholders = ",".join("?" for _ in dept_ids)
            clauses.append(
                f"({subject} = 'position' AND {cm_alias}.position_id = ? "
                f"AND ({cm_alias}.department_id IS NULL "
                f"OR {cm_alias}.department_id IN ({placeholders})))"
            )
            params.append(position_id)
            params.extend(dept_ids)
        else:
            clauses.append(
                f"({subject} = 'position' AND {cm_alias}.position_id = ? "
                f"AND {cm_alias}.department_id IS NULL)"
            )
            params.append(position_id)
    return clauses, params


def matching_manager_grants(db, user, contract_id):
    """``contract_manager`` rows matching a user on one contract.

    Subjects are matched independently:
    - user: ``user_id`` equals the viewer;
    - department: the viewer's department is the grant department or below it;
    - position: the viewer holds the position and, when the row carries an
      anchor department, the viewer's department is the anchor or below it.
    """
    if user is None or not contract_id:
        return []
    dept_ids = user_department_scope_ids(db, user)
    clauses, params = grant_subject_clauses(
        user["id"], dept_ids, user_position_id(user), "cm"
    )
    return db.execute(
        f"""SELECT cm.can_view, cm.can_edit, cm.can_manage_files, cm.can_delete
              FROM contract_manager cm
             WHERE cm.contract_id = ? AND ({' OR '.join(clauses)})
               AND {grant_any_sql('cm')}""",
        [contract_id] + params,
    ).fetchall()


def flatten_grant_flags(rows):
    """Union granted capability flags; any capability implies visibility."""
    flags = {"view": False, "edit": False, "files": False, "delete": False}
    for row in rows or []:
        if row["can_view"]:
            flags["view"] = True
        if row["can_edit"]:
            flags["edit"] = True
        if row["can_manage_files"]:
            flags["files"] = True
        if row["can_delete"]:
            flags["delete"] = True
    if flags["edit"] or flags["files"] or flags["delete"]:
        flags["view"] = True
    return flags
