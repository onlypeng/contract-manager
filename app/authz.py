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
    department_ancestor_ids, department_id_by_name, is_department_within,
)

POSITION_SCOPES = (
    ("shared", "部门通用"),
    ("department", "部门独有"),
    ("independent", "独立于部门"),
)
POSITION_SCOPE_LABELS = dict(POSITION_SCOPES)
SUBJECT_LABELS = {"user": "用户", "department": "部门", "position": "职位"}
MANAGER_FLAG_LABELS = (
    ("view", "查看"),
    ("edit", "修改"),
    ("files", "管理文件"),
    ("delete", "删除"),
)

# 角色只作为权限基线；这两个角色在合同级能力上保留“特权”兜底。
# 数据可见范围不再按角色硬编码（由 data_scope_* 权限键表达），以便个人
# 规则 / 部门规则可以显式收回。
PRIVILEGED_ROLES = ("admin", "legal")


def is_privileged(user):
    """Whether the user holds a built-in privileged role (admin / legal)."""
    if user is None:
        return False
    keys = user.keys() if hasattr(user, "keys") else []
    return "role" in keys and user["role"] in PRIVILEGED_ROLES


def is_admin(user):
    if user is None:
        return False
    keys = user.keys() if hasattr(user, "keys") else []
    return "role" in keys and user["role"] == "admin"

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


def user_position_id(user):
    if user is None:
        return None
    keys = user.keys() if hasattr(user, "keys") else []
    return user["position_id"] if "position_id" in keys else None


def matching_manager_grants(db, user, contract_id):
    """``contract_manager`` rows matching a user on one contract.

    Matches direct user grants, department grants whose department is the
    user's own department or any ancestor of it, and grants attached to the
    user's current position.
    """
    if user is None or not contract_id:
        return []
    clauses = ["user_id = ?"]
    params = [user["id"]]
    dept_ids = user_department_scope_ids(db, user)
    if dept_ids:
        placeholders = ",".join("?" for _ in dept_ids)
        clauses.append(f"department_id IN ({placeholders})")
        params.extend(dept_ids)
    position_id = user_position_id(user)
    if position_id:
        clauses.append("position_id = ?")
        params.append(position_id)
    return db.execute(
        f"""SELECT can_view, can_edit, can_manage_files, can_delete
              FROM contract_manager
             WHERE contract_id = ? AND ({' OR '.join(clauses)})""",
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
