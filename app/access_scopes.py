"""Unified contract ownership/authorization scopes.

Every selected department, position or user is an independent grant entry with
its own capability flags. Entries form a three-level cascade:
department -> optional position -> optional user.
"""
import json

from .authz import (
    SUBJECT_LABELS, is_admin, normalize_position_scope,
    position_applies_to_department, user_department_id, user_position_id,
)
from .org_hierarchy import department_ancestor_ids, department_descendant_ids
from .permission_catalog import (
    has_permission, user_permission_context, user_permission_keys,
)
from .utils import now_str

FLAG_LABELS = (
    ("view", "查看"), ("edit", "修改"), ("files", "管理文件"),
    ("delete", "删除"),
)


def _to_int(value):
    try:
        return int(value) if value not in (None, "", "null", 0, "0") else None
    except (TypeError, ValueError):
        return None


def flags_from_payload(payload, defaults=(1, 0, 0, 0)):
    source = payload.get("permissions") if isinstance(payload, dict) else {}
    if not isinstance(source, dict):
        source = payload if isinstance(payload, dict) else {}

    def pick(names, default):
        for name in names:
            if name in source:
                return 1 if source[name] else 0
        return default

    view = pick(("view", "can_view"), defaults[0])
    edit = pick(("edit", "can_edit"), defaults[1])
    files = pick(("files", "manage_files", "can_manage_files"), defaults[2])
    delete = pick(("delete", "can_delete"), defaults[3])
    if edit or files or delete:
        view = 1
    return view, edit, files, delete


def flags_text(view, edit, files, delete):
    labels = [
        label for (_key, label), on in zip(FLAG_LABELS, (view, edit, files, delete))
        if on
    ]
    return "、".join(labels) or "无权限"


def actor_flag_ceiling(db, user, contract=None, owner_id=None,
                       assume_owner=False):
    """Local capabilities ``user`` may hand out on a contract.

    Contract-local capabilities are authoritative: an owner, super-admin or
    ``contract:manage_all`` holder owns all four abilities on that contract, so
    the ceiling matches those abilities.  Other actors are bounded by their
    role keys.  ``assume_owner`` is used by the create page (the caller will
    become the owner of the new contract).
    """
    keys = user_permission_keys(db, user)
    owner_like = (
        assume_owner
        or is_admin(user)
        or (owner_id is not None and owner_id == user["id"])
        or (contract is not None and contract["owner_id"] == user["id"])
    )
    if owner_like:
        return {"view": True, "edit": True, "files": True, "delete": True}
    oversight = "contract:manage_all" in keys
    return {
        "view": True,
        "edit": oversight or "contract:update" in keys,
        "files": oversight or "contract_file:manage" in keys,
        "delete": "contract:delete" in keys,
    }


def actor_assign_context(db, user):
    """Departments/users an actor may authorize, derived from data scope."""
    keys = user_permission_keys(db, user)
    scope = user_permission_context(db, user).data_scope
    dept_rows = db.execute(
        "SELECT id, name, parent_id, sort_order FROM department "
        "WHERE is_active = 1 ORDER BY sort_order, id"
    ).fetchall()
    all_ids = {row["id"] for row in dept_rows}
    own_id = user_department_id(db, user)
    if scope == "all":
        allowed = set(all_ids)
    elif scope == "department_tree":
        allowed = ({i for i in department_descendant_ids(db, own_id) if i in all_ids}
                   if own_id else set())
    else:
        allowed = {own_id} if own_id in all_ids else set()
    allowed_names = {row["name"] for row in dept_rows if row["id"] in allowed}
    return {
        "scope": scope,
        "keys": keys,
        "allowed_ids": allowed,
        "allowed_names": allowed_names,
        "department_rows": [dict(row) for row in dept_rows],
        "own_id": own_id,
    }


