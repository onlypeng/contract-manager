"""Static checks for the frontend permission-key migration (stage 3).

Ensures:
- every permission key referenced via usePermissions().can(...) / canAny(...)
  / canAll(...) exists in the backend catalog (button key = backend key);
- no page reads the legacy meta.permissions.can_* / menus aliases anymore;
- the shared permissions module and v-perm directive are wired in.

Run:  python tests/e2e/test_frontend_permissions.py
"""
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)

from app.permission_catalog import PERMISSIONS  # noqa: E402

WEB_SRC = os.path.join(ROOT, "web", "src")
passed, failed = 0, []


def check(name, cond, detail=""):
    global passed
    if cond:
        passed += 1
        print(f"  [PASS] {name}")
    else:
        failed.append((name, detail))
        print(f"  [FAIL] {name} :: {detail}")


source_files = []
for dirpath, _dirnames, filenames in os.walk(WEB_SRC):
    for filename in filenames:
        if filename.endswith((".vue", ".js")):
            source_files.append(os.path.normpath(os.path.join(dirpath, filename)))

contents = {path: open(path, encoding="utf-8").read() for path in source_files}
joined = "\n".join(contents.values())

# 1. Permission module / directive wiring
perm_module = os.path.join(WEB_SRC, "permissions.js")
check("permissions.js exists", os.path.isfile(perm_module))
perm_source = contents.get(perm_module, "")
for symbol in ("export function usePermissions", "export function hasPermission",
               "export const permDirective", "export function currentPermissionKeys"):
    check(f"permissions.js exports {symbol}", symbol in perm_source)
main_source = contents.get(os.path.join(WEB_SRC, "main.js"), "")
check("v-perm directive registered in main.js",
      'app.directive("perm", permDirective)' in main_source)

# 2. Legacy meta alias access is gone from pages
legacy_patterns = [
    (r"session\.meta\?\.permissions\?\.(?:can_[a-z_]+|menus)", "session.meta can_*/menus alias"),
    (r"meta\.value\.permissions\?\.(?:can_[a-z_]+|menus)", "meta.value can_*/menus alias"),
    (r"\bperms\.value?\.(?:can_[a-z_]+|menus)\b", "perms can_*/menus alias"),
    (r"\.permissions\?\.menus\b", "optional-chained menus alias"),
    (r">\s*perms\.", "template perms alias"),
    (r"const perms\s*=\s*computed", "local perms computed alias"),
]
for pattern, label in legacy_patterns:
    hits = []
    for path, text in contents.items():
        if path.endswith("permissions.js"):
            continue
        for match in re.finditer(pattern, text):
            line = text[:match.start()].count("\n") + 1
            hits.append(f"{os.path.relpath(path, ROOT)}:{line}")
    check(f"no legacy frontend alias ({label})", not hits, ", ".join(hits[:5]))

# 3. Every key passed to can()/canAny()/canAll() must exist in the catalog
literal_keys = set()
dynamic_calls = []
call_re = re.compile(r"\bcan(?:Any|All)?\(\s*([^)]*)\)")
for path, text in contents.items():
    if path.endswith("permissions.js"):
        continue
    for match in call_re.finditer(text):
        args_text = match.group(1)
        literals = re.findall(r"[\"']([A-Za-z0-9_:]+)[\"']", args_text)
        if not literals:
            dynamic_calls.append(os.path.relpath(path, ROOT))
        literal_keys.update(literals)

# AppLayout uses can(key) inside a loop over literal arrays; those literals are
# picked up by the same regex, so only genuinely dynamic calls are flagged.
check("frontend can() calls use literal catalog keys",
      not dynamic_calls, ", ".join(sorted(set(dynamic_calls))[:5]))
unknown = sorted(k for k in literal_keys if k not in PERMISSIONS)
check("all frontend permission keys exist in backend catalog", not unknown, str(unknown))
check("frontend references a meaningful set of keys", len(literal_keys) >= 25,
      str(len(literal_keys)))
print(f"  referenced keys: {len(literal_keys)}")

# 4. Pages that still need global permissions import usePermissions
for rel in (
    "views/Contracts.vue", "views/Dashboard.vue", "views/Approvals.vue",
    "views/Templates.vue", "views/Users.vue", "layout/AppLayout.vue",
    "views/ContractEditor.vue", "views/ContractRenew.vue",
    "views/GroupSummary.vue", "views/TagSummary.vue",
):
    source = contents.get(os.path.normpath(os.path.join(WEB_SRC, rel)), "")
    check(f"{rel} consumes usePermissions",
          "usePermissions" in source and re.search(r"\bcan\(", source) is not None)
# 5. Contract-level capability flags (detail.permissions.can_edit etc.) are
#    intentionally still present: they describe permissions on one contract,
#    not global aliases.
detail_source = contents.get(
    os.path.normpath(os.path.join(WEB_SRC, "views/ContractDetail.vue")), ""
)
check("contract detail capability flags retained",
      "permissions.can_submit" in detail_source and "permissions.can_write_files" in detail_source)

print("\n" + "=" * 72)
print(f"RESULT: {passed} passed, {len(failed)} failed")
if failed:
    for name, detail in failed:
        print(f"  FAILED: {name} :: {detail}")
    sys.exit(1)
