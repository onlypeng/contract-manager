"""E2E v2: permission architecture invariants."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _v2_common import Suite, start  # noqa: E402

app, client = start("cm-e2e-perm-arch-")
S = Suite("PERMISSION ARCHITECTURE V2 E2E TEST")
H = S.login(client, "admin", "Admin@123")
S.check("admin login", H is not None)

print("\n[A] Route decorators use known catalog keys")
from app import create_app  # noqa: E402,F401
from app.permission_catalog import (  # noqa: E402
    ALL_KEYS, PERMISSIONS, expand_permission_keys, forbidden_entries,
    is_known_key, resolve_permission_context, PermissionSnapshot,
)

bad = []
missing_guard = []
public_views = set()
for rule in app.url_map.iter_rules():
    if not rule.rule.startswith("/api/"):
        continue
    view = app.view_functions.get(rule.endpoint)
    if view is None:
        continue
    access = getattr(view, "_api_access", None)
    if access is None and getattr(view, "__name__", "") not in public_views:
        # Helpers that delegate to another guarded view or HEAD/OPTIONS.
        if rule.methods and rule.methods <= {"HEAD", "OPTIONS"}:
            continue
        missing_guard.append((rule.rule, getattr(view, "__name__", "")))
    for key in getattr(view, "_api_permission_keys", ()) or ():
        if not is_known_key(key):
            bad.append((rule.rule, key))
S.check("all api routes have an explicit access guard", not missing_guard, str(missing_guard[:5]))
S.check("all route permission keys exist in catalog", not bad, str(bad[:5]))

print("\n[B] Catalog and bootstrap")
boot = S.data(client.get("/api/meta/bootstrap", headers=H))
catalog_keys = [item["key"] for g in boot["permission_catalog"] for item in g["items"]]
S.check("catalog keys match PERMISSIONS one-to-one",
        set(catalog_keys) == set(PERMISSIONS) and len(catalog_keys) == len(PERMISSIONS))
S.check("all keys are resource:action", all(":" in k for k in ALL_KEYS))
admin_perms = boot["permissions"]
S.check("admin keys equal catalog plus implicit closure",
        set(ALL_KEYS) <= set(admin_perms["keys"]), str(len(admin_perms["keys"])))
S.check("bootstrap payload carries data scope metadata",
        admin_perms.get("data_scope") == "all"
        and admin_perms.get("data_scope_source") == "管理员"
        and "data_scope_label" in admin_perms,
        str({k: admin_perms.get(k) for k in ("data_scope", "data_scope_source")}))
S.check("bootstrap no longer ships legacy menus/can_* aliases",
        "menus" not in admin_perms
        and not any(k.startswith("can_") for k in admin_perms),
        str([k for k in admin_perms if k.startswith("can_")]))
S.check("bootstrap exposes data scope options",
        {o["value"] for o in boot.get("data_scope_options", [])}
        == {"self", "department", "department_tree", "all"})

print("\n[C] Kernel purity and escalation helper")
ctx = resolve_permission_context(
    PermissionSnapshot(roles=("r",), role_keys=("contract:create",), data_scope="department"),
    ALL_KEYS, expand=expand_permission_keys,
)
S.check("kernel expands implication closure (create implies read)",
        {"contract:create", "contract:read"} <= ctx.effective_keys,
        str(sorted(ctx.effective_keys)))
ctx_admin = resolve_permission_context(
    PermissionSnapshot(roles=("admin",), role_keys=(), data_scope="self"), ALL_KEYS,
)
S.check("kernel admin role is wildcard and forces all data scope",
        set(ctx_admin.effective_keys) == set(ALL_KEYS) and ctx_admin.data_scope == "all")
S.check("forbidden_entries detects keys beyond caller",
        forbidden_entries({"contract:read"}, ["contract:read", "contract:delete", "!contract:delete"])
        == ["contract:delete"])

print("\n[D] Old rule layers rejected on write endpoints")
r = client.post("/api/admin/roles", headers=H, json={
    "role": "legacy", "name": "旧", "permissions": ["menu_contracts"],
})
S.check("unknown old permission keys rejected 422", r.status_code == 422, str(S.jr(r))[:200])
r = client.post("/api/positions", headers=H, json={
    "name": "旧职位", "code": "LEGACY_P", "scope": "shared",
    "permissions": ["contract_edit"],
})
S.check("position functional rules rejected 422", r.status_code == 422, str(S.jr(r))[:200])
r = client.post("/api/departments", headers=H, json={
    "name": "旧部门", "code": "LEGACY_D", "permissions": ["group_manage"],
})
S.check("department functional rules rejected 422", r.status_code == 422, str(S.jr(r))[:200])
r = client.post("/api/admin/permissions/preview", headers=H, json={
    "roles": ["viewer"], "department_permissions": ["contract:read"],
})
S.check("preview legacy rule fields rejected 422", r.status_code == 422, str(S.jr(r))[:200])
r = client.post("/api/admin/users", headers=H, json={
    "username": "arch_user", "display_name": "架构用户", "password": "Pass@123",
    "roles": ["viewer"], "permissions": ["contract:create"],
})
S.check("personal rule input rejected 422", r.status_code == 422, str(S.jr(r))[:200])

S.finish()