def access_options_payload(db, user, contract=None, assume_owner=False):
    """Candidate lists restricted by the actor's data scope and flag ceiling."""
    ctx = actor_assign_context(db, user)
    scope = ctx["scope"]
    allowed = ctx["allowed_ids"]
    allowed_names = ctx["allowed_names"]
    ceiling = actor_flag_ceiling(
        db, user, contract=contract, assume_owner=assume_owner
    )

    departments = [
        {"id": row["id"], "name": row["name"], "parent_id": row["parent_id"]}
        for row in ctx["department_rows"] if row["id"] in allowed
    ]
    active_dept_ids = {row["id"] for row in ctx["department_rows"]}

    pos_rows = db.execute(
        """SELECT p.id, p.name, p.department_id, p.scope,
                  d.name AS department_name
             FROM position p
             LEFT JOIN department d ON d.id = p.department_id
            WHERE p.is_active = 1
            ORDER BY p.sort_order, p.name"""
    ).fetchall()
    positions = []
    for row in pos_rows:
        pscope = normalize_position_scope(row)
        applicable = []
        if pscope == "department" and row["department_id"]:
            applicable = [
                i for i in department_descendant_ids(db, row["department_id"])
                if i in active_dept_ids
            ]
        if scope == "self":
            continue
        if pscope == "department":
            if not set(applicable) & allowed:
                continue
        positions.append({
            "id": row["id"],
            "name": row["name"],
            "department_id": row["department_id"],
            "scope": pscope,
            "department_name": row["department_name"],
            "applicable_department_ids": applicable,
        })

    user_rows = db.execute(
        "SELECT id, username, display_name, department, department_id, position_id "
        "FROM user WHERE is_active = 1 ORDER BY display_name"
    ).fetchall()
    users = []
    for row in user_rows:
        if scope == "self":
            if row["id"] != user["id"]:
                continue
        elif scope != "all":
            if row["department_id"] is not None:
                if row["department_id"] not in allowed:
                    continue
            elif (row["department"] or "").strip() not in allowed_names:
                continue
        users.append(dict(row))

    return {
        "departments": departments,
        "positions": positions,
        "users": users,
        "flag_ceiling": ceiling,
        "assign_scope": {
            "scope": scope,
            "department_ids": sorted(allowed),
            "can_grant_departments": scope != "self",
            "can_grant_positions": scope != "self",
            "allow_ungrouped_positions": scope == "all",
        },
    }


def _resolve_department_target(db, user, ctx, dept_id, errors, prefix):
    if dept_id is None:
        errors.append(f"{prefix}请选择有效的部门。")
        return None
    row = db.execute(
        "SELECT id, name FROM department WHERE id = ? AND is_active = 1",
        (dept_id,),
    ).fetchone()
    if row is None:
        errors.append(f"{prefix}请选择有效的启用部门。")
        return None
    if ctx["scope"] == "self":
        errors.append(f"{prefix}当前权限仅可授权给本人。")
        return None
    if row["id"] not in ctx["allowed_ids"]:
        errors.append(f"{prefix}所选部门超出你的可授权范围。")
        return None
    return row


def _resolve_position_target(db, user, ctx, pos_raw, anchor_raw, errors, prefix):
    pos_id = _to_int(pos_raw)
    row = db.execute(
        """SELECT p.id, p.name, p.department_id, p.scope,
                  d.name AS department_name
             FROM position p
             LEFT JOIN department d ON d.id = p.department_id
            WHERE p.id = ? AND p.is_active = 1""",
        (pos_id,),
    ).fetchone() if pos_id else None
    if row is None:
        errors.append(f"{prefix}请选择有效的启用职位。")
        return None, None, None
    if ctx["scope"] == "self":
        errors.append(f"{prefix}当前权限仅可授权给本人。")
        return None, None, None
    pscope = normalize_position_scope(row)
    anchor_id = _to_int(anchor_raw)
    if anchor_id is not None:
        anchor = _resolve_department_target(
            db, user, ctx, anchor_id, errors, prefix
        )
        if anchor is None:
            return None, None, None
        if not position_applies_to_department(db, row, anchor_id):
            errors.append(f"{prefix}职位不适用于所选部门。")
            return None, None, None
        return anchor_id, row, anchor["name"]
    if pscope == "department":
        owner_id = row["department_id"]
        if not owner_id:
            errors.append(f"{prefix}该职位缺少所属部门，无法授权。")
            return None, None, None
        owner = db.execute(
            "SELECT id, name FROM department WHERE id = ?", (owner_id,)
        ).fetchone()
        if owner is None or owner["id"] not in ctx["allowed_ids"]:
            errors.append(f"{prefix}请选择部门以限定该职位的授权范围。")
            return None, None, None
        return owner_id, row, owner["name"]
    if ctx["scope"] != "all":
        errors.append(f"{prefix}请先选择部门以限定授权范围。")
        return None, None, None
    return None, row, None


