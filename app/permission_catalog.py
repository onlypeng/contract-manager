"""Fine-grained permission catalog: menus + button/action capabilities.

Effective permissions for a user are resolved in four layers:

1. Role defaults (``admin`` / ``legal`` / ``business`` / ``approver`` /
   ``viewer``) keep the historical behaviour and act as a baseline.
2. Department rules cascade down the org tree: ancestor departments are
   applied first (root → … → the user's own department), so a child department
   may override what a parent granted or denied.
3. Position (职位) rules add or remove permissions for holders of that
   position. Positions have three organizational scopes (see ``authz.py``):
   ``shared`` 部门通用, ``department`` 部门独有 (owning department + descendants),
   and ``independent`` 独立于部门.
4. Personal rules (``user.permissions``) are the final per-user exception.

Contract-level access is layered on top through ``contract_manager`` grants,
whose subjects are **user / department (own + descendants) / position** with
per-grant ``view / edit / files / delete`` capabilities. See ``app/authz.py``
for the shared subject model.

Rules are stored as JSON arrays of permission keys; a ``!`` prefix denies the
key (e.g. ``"!contract_create"``). There is no admin-only permission domain:
system-maintenance keys (用户/部门/岗位/流程/字典/公司/邮件/日志维护) live in
the same catalog and may be granted to any position or department, so company
functions are expressed as positions (the built-in 系统管理员 position carries
the system-maintenance package). The ``admin`` role baseline still holds every
key as a super-admin safety net.
"""
import json

from flask import g, has_app_context

from .authz import (
    DATA_SCOPE_KEY_LEVELS, DATA_SCOPE_LABELS, DATA_SCOPE_LEVELS,
    data_scope_from_keys, is_admin, is_privileged,
)
from .org_hierarchy import department_chain_rows, department_id_by_name

PERMISSION_GROUPS = [
    {
        "key": "menu",
        "label": "菜单权限",
        "hint": "控制左侧导航与页面入口是否可见",
        "items": [
            {"key": "menu_dashboard", "label": "工作台"},
            {"key": "menu_contracts", "label": "合同台账"},
            {"key": "menu_signed_contracts", "label": "已签合同"},
            {"key": "menu_approvals", "label": "待办审批"},
            {"key": "menu_notifications", "label": "通知中心"},
            {"key": "menu_groups", "label": "分组管理"},
            {"key": "menu_group_summary", "label": "分组汇总"},
            {"key": "menu_contract_tags", "label": "标签管理"},
            {"key": "menu_counterparties", "label": "相对方管理"},
            {"key": "menu_templates", "label": "模板管理"},
            {"key": "menu_template_guide", "label": "模板制作说明"},
            {"key": "menu_users", "label": "用户与角色"},
            {"key": "menu_departments", "label": "部门管理"},
            {"key": "menu_positions", "label": "岗位管理"},
            {"key": "menu_flows", "label": "审批流程"},
            {"key": "menu_dictionaries", "label": "数据字典"},
            {"key": "menu_company", "label": "公司信息"},
            {"key": "menu_email", "label": "邮件设置"},
            {"key": "menu_logs", "label": "操作日志"},
            {"key": "menu_system_upgrade", "label": "系统升级"},
        ],
    },
    {
        "key": "contract",
        "label": "合同操作",
        "hint": "控制台账、合同详情与编辑器上的按钮与操作",
        "items": [
            {"key": "contract_create", "label": "新建合同"},
            {"key": "contract_external", "label": "外部合同登记"},
            {"key": "contract_signed_entry", "label": "录入已签合同"},
            {"key": "contract_import", "label": "批量导入合同"},
            {"key": "contract_export", "label": "导出 Excel"},
            {"key": "contract_edit", "label": "编辑合同"},
            {"key": "contract_submit", "label": "提交审批"},
            {"key": "contract_sign", "label": "标记已签署"},
            {"key": "contract_renew", "label": "合同续期"},
            {"key": "contract_archive", "label": "归档合同"},
            {"key": "contract_terminate", "label": "终止合同"},
            {"key": "contract_delete", "label": "删除合同（管理员）"},
            {"key": "contract_manage_files", "label": "上传/管理合同文件"},
            {"key": "contract_grant", "label": "添加合同管理人"},
            {"key": "contract_approve", "label": "审批待办（通过/退回/转交）"},
            {"key": "payment_manage", "label": "收付款管理"},
            {"key": "supplement_manage", "label": "补充协议管理"},
        ],
    },
    {
        "key": "data",
        "label": "数据范围",
        "hint": "控制可查看的合同范围（按最高层级生效）；部门内职位的规则受所在部门数据范围限制，跨部门查看需授予部门、独立职位或个人",
        "items": [
            {"key": "data_scope_all", "label": "查看全部部门合同（跨部门）"},
            {"key": "data_scope_department_tree", "label": "查看本部门及下级部门合同"},
            {"key": "data_scope_department", "label": "查看本部门合同"},
        ],
    },
    {
        "key": "system",
        "label": "基础数据与系统管理",
        "hint": "控制主数据维护与系统设置操作",
        "items": [
            {"key": "group_manage", "label": "分组维护"},
            {"key": "tag_manage", "label": "标签维护"},
            {"key": "counterparty_manage", "label": "相对方维护"},
            {"key": "template_manage", "label": "模板维护"},
            {"key": "dict_manage", "label": "数据字典维护"},
            {"key": "flow_manage", "label": "审批流程维护"},
            {"key": "user_manage", "label": "用户维护"},
            {"key": "department_manage", "label": "部门维护"},
            {"key": "position_manage", "label": "岗位维护"},
            {"key": "company_manage", "label": "公司信息维护"},
            {"key": "email_manage", "label": "邮件设置维护"},
            {"key": "logs_view", "label": "操作日志查看"},
            {"key": "system_upgrade", "label": "执行系统升级"},
        ],
    },
]

