"""Permission catalog and resolution helpers (v2 model).

The catalog uses uniform ``resource:action`` keys.  Menus are derived from
resource read permissions and data visibility is configured separately through
:mod:`app.data_scope` policies, so roles only ever contain functional
permissions.  Write/manage keys imply the matching read key through
:data:`IMPLIES`; legacy keys are mapped only by the one-time migration.
"""
import json

from flask import g, has_app_context

from .authz import DATA_SCOPE_LABELS, DATA_SCOPE_LEVELS, is_admin
from .org_hierarchy import department_chain_rows, department_id_by_name
from .permission_kernel import PermissionSnapshot, resolve_permission_context
from .roles import roles_baseline_keys, roles_for_user

PERMISSION_GROUPS = [
    {
        "key": "contract",
        "label": "合同与审批",
        "hint": "合同台账、生命周期、文件、审批与收付款的功能操作权限",
        "items": [
            {"key": "contract:read", "label": "查看合同"},
            {"key": "contract:create", "label": "新建合同"},
            {"key": "contract:external", "label": "外部合同登记"},
            {"key": "contract:signed_entry", "label": "录入已签合同"},
            {"key": "contract:import", "label": "批量导入合同"},
            {"key": "contract:export", "label": "导出 Excel"},
            {"key": "contract:update", "label": "编辑合同"},
            {"key": "contract:submit", "label": "提交审批"},
            {"key": "contract:sign", "label": "标记已签署"},
            {"key": "contract:renew", "label": "合同续期"},
            {"key": "contract:archive", "label": "归档合同"},
            {"key": "contract:terminate", "label": "终止合同"},
            {"key": "contract:delete", "label": "删除合同"},
            {"key": "contract:grant", "label": "添加合同管理人"},
            {"key": "contract:manage_all", "label": "跨经办人管理合同"},
            {"key": "contract_file:manage", "label": "上传/管理合同文件"},
            {"key": "approval:read", "label": "待办审批查看"},
            {"key": "approval:act", "label": "审批操作（通过/退回/转交）"},
            {"key": "payment:manage", "label": "收付款管理"},
            {"key": "supplement:manage", "label": "补充协议管理"},
        ],
    },
    {
        "key": "master",
        "label": "基础数据与工作台",
        "hint": "工作台、通知与分组、标签、相对方、模板、字典、公司、邮件等主数据",
        "items": [
            {"key": "dashboard:read", "label": "工作台"},
            {"key": "notification:read", "label": "通知中心"},
            {"key": "notification:manage", "label": "通知维护（清理失效通知）"},
            {"key": "group:read", "label": "分组查看"},
            {"key": "group:manage", "label": "分组维护"},
            {"key": "tag:read", "label": "标签查看"},
            {"key": "tag:manage", "label": "标签维护"},
            {"key": "counterparty:read", "label": "相对方查看"},
            {"key": "counterparty:manage", "label": "相对方维护"},
            {"key": "template:read", "label": "模板查看"},
            {"key": "template:manage", "label": "模板维护"},
            {"key": "dictionary:read", "label": "数据字典查看"},
            {"key": "dictionary:manage", "label": "数据字典维护"},
            {"key": "company:read", "label": "公司信息查看"},
            {"key": "company:manage", "label": "公司信息维护"},
            {"key": "email:read", "label": "邮件设置查看"},
            {"key": "email:manage", "label": "邮件设置维护"},
        ],
    },
    {
        "key": "org",
        "label": "组织与权限",
        "hint": "用户、角色、部门、职位与审批流程的管理权限",
        "items": [
            {"key": "user:read", "label": "用户查看"},
            {"key": "user:manage", "label": "用户维护"},
            {"key": "role:read", "label": "角色查看"},
            {"key": "role:manage", "label": "角色权限包维护"},
            {"key": "department:read", "label": "部门查看"},
            {"key": "department:manage", "label": "部门维护"},
            {"key": "position:read", "label": "职位查看"},
            {"key": "position:manage", "label": "职位维护"},
            {"key": "flow:read", "label": "审批流程查看"},
            {"key": "flow:manage", "label": "审批流程维护"},
            {"key": "logs:read", "label": "操作日志查看"},
        ],
    },
    {
        "key": "system",
        "label": "系统维护",
        "hint": "系统升级等高危运维操作",
        "items": [
            {"key": "system:upgrade", "label": "执行系统升级"},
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
    """Constants for every catalog key (new keys + legacy alias keys)."""

    @classmethod
    def all(cls):
        return set(ALL_KEYS)


for _key_name in ALL_KEYS:
    setattr(Perm, _key_name.upper().replace(":", "_"), _key_name)

# Legacy data-scope entries are rejected with a helpful message instead of the
# generic unknown-key error (data scope is configured by policies now).
DATA_SCOPE_KEYS = (
    "data_scope_department", "data_scope_department_tree", "data_scope_all",
)
EXPLICIT_IMPLIES = {
    "contract:external": ("contract:read",),
    "contract:signed_entry": ("contract:read",),
    "contract:import": ("contract:read",),
    "contract:export": ("contract:read",),
    "contract:create": ("contract:read",),
    "contract:update": ("contract:read",),
    "contract:submit": ("contract:read",),
    "contract:sign": ("contract:read",),
    "contract:renew": ("contract:read",),
    "contract:archive": ("contract:read",),
    "contract:terminate": ("contract:read",),
    "contract:delete": ("contract:read",),
    "contract:grant": ("contract:read",),
    "contract:manage_all": ("contract:read",),
    "contract_file:manage": ("contract:read",),
    "approval:act": ("approval:read", "contract:read"),
    "payment:manage": ("contract:read",),
    "supplement:manage": ("contract:read",),
}
for _key in ALL_KEYS:
    if _key.endswith(":manage"):
        EXPLICIT_IMPLIES[_key] = tuple(EXPLICIT_IMPLIES.get(_key, ())) + (
            _key[:-len(":manage")] + ":read",
        )
IMPLIES = {
    key: tuple(dict.fromkeys(targets)) for key, targets in EXPLICIT_IMPLIES.items()
}

# Shared read-access key groups used by route decorators.
CONTRACT_READ_PERMS = (
    "contract:read", "dashboard:read", "group:read", "tag:read",
    "approval:read", "contract:create", "contract:update", "contract:external",
    "contract:signed_entry", "contract:import", "contract:export",
    "approval:act", "contract:submit", "contract:sign", "contract:archive",
    "contract:terminate", "contract:delete", "contract_file:manage",
    "contract:grant", "contract:renew", "contract:manage_all",
    "payment:manage", "supplement:manage",
)
COUNTERPARTY_READ_PERMS = (
    "counterparty:read", "counterparty:manage", "contract:create",
    "contract:update", "contract:external", "contract:signed_entry",
    "template:manage", "template:read", "contract:read",
)
GROUP_READ_PERMS = (
    "group:read", "group:manage", "tag:read", "tag:manage",
    "contract:read", "dashboard:read",
)
TAG_READ_PERMS = (
    "tag:read", "tag:manage", "contract:read", "dashboard:read",
    "group:read",
)
ORG_READ_PERMS = (
    "user:read", "user:manage", "department:read", "department:manage",
    "position:read", "position:manage", "flow:read", "flow:manage",
)


def expand_permission_keys(keys):
    """Apply catalog implication closure (write/manage implies read)."""
    result = set(keys or ())
    stack = list(result)
    while stack:
        key = stack.pop()
        for implied in IMPLIES.get(key, ()):
            if implied not in result:
                result.add(implied)
                stack.append(implied)
    return result


def is_known_key(key):
    return str(key or "").strip() in PERMISSIONS


# ---- rule normalisation (API input / stored role packs) --------------------
def _raw_rule_entries(raw):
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
    """Parse stored JSON / list rules into unique catalog permission keys.

    Only positive catalog keys are kept; deny entries and unknown/legacy keys
    are ignored on normalisation (validation rejects them explicitly).
    """
    rules = []
    for text in _raw_rule_entries(raw):
        if text.startswith("!"):
            continue
        expanded = expand_permission_keys([text])
        for key in sorted(expanded):
            if key in PERMISSIONS and key not in rules:
                rules.append(key)
    return rules


def rule_validation_errors(raw):
    """Human-readable errors for unknown, deny or misplaced permission keys."""
    errors = []
    for text in _raw_rule_entries(raw):
        denied = text.startswith("!")
        key = text[1:] if denied else text
        if denied:
            errors.append("权限规则仅支持正向授权，不支持禁止项。")
            continue
        if key in DATA_SCOPE_KEYS:
            errors.append("数据范围请通过数据范围策略配置，不再作为角色权限。")
            continue
        if key not in PERMISSIONS:
            errors.append(f"未知权限标识「{key}」。")
    return errors


def serialize_rules(raw):
    return json.dumps(normalize_rules(raw), ensure_ascii=False)



def forbidden_entries(caller_keys, entries):
    """Normalised rule entries that would grant keys outside ``caller_keys``."""
    return [
        entry for entry in entries
        if not str(entry).startswith("!") and entry not in caller_keys
    ]


def forbidden_rule_keys(db, caller, raw_rules):
    allowed = user_permission_keys(db, caller)
    return forbidden_entries(allowed, normalize_rules(raw_rules))


# ---- runtime resolution ----------------------------------------------------
def _department_path(db, department_id):
    if not department_id:
        return ()
    return tuple(row["name"] for row in department_chain_rows(db, department_id))


def _position_scope(db, position_id):
    if not position_id:
        return "shared"
    row = db.execute(
        "SELECT scope, department_id FROM position WHERE id = ?", (position_id,)
    ).fetchone()
    if row is None:
        return "shared"
    from .authz import normalize_position_scope
    return normalize_position_scope(row)


def _user_snapshot(db, user):
    from .authz import user_department_id, user_position_id
    from .data_scope import scope_for_user

    roles = tuple(roles_for_user(user))
    role_keys = tuple(sorted(roles_baseline_keys(db, roles)))
    scope, source = scope_for_user(db, user, roles=roles)
    return PermissionSnapshot(
        roles=roles,
        role_keys=role_keys,
        data_scope=scope,
        scope_source=source,
        department_path=_department_path(db, user_department_id(db, user)),
        position_scope=_position_scope(db, user_position_id(user)),
    )


def user_permission_context(db, user):
    """Resolved context (effective keys, scope, source trace) for one user."""
    if user is None:
        return resolve_permission_context(PermissionSnapshot(), ALL_KEYS)
    user_id = user["id"] if hasattr(user, "keys") and "id" in user.keys() else None
    cache_key = f"_perm_ctx_{user_id}" if user_id is not None else None
    if cache_key and has_app_context():
        cached = getattr(g, cache_key, None)
        if cached is not None:
            return cached
    context = resolve_permission_context(
        _user_snapshot(db, user), ALL_KEYS, expand=expand_permission_keys
    )
    if cache_key and has_app_context():
        setattr(g, cache_key, context)
    return context


def user_permission_keys(db, user):
    """Effective catalog keys for one user."""
    if user is None:
        return set()
    return set(user_permission_context(db, user).effective_keys)


def has_permission(db, user, key):
    if user is None:
        return False
    return key in user_permission_keys(db, user)


def invalidate_permission_cache(user_id=None):
    """Drop the request-scoped resolved-context cache after mutations."""
    if not has_app_context():
        return
    if user_id is None:
        for attr in list(vars(g)):
            if attr.startswith(("_perm_ctx_", "_perm_keys_", "_perm_role_")):
                delattr(g, attr)
        return
    for prefix in ("_perm_ctx_", "_perm_keys_"):
        attr = f"{prefix}{user_id}"
        if hasattr(g, attr):
            delattr(g, attr)



def permissions_payload(perm_keys, user):
    """Build the ``permissions`` object for meta/bootstrap from one key set."""
    keys = set(perm_keys or ())
    context = None
    if user is not None:
        from .db import get_db

        context = user_permission_context(get_db(), user)
        keys.update(context.effective_keys)
        scope = context.data_scope
    else:
        scope = "self"
    return {
        "is_admin": is_admin(user),
        "is_privileged": "contract:manage_all" in keys,
        "roles": roles_for_user(user),
        "keys": sorted(keys),
        "data_scope": scope,
        "data_scope_label": DATA_SCOPE_LABELS.get(scope, scope),
        "data_scope_source": context.scope_source if context else "默认",
    }


def permission_explanation(
    db, role=None, department_id=None, position_id=None, department_name=None,
    roles=None, data_scope=None, user_id=None,
):
    """Explain how every permission resolves for the given inputs."""
    from .data_scope import preview_scope

    role_list = roles_for_user({"roles": roles, "role": role})
    if not department_id and department_name:
        department_id = department_id_by_name(db, department_name)
    role_keys = set(roles_baseline_keys(db, role_list))
    if data_scope is None:
        data_scope, scope_source = preview_scope(
            db, department_id=department_id, position_id=position_id,
            user_id=user_id, roles=role_list,
        )
    else:
        scope_source = "预览"

    snapshot = PermissionSnapshot(
        roles=tuple(role_list),
        role_keys=tuple(sorted(role_keys)),
        data_scope=data_scope,
        scope_source=scope_source,
        department_path=_department_path(db, department_id),
        position_scope=_position_scope(db, position_id),
    )
    context = resolve_permission_context(
        snapshot, ALL_KEYS, expand=expand_permission_keys
    )

    group_labels = {group["key"]: group["label"] for group in PERMISSION_GROUPS}
    items = []
    for key in ALL_KEYS:
        resolved = context.keys[key]
        meta = PERMISSIONS[key]
        items.append({
            "key": key,
            "label": meta["label"],
            "group": meta["group"],
            "group_label": group_labels.get(meta["group"], meta["group"]),
            "default": resolved.default,
            "department_rule": resolved.department_rule,
            "position_rule": resolved.position_rule,
            "position_restricted": resolved.position_restricted,
            "user_rule": resolved.user_rule,
            "effective": resolved.effective,
            "source": resolved.source,
        })
    effective_keys = sorted(context.effective_keys)
    return {
        "role": role_list[0] if role_list else "",
        "roles": list(role_list),
        "department_path": list(context.department_path),
        "position_scope": context.position_scope,
        "data_scope": context.data_scope,
        "data_scope_label": DATA_SCOPE_LABELS.get(context.data_scope, context.data_scope),
        "data_scope_source": context.scope_source,
        "effective_keys": effective_keys,
        "effective_count": len(effective_keys),
        "total": len(ALL_KEYS),
        "items": items,
    }


def explain_user_permissions(db, user):
    roles = roles_for_user(user)
    keys = user.keys() if hasattr(user, "keys") else ()
    department_id = user["department_id"] if "department_id" in keys else None
    department_name = user["department"] if "department" in keys else None
    position_id = user["position_id"] if "position_id" in keys else None
    return permission_explanation(
        db, roles=roles, department_id=department_id, position_id=position_id,
        department_name=department_name, user_id=user["id"],
    )