def _resolve_user_target(db, item, errors, prefix):
    username = (item.get("username") or "").strip()
    target_id = _to_int(item.get("user_id"))
    if target_id is None and "id" in item and not username:
        target_id = _to_int(item.get("id"))
    if username:
        row = db.execute(
            "SELECT * FROM user WHERE username = ? AND is_active = 1",
            (username,),
        ).fetchone()
    elif target_id:
        row = db.execute(
            "SELECT * FROM user WHERE id = ? AND is_active = 1", (target_id,)
        ).fetchone()
    else:
        row = None
    if row is None:
        errors.append(f"{prefix}请选择有效的启用用户。")
        return None
    return row


def _validate_user_target_scope(db, user, ctx, target, item, errors, prefix):
    if target["id"] == user["id"]:
        return True
    if ctx["scope"] == "self":
        errors.append(f"{prefix}当前权限仅可授权给本人。")
        return False
    if ctx["scope"] != "all":
        dept_id = target["department_id"] if "department_id" in target.keys() else None
        if dept_id is not None:
            inside = dept_id in ctx["allowed_ids"]
        else:
            inside = (target["department"] or "").strip() in ctx["allowed_names"]
        if not inside:
            errors.append(f"{prefix}所选人员超出你的可授权范围。")
            return False
    raw_dept = _to_int(item.get("department_id"))
    if raw_dept is not None and "department_id" in item:
        if target["department_id"] is None:
            errors.append(f"{prefix}所选人员不属于指定部门。")
            return False
        if raw_dept not in department_ancestor_ids(db, target["department_id"]):
            errors.append(f"{prefix}所选人员不属于指定部门。")
            return False
    raw_pos = _to_int(item.get("position_id"))
    if raw_pos is not None and "position_id" in item:
        if target["position_id"] != raw_pos:
            errors.append(f"{prefix}所选人员不匹配指定职位。")
            return False
    return True


def check_flags_allowed(ceiling, flags, errors, prefix):
    view, edit, files, delete = flags
    if not (view or edit or files or delete):
        errors.append(f"{prefix}请至少勾选一项权限。")
        return False
    over = []
    if edit and not ceiling["edit"]:
        over.append("修改")
    if files and not ceiling["files"]:
        over.append("管理文件")
    if delete and not ceiling["delete"]:
        over.append("删除")
    if over:
        errors.append(
            f"{prefix}不能授予超出自身权限范围的权限：{'、'.join(over)}。"
        )
        return False
    return True