PERMISSIONS = {
    item["key"]: {"key": item["key"], "label": item["label"], "group": group["key"]}
    for group in PERMISSION_GROUPS
    for item in group["items"]
}
ALL_KEYS = tuple(PERMISSIONS)


class Perm:
    """Constants for every catalog key so business code stops using literals."""

    @classmethod
    def all(cls):
        return set(ALL_KEYS)


for _key_name in ALL_KEYS:
    setattr(Perm, _key_name.upper(), _key_name)

# ---- meta/bootstrap permissions payload (single source of truth) -----------
# The legacy boolean aliases must keep their historical names because the SPA
# consumes them directly; they are generated from the catalog rather than
# hand-maintained so a new key cannot drift out of the bootstrap payload.
MENU_PERMISSION_FIELDS = (
    ("dashboard", Perm.MENU_DASHBOARD),
    ("contracts", Perm.MENU_CONTRACTS),
    ("signed_contracts", Perm.MENU_SIGNED_CONTRACTS),
    ("approvals", Perm.MENU_APPROVALS),
    ("notifications", Perm.MENU_NOTIFICATIONS),
    ("groups", Perm.MENU_GROUPS),
    ("group_summary", Perm.MENU_GROUP_SUMMARY),
    ("counterparties", Perm.MENU_COUNTERPARTIES),
    ("templates", Perm.MENU_TEMPLATES),
    ("template_guide", Perm.MENU_TEMPLATE_GUIDE),
    ("users", Perm.MENU_USERS),
    ("departments", Perm.MENU_DEPARTMENTS),
    ("positions", Perm.MENU_POSITIONS),
    ("flows", Perm.MENU_FLOWS),
    ("dictionaries", Perm.MENU_DICTIONARIES),
    ("company", Perm.MENU_COMPANY),
    ("email", Perm.MENU_EMAIL),
    ("logs", Perm.MENU_LOGS),
    ("contract_tags", Perm.MENU_CONTRACT_TAGS),
    ("system_upgrade", Perm.MENU_SYSTEM_UPGRADE),
)

