"""Bootstrap payload: enumerations and lookups shared by every screen."""
from ..contracts import SORT_LABELS, STATUS_LABELS
from ..db import get_db
from ..departments import department_choices
from ..dictionaries import dict_options
from ..groups import group_choices
from ..notifications import notify_count, todo_unread_count
from ._helpers import api_bp, api_login_required, ok, resolve_user

ROLE_LABELS = {
    "admin": "管理员",
    "legal": "法务",
    "business": "业务发起人",
    "approver": "审批人",
    "viewer": "只读",
}

APPROVER_TYPE_LABELS = {
    "role": "按角色",
    "department_manager": "按部门负责人",
}


@api_bp.get("/meta/bootstrap")
@api_login_required
def bootstrap():
    db = get_db()
    user = resolve_user()

    departments = [
        {
            "id": row["id"],
            "name": row["name"],
            "code": row["code"],
            "parent_id": row["parent_id"],
            "is_active": bool(row["is_active"]),
            "depth": depth,
            "label": ("　" * depth) + row["name"],
        }
        for row, depth in department_choices(db)
    ]

    return ok({
        "user": {
            "id": user["id"],
            "username": user["username"],
            "display_name": user["display_name"],
            "role": user["role"],
            "role_label": ROLE_LABELS.get(user["role"], user["role"]),
            "department": user["department"],
            "department_id": user["department_id"],
            "original_location": user["original_location"],
        },
        "statuses": [
            {"value": key, "label": label} for key, label in STATUS_LABELS.items()
        ],
        "sorts": [
            {"value": key, "label": label} for key, label in SORT_LABELS.items()
        ],
        "roles": [
            {"value": key, "label": label} for key, label in ROLE_LABELS.items()
        ],
        "approver_types": [
            {"value": key, "label": label}
            for key, label in APPROVER_TYPE_LABELS.items()
        ],
        "dicts": {
            "contract_type": dict_options(db, "contract_type", include_inactive=True),
            "currency": dict_options(db, "currency", include_inactive=True),
            "gender": dict_options(db, "gender"),
        },
        "groups": [
            {
                "id": row["id"],
                "name": row["name"],
                "is_active": bool(row["is_active"]),
            }
            for row in group_choices(db, include_inactive=True)
        ],
        "departments": departments,
        "users": [
            {
                "id": row["id"],
                "username": row["username"],
                "display_name": row["display_name"],
                "role": row["role"],
                "department": row["department"],
            }
            for row in db.execute(
                "SELECT id, username, display_name, role, department FROM user "
                "WHERE is_active = 1 ORDER BY display_name"
            ).fetchall()
        ],
        "templates": [
            {
                "id": row["id"],
                "name": row["name"],
                "contract_type": row["contract_type"],
            }
            for row in db.execute(
                "SELECT id, name, contract_type FROM contract_template "
                "WHERE is_active = 1 ORDER BY id DESC"
            ).fetchall()
        ],
        "unread_notifications": notify_count(db, user["id"]),
        "unread_todos": todo_unread_count(db, user["id"]),
        "permissions": {
            "is_admin": user["role"] == "admin",
            "is_privileged": user["role"] in ("admin", "legal"),
            "can_manage_groups": user["role"] in ("admin", "legal"),
            "can_manage_templates": user["role"] in ("admin", "legal"),
            "can_create_contract": user["role"] in ("admin", "legal", "business"),
            "can_manage_dicts": user["role"] == "admin",
            "can_manage_flows": user["role"] == "admin",
        },
    })
