"""Test fixture: default functional role baselines used by legacy action tests.

Production built-in roles already carry these keys; the helper lets action
flow tests seed a deterministic baseline in a fresh database.
"""
LEGACY_ROLE_KEYS = {
    "legal": [
        "approval:act", "contract:archive", "contract:create", "contract:update",
        "contract:export", "contract:external", "contract:grant", "contract:import",
        "contract:manage_all", "contract_file:manage", "contract:renew",
        "contract:sign", "contract:signed_entry", "contract:submit",
        "contract:terminate", "counterparty:manage",
        "group:manage", "approval:read", "tag:read", "contract:read",
        "counterparty:read", "dashboard:read", "group:read",
        "group:read", "notification:read", "contract:read",
        "system:upgrade", "template:read", "template:read",
        "payment:manage", "supplement:manage", "tag:manage", "template:manage",
    ],
    "business": [
        "approval:act", "contract:create", "contract:update", "contract:export",
        "contract:external", "contract:grant", "contract:import",
        "contract_file:manage", "contract:renew", "contract:sign",
        "contract:signed_entry", "contract:submit",
        "approval:read", "contract:read", "dashboard:read",
        "notification:read", "contract:read", "payment:manage",
        "supplement:manage",
    ],
    "approver": [
        "approval:act", "contract:export", "approval:read", "contract:read",
        "dashboard:read", "notification:read", "contract:read",
    ],
    "viewer": [
        "contract:export", "approval:read",
        "contract:read", "dashboard:read", "notification:read",
    ],
}


def with_legacy_role(role, rules=None):
    if role == "admin":
        return list(rules or [])
    return list(LEGACY_ROLE_KEYS.get(role or "", [])) + list(rules or [])


def legacy_role_keys(role):
    return set(LEGACY_ROLE_KEYS.get(role or "", []))


def seed_legacy_roles(app):
    """Seed role_permission rows for tests that exercise former role flows."""
    import json

    from app.db import get_db

    with app.app_context():
        db = get_db()
        for role, keys in LEGACY_ROLE_KEYS.items():
            db.execute(
                "INSERT INTO role_permission(role, permissions, updated_at) "
                "VALUES (?, ?, datetime('now')) "
                "ON CONFLICT(role) DO UPDATE SET permissions = excluded.permissions",
                (role, json.dumps(keys)),
            )
        db.commit()