CAN_PERMISSION_FIELDS = (
    ("can_manage_groups", Perm.GROUP_MANAGE),
    ("can_manage_tags", Perm.TAG_MANAGE),
    ("can_manage_counterparties", Perm.COUNTERPARTY_MANAGE),
    ("can_manage_templates", Perm.TEMPLATE_MANAGE),
    ("can_create_contract", Perm.CONTRACT_CREATE),
    ("can_external_contract", Perm.CONTRACT_EXTERNAL),
    ("can_signed_entry", Perm.CONTRACT_SIGNED_ENTRY),
    ("can_import_contracts", Perm.CONTRACT_IMPORT),
    ("can_export_contracts", Perm.CONTRACT_EXPORT),
    ("can_edit_contract", Perm.CONTRACT_EDIT),
    ("can_submit_contract", Perm.CONTRACT_SUBMIT),
    ("can_sign_contract", Perm.CONTRACT_SIGN),
    ("can_renew_contract", Perm.CONTRACT_RENEW),
    ("can_archive_contract", Perm.CONTRACT_ARCHIVE),
    ("can_terminate_contract", Perm.CONTRACT_TERMINATE),
    ("can_delete_contract", Perm.CONTRACT_DELETE),
    ("can_manage_files", Perm.CONTRACT_MANAGE_FILES),
    ("can_grant_manager", Perm.CONTRACT_GRANT),
    ("can_approve", Perm.CONTRACT_APPROVE),
    ("can_manage_payments", Perm.PAYMENT_MANAGE),
    ("can_manage_supplements", Perm.SUPPLEMENT_MANAGE),
    ("can_manage_dicts", Perm.DICT_MANAGE),
    ("can_manage_flows", Perm.FLOW_MANAGE),
    ("can_manage_company", Perm.COMPANY_MANAGE),
    ("can_manage_users", Perm.USER_MANAGE),
    ("can_manage_departments", Perm.DEPARTMENT_MANAGE),
    ("can_manage_positions", Perm.POSITION_MANAGE),
    ("can_manage_email", Perm.EMAIL_MANAGE),
    ("can_view_logs", Perm.LOGS_VIEW),
    ("can_manage_upgrade", Perm.SYSTEM_UPGRADE),
)

# ---- shared read-access key groups used by route decorators ----------------
# Read endpoints accept any of the related menu or action keys ("menu_x OR
# manage_x"), so a capability grant implies the matching read endpoint while a
# denied menu still closes it.
CONTRACT_READ_PERMS = (
    Perm.MENU_CONTRACTS, Perm.MENU_SIGNED_CONTRACTS, Perm.MENU_DASHBOARD,
    Perm.MENU_GROUP_SUMMARY, Perm.MENU_CONTRACT_TAGS, Perm.MENU_APPROVALS,
    Perm.CONTRACT_CREATE, Perm.CONTRACT_EDIT, Perm.CONTRACT_EXTERNAL,
    Perm.CONTRACT_SIGNED_ENTRY, Perm.CONTRACT_IMPORT, Perm.CONTRACT_EXPORT,
    Perm.CONTRACT_APPROVE, Perm.CONTRACT_SUBMIT, Perm.CONTRACT_SIGN,
    Perm.CONTRACT_ARCHIVE, Perm.CONTRACT_TERMINATE, Perm.CONTRACT_DELETE,
    Perm.CONTRACT_MANAGE_FILES, Perm.CONTRACT_GRANT, Perm.CONTRACT_RENEW,
    Perm.PAYMENT_MANAGE, Perm.SUPPLEMENT_MANAGE,
)
COUNTERPARTY_READ_PERMS = (
    Perm.MENU_COUNTERPARTIES, Perm.COUNTERPARTY_MANAGE,
    Perm.CONTRACT_CREATE, Perm.CONTRACT_EDIT, Perm.CONTRACT_EXTERNAL,
    Perm.CONTRACT_SIGNED_ENTRY, Perm.TEMPLATE_MANAGE, Perm.MENU_TEMPLATES,
    Perm.MENU_CONTRACTS, Perm.MENU_SIGNED_CONTRACTS,
)
GROUP_READ_PERMS = (
    Perm.MENU_GROUPS, Perm.GROUP_MANAGE, Perm.MENU_GROUP_SUMMARY,
    Perm.MENU_CONTRACT_TAGS, Perm.TAG_MANAGE, Perm.MENU_CONTRACTS,
    Perm.MENU_DASHBOARD,
)
TAG_READ_PERMS = (
    Perm.MENU_CONTRACT_TAGS, Perm.TAG_MANAGE, Perm.MENU_CONTRACTS,
    Perm.MENU_DASHBOARD, Perm.MENU_GROUP_SUMMARY,
)
ORG_READ_PERMS = (
    Perm.MENU_USERS, Perm.USER_MANAGE, Perm.MENU_DEPARTMENTS,
    Perm.DEPARTMENT_MANAGE, Perm.MENU_POSITIONS, Perm.POSITION_MANAGE,
    Perm.MENU_FLOWS, Perm.FLOW_MANAGE,
)