def _parse_one_scope(db, user, ctx, ceiling, item, errors, prefix,
                     defaults, owner_id):
    flags = flags_from_payload(item, defaults=defaults)
    if not check_flags_allowed(ceiling, flags, errors, prefix):
        return None
    view, edit, files, delete = flags
    stype = (item.get("subject_type") or item.get("target_type")
             or item.get("type") or "").strip().lower()
    if not stype:
        if item.get("user_id") or item.get("username"):
            stype = "user"
        elif item.get("position_id"):
            stype = "position"
        elif item.get("department_id") or item.get("id"):
            stype = "department"
    if stype == "department":
        raw = item.get("department_id") if "department_id" in item else item.get("id")
        dept = _resolve_department_target(db, user, ctx, _to_int(raw), errors, prefix)
        if dept is None:
            return None
        return {
            "subject_type": "department", "user_id": None,
            "department_id": dept["id"], "position_id": None,
            "view": view, "edit": edit, "files": files, "delete": delete,
            "label": f"部门「{dept['name']}」",
            "flags_text": flags_text(view, edit, files, delete),
        }
    if stype == "position":
        raw_pos = item.get("position_id") if "position_id" in item else item.get("id")
        raw_anchor = (item.get("department_id") if "department_id" in item
                      else item.get("anchor_department_id"))
        anchor, pos, anchor_name = _resolve_position_target(
            db, user, ctx, raw_pos, raw_anchor, errors, prefix
        )
        if pos is None:
            return None
        label = (f"部门「{anchor_name}」/ 职位「{pos['name']}」"
                 if anchor else f"职位「{pos['name']}」（无部门限定）")
        return {
            "subject_type": "position", "user_id": None,
            "department_id": anchor, "position_id": pos["id"],
            "view": view, "edit": edit, "files": files, "delete": delete,
            "label": label,
            "flags_text": flags_text(view, edit, files, delete),
        }
    if stype == "user":
        target = _resolve_user_target(db, item, errors, prefix)
        if target is None:
            return None
        if owner_id is not None and target["id"] == owner_id:
            return None
        if not _validate_user_target_scope(
            db, user, ctx, target, item, errors, prefix
        ):
            return None
        return {
            "subject_type": "user", "user_id": target["id"],
            "department_id": None, "position_id": None,
            "view": view, "edit": edit, "files": files, "delete": delete,
            "label": f"用户「{target['display_name']}」",
            "flags_text": flags_text(view, edit, files, delete),
        }
    errors.append(f"{prefix}授权对象类型无效。")
    return None


def parse_scope_items(db, user, raw, errors, owner_id=None,
                      defaults=(1, 0, 0, 0), contract=None):
    """Validate new/old scope payloads and return atomic insert specs."""
    if raw in (None, "", []):
        return []
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (ValueError, TypeError):
            errors.append("合同归属与授权范围参数无效。")
            return []
    if not isinstance(raw, list):
        errors.append("合同归属与授权范围参数无效。")
        return []
    if not has_permission(db, user, "contract:grant"):
        errors.append("你没有权限指定合同归属与管理人。")
        return []
    ctx = actor_assign_context(db, user)
    ceiling = actor_flag_ceiling(
        db, user, contract=contract, owner_id=owner_id
    )
    specs = []
    index_by_key = {}
    for index, item in enumerate(raw, start=1):
        prefix = f"第 {index} 项授权范围"
        if not isinstance(item, dict):
            errors.append(f"{prefix}参数无效。")
            continue
        spec = _parse_one_scope(
            db, user, ctx, ceiling, item, errors, prefix, defaults, owner_id
        )
        if spec is None:
            continue
        key = (spec["subject_type"], spec["department_id"],
               spec["position_id"], spec["user_id"])
        existing = index_by_key.get(key)
        if existing is not None:
            merged = specs[existing]
            merged["view"] = int(bool(merged["view"] or spec["view"]))
            merged["edit"] = int(bool(merged["edit"] or spec["edit"]))
            merged["files"] = int(bool(merged["files"] or spec["files"]))
            merged["delete"] = int(bool(merged["delete"] or spec["delete"]))
            merged["flags_text"] = flags_text(
                merged["view"], merged["edit"], merged["files"], merged["delete"]
            )
            continue
        index_by_key[key] = len(specs)
        specs.append(spec)
    return specs


def scope_summary(specs):
    return "；".join(
        f"{spec['label']}（{spec['flags_text']}）" for spec in specs
    )


def insert_scope_rows(db, specs, user, contract_id):
    """Insert validated specs and return their new ``contract_manager`` ids."""
    if not specs:
        return []
    granted_at = now_str()
    ids = []
    for spec in specs:
        cursor = db.execute(
            """INSERT INTO contract_manager
                 (contract_id, subject_type, user_id, department_id, position_id,
                  can_view, can_edit, can_manage_files, can_delete,
                  granted_by, granted_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (contract_id, spec["subject_type"], spec["user_id"],
             spec["department_id"], spec["position_id"],
             spec["view"], spec["edit"], spec["files"], spec["delete"],
             user["id"], granted_at),
        )
        ids.append(cursor.lastrowid)
    return ids


def insert_scope_specs(db, specs, user, contract_id):
    insert_scope_rows(db, specs, user, contract_id)
    return scope_summary(specs)