def permissions_payload(perm_keys, user):
    """Build the ``permissions`` object for meta/bootstrap from one key set.

    Keeps every legacy ``menus.*`` / ``can_*`` alias for the SPA while adding
    the resolved data-scope summary so the UI can display it without guessing.
    """
    keys = set(perm_keys or [])
    scope = data_scope_from_keys(keys)
    return {
        "is_admin": is_admin(user),
        "is_privileged": is_privileged(user),
        "keys": sorted(keys),
        "data_scope": scope,
        "data_scope_label": DATA_SCOPE_LABELS.get(scope, scope),
        "menus": {field: key in keys for field, key in MENU_PERMISSION_FIELDS},
        **{field: key in keys for field, key in CAN_PERMISSION_FIELDS},
    }

_MENU_KEYS = {k for k in ALL_KEYS if k.startswith("menu_")}
_LEGAL_KEYS = _MENU_KEYS - {
    "menu_users", "menu_departments", "menu_positions", "menu_flows",
    "menu_dictionaries", "menu_company", "menu_email", "menu_logs",
} | {
    "contract_create", "contract_external", "contract_signed_entry",
    "contract_import", "contract_export", "contract_edit", "contract_submit",
    "contract_sign", "contract_renew", "contract_archive", "contract_terminate",
    "contract_manage_files", "contract_grant", "contract_approve",
    "payment_manage", "supplement_manage",
    "group_manage", "tag_manage", "counterparty_manage", "template_manage",
    "data_scope_all",
}
_BUSINESS_KEYS = {
    "menu_dashboard", "menu_contracts", "menu_signed_contracts",
    "menu_approvals", "menu_notifications",
    "contract_create", "contract_external", "contract_signed_entry",
    "contract_import", "contract_export", "contract_edit", "contract_submit",
    "contract_sign", "contract_renew", "contract_manage_files", "contract_grant",
    "contract_approve", "payment_manage", "supplement_manage",
    "data_scope_department",
}
_APPROVER_KEYS = {
    "menu_dashboard", "menu_contracts", "menu_signed_contracts",
    "menu_approvals", "menu_notifications",
    "contract_export", "contract_approve",
}
_VIEWER_KEYS = {
    "menu_dashboard", "menu_contracts", "menu_signed_contracts",
    "menu_approvals", "menu_notifications",
    "contract_export",
    "data_scope_department",
}

ROLE_DEFAULT_PERMISSIONS = {
    "admin": set(ALL_KEYS),
    "legal": set(_LEGAL_KEYS),
    "business": set(_BUSINESS_KEYS),
    "approver": set(_APPROVER_KEYS),
    "viewer": set(_VIEWER_KEYS),
}


def _raw_rule_entries(raw):
    """Yield raw rule strings from a stored JSON string / list / None."""
    if raw is None:
        return
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return
        try:
            raw = json.loads(text)
        except (TypeError, ValueError):
            yield text
            return
    if not isinstance(raw, list):
        return
    for entry in raw:
        text = str(entry or "").strip()
        if text:
            yield text


def normalize_rules(raw):
    """Parse stored JSON / list rules into ``["key", "!denied", ...]``."""
    rules = []
    for text in _raw_rule_entries(raw):
        key = text[1:] if text.startswith("!") else text
        if key in PERMISSIONS and text not in rules:
            rules.append(text)
    return rules


def rule_validation_errors(raw):
    """Return human-readable errors for unknown permission keys in rules.

    Unknown keys were previously dropped silently by ``normalize_rules`` which
    made typos in department / position / user rules invisible. Write endpoints
    now reject them with 422 instead.
    """
    errors = []
    for text in _raw_rule_entries(raw):
        key = text[1:] if text.startswith("!") else text
        if key not in PERMISSIONS and f"未知权限标识「{key}」。" not in errors:
            errors.append(f"未知权限标识「{key}」。")
    return errors


def serialize_rules(raw):
    """Normalise a submitted rule list into a compact JSON string."""
    return json.dumps(normalize_rules(raw), ensure_ascii=False)


def invalidate_permission_cache(user_id=None):
    """Drop the request-scoped resolved-key cache after rule mutations."""
    if not has_app_context():
        return
    if user_id is None:
        for attr in list(vars(g)):
            if attr.startswith("_perm_keys_"):
                delattr(g, attr)
        return
    attr = f"_perm_keys_{user_id}"
    if hasattr(g, attr):
        delattr(g, attr)


def apply_rules(base_keys, raw_rules):
    keys = set(base_keys)
    for entry in normalize_rules(raw_rules):
        if entry.startswith("!"):
            keys.discard(entry[1:])
        else:
            keys.add(entry)
    return keys


def _department_rule_levels(db, user):
    """Department rules from the root ancestor down to the user's department.

    Each entry is ``(department_name, raw_rules, is_own_department)``. Rules
    inherit downward through the org tree; a deeper department may override
    what an ancestor granted or denied.
    """
    keys = user.keys() if hasattr(user, "keys") else []
    department_id = user["department_id"] if "department_id" in keys else None
    if not department_id:
        name = user["department"] if "department" in keys else None
        department_id = department_id_by_name(db, name) if name else None
    rows = department_chain_rows(db, department_id)
    return [
        (row["name"], row["permissions"], index == len(rows) - 1)
        for index, row in enumerate(rows)
    ]


def _position_scope_of_row(row):
    if row is None:
        return "shared"
    keys = row.keys() if hasattr(row, "keys") else []
    scope = row["scope"] if "scope" in keys else None
    if scope in ("shared", "department", "independent"):
        return scope
    return "department" if row["department_id"] else "shared"


def _position_info(db, user):
    """Return ``(rules, scope)`` for the user's active position."""
    keys = user.keys() if hasattr(user, "keys") else []
    position_id = user["position_id"] if "position_id" in keys else None
    if not position_id:
        return None, "shared"
    row = db.execute(
        "SELECT permissions, is_active, scope, department_id "
        "FROM position WHERE id = ?",
        (position_id,),
    ).fetchone()
    if row is None or not row["is_active"]:
        return None, "shared"
    return row["permissions"], _position_scope_of_row(row)


def apply_position_rules(base_keys, raw_rules, position_scope="shared"):
    """Apply position rules with department-bounded data scope.

    ``shared`` / ``department`` positions (non-independent) are embedded in a
    department: their data-scope grants may not widen visibility beyond the
    ceiling already established by the role + department layers. They may
    still narrow it (allow a lower scope or deny a higher one). Only
    ``independent`` positions may grant cross-department scope on their own.
    """
    rules = normalize_rules(raw_rules)
    if not rules:
        return set(base_keys)
    if position_scope != "independent":
        cap_level = DATA_SCOPE_LEVELS[data_scope_from_keys(base_keys)]
        filtered = []
        for entry in rules:
            if entry.startswith("!"):
                filtered.append(entry)
                continue
            level = DATA_SCOPE_KEY_LEVELS.get(entry)
            if level is not None and level > cap_level:
                # 部门内职位不能突破所在部门的数据范围上限
                continue
            filtered.append(entry)
        rules = filtered
    return apply_rules(base_keys, rules)


def _user_rules(user):
    keys = user.keys() if hasattr(user, "keys") else []
    return user["permissions"] if "permissions" in keys else None


def user_permission_keys(db, user):
    """Effective set: role defaults → department → position → personal rules."""
    if user is None:
        return set()
    user_id = user["id"] if hasattr(user, "keys") and "id" in user.keys() else None
    cache_key = f"_perm_keys_{user_id}" if user_id is not None else None
    if cache_key and has_app_context():
        cached = getattr(g, cache_key, None)
        if cached is not None:
            return cached
    base = ROLE_DEFAULT_PERMISSIONS.get(user["role"], set())
    keys = set(base)
    for _name, rules, _own in _department_rule_levels(db, user):
        keys = apply_rules(keys, rules)
    pos_rules, pos_scope = _position_info(db, user)
    keys = apply_position_rules(keys, pos_rules, pos_scope)
    keys = apply_rules(keys, _user_rules(user))
    if cache_key and has_app_context():
        setattr(g, cache_key, keys)
    return keys


def has_permission(db, user, key):
    return key in user_permission_keys(db, user)


def forbidden_rule_keys(db, caller, raw_rules):
    """Permission keys a non-admin caller would grant beyond its own set.

    Used when editing position / department rule lists so a mid-level manager
    cannot escalate themselves (or anyone else) by adding permissions they do
    not hold. Admins are unrestricted; deny rules (``!key``) are always allowed.
    """
    if caller is not None and caller["role"] == "admin":
        return []
    allowed = user_permission_keys(db, caller)
    return [
        entry for entry in normalize_rules(raw_rules)
        if not entry.startswith("!") and entry not in allowed
    ]


def _rule_state(raw_rules, key):
    rules = normalize_rules(raw_rules)
    if f"!{key}" in rules:
        return "deny"
    if key in rules:
        return "allow"
    return None


def _department_preview_levels(db, department_id, own_rules=None):
    """Department chain levels for explanation/preview.

    ``own_rules`` (when not None) replaces only the leaf department's stored
    rules, so unsaved editor changes can be previewed while ancestor rules
    still cascade down.
    """
    rows = department_chain_rows(db, department_id)
    levels = []
    for index, row in enumerate(rows):
        own = index == len(rows) - 1
        rules = own_rules if (own and own_rules is not None) else row["permissions"]
        levels.append((row["name"], rules, own))
    if not rows and own_rules is not None:
        levels.append(("", own_rules, True))
    return levels


def _fetch_position_rules(db, position_id):
    if not position_id:
        return None, "shared"
    row = db.execute(
        "SELECT permissions, is_active, scope, department_id "
        "FROM position WHERE id = ?",
        (position_id,),
    ).fetchone()
    if row is None or not row["is_active"]:
        return None, "shared"
    return row["permissions"], _position_scope_of_row(row)


def permission_explanation(
    db, role, department_id=None, position_id=None, user_rules=None,
    department_rules=None, position_rules=None, department_name=None,
):
    """Explain how every permission resolves for the given inputs.

    Used by the "权限预览" dialogs so operators can see the final result and
    which layer decided it (角色默认 / 上级部门允许 / 上级部门禁止 / 部门允许 /
    部门禁止 / 岗位允许 / 岗位禁止 / 个人允许 / 个人禁止). Department rules
    cascade from ancestor departments down to the selected department; the
    nearest department that mentions a key decides the department layer.
    ``department_rules`` / ``position_rules`` may be passed explicitly to
    preview unsaved editor changes.
    """
    base = set(ROLE_DEFAULT_PERMISSIONS.get(role or "", set()))
    if not department_id and department_name:
        department_id = department_id_by_name(db, department_name)
    dept_levels = _department_preview_levels(db, department_id, department_rules)
    if position_rules is not None:
        pos_rules = position_rules
        _rules, pos_scope = _fetch_position_rules(db, position_id)
        # Explicit preview rules without an existing position default to a
        # department-bounded (shared) position.
        if not position_id:
            pos_scope = "shared"
    else:
        pos_rules, pos_scope = _fetch_position_rules(db, position_id)

    # Data-scope ceiling established by the role + department layers (before
    # the position layer). Non-independent positions cannot exceed it.
    cap_keys = set(base)
    for _name, rules, _own in dept_levels:
        cap_keys = apply_rules(cap_keys, rules)
    cap_level = DATA_SCOPE_LEVELS[data_scope_from_keys(cap_keys)]

    items = []
    effective_keys = []
    for key in ALL_KEYS:
        default = key in base
        state = default
        source = "角色默认" if default else "未授予"
        dept_state = None
        for _name, rules, own in dept_levels:
            level_state = _rule_state(rules, key)
            if level_state == "allow":
                state = True
                dept_state = "allow"
                source = "部门允许" if own else "上级部门允许"
            elif level_state == "deny":
                state = False
                dept_state = "deny"
                source = "部门禁止" if own else "上级部门禁止"

        pos_state = _rule_state(pos_rules, key)
        pos_restricted = (
            pos_state == "allow"
            and pos_scope != "independent"
            and key in DATA_SCOPE_KEY_LEVELS
            and DATA_SCOPE_KEY_LEVELS[key] > cap_level
        )
        if pos_state == "allow" and not pos_restricted:
            state = True
            source = "岗位允许"
        elif pos_state == "deny":
            state = False
            source = "岗位禁止"
        user_state = _rule_state(user_rules, key)
        if user_state == "allow":
            state = True
            source = "个人允许"
        elif user_state == "deny":
            state = False
            source = "个人禁止"

        meta = PERMISSIONS[key]
        items.append({
            "key": key,
            "label": meta["label"],
            "group": meta["group"],
            "group_label": next(
                (grp["label"] for grp in PERMISSION_GROUPS if grp["key"] == meta["group"]),
                meta["group"],
            ),
            "default": default,
            "department_rule": dept_state,
            "position_rule": pos_state,
            "position_restricted": pos_restricted,
            "user_rule": user_state,
            "effective": state,
            "source": source,
        })
        if state:
            effective_keys.append(key)
    resolved_scope = data_scope_from_keys(effective_keys)
    return {
        "role": role,
        "department_path": [name for name, _rules, _own in dept_levels if name],
        "position_scope": pos_scope,
        "data_scope": resolved_scope,
        "effective_keys": sorted(effective_keys),
        "effective_count": len(effective_keys),
        "total": len(ALL_KEYS),
        "items": items,
    }


def explain_user_permissions(db, user):
    role = user["role"]
    keys = user.keys() if hasattr(user, "keys") else []
    department_id = user["department_id"] if "department_id" in keys else None
    department_name = user["department"] if "department" in keys else None
    position_id = user["position_id"] if "position_id" in keys else None
    user_rules = user["permissions"] if "permissions" in keys else None
    return permission_explanation(
        db, role, department_id=department_id, position_id=position_id,
        user_rules=user_rules, department_name=department_name,
    )
