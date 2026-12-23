"""Bootstrap payload: enumerations and lookups shared by every screen."""
from ..company import company_has_seal, read_company
from ..contracts import SORT_LABELS, STATUS_LABELS, unified_archive_location
from ..counterparties import counterparty_choices
from ..db import get_db
from ..departments import department_choices
from ..dictionaries import dict_options
from ..files import attachment_limits, sealed_scan_limits
from ..groups import group_choices
from ..master_links import tag_map
from ..tags import tag_options
from ..version import APP_VERSION
from ..notifications import notify_count, todo_unread_count
from ..permission_catalog import PERMISSION_GROUPS, user_permission_keys
from ..system_config import table_page_size_config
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


@api_bp.get("/meta/version")
def app_version():
    """Public version probe (used by the login page and health checks)."""
    return ok({"name": "contract-manager", "version": APP_VERSION})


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

    position_id = user["position_id"] if "position_id" in user.keys() else None
    position_name = None
    if position_id:
        row = db.execute(
            "SELECT name FROM position WHERE id = ?", (position_id,)
        ).fetchone()
        position_name = row["name"] if row else None

    perm_keys = user_permission_keys(db, user)

    def can(key):
        return key in perm_keys

    # Least-privilege bootstrap: viewers/approvers get selection labels only,
    # not counterparty bank/tax contacts, full user directory or company bank
    # details. Contract authors keep the fields needed by the live auto-fill
    # panel in the editor.
    authoring = bool(perm_keys & {
        "contract_create", "contract_edit", "contract_external",
        "contract_signed_entry", "template_manage", "menu_templates",
    })
    sensitive_counterparty = authoring or bool(perm_keys & {
        "counterparty_manage", "menu_counterparties",
    })
    cp_rows = counterparty_choices(db, include_inactive=False)
    cp_tags = tag_map(db, "counterparty", [row["id"] for row in cp_rows])
    counterparty_rows = []
    for row in cp_rows:
        base = {
            "id": row["id"],
            "name": row["name"],
            "category": row["category"],
            "group_name": row.get("group_name"),
            "tags": cp_tags.get(row["id"], []),
        }
        if sensitive_counterparty:
            base.update({
                "contact_person": row.get("contact_person"),
                "contact_phone": row.get("contact_phone"),
                "email": row.get("email"),
                "address": row.get("address"),
                "tax_no": row.get("tax_no"),
                "bank_name": row.get("bank_name"),
                "bank_account": row.get("bank_account"),
            })
        counterparty_rows.append(base)

    company_profile = read_company(db)
    if not (authoring or perm_keys & {"company_manage", "menu_company"}):
        company_profile = {"company_name": company_profile.get("company_name", "")}
    company_payload = {**company_profile, "has_seal": company_has_seal(db)}

    # The full directory is only returned to roles that manage people /
    # organisation data; business users don't need it (managers are picked in
    # the contract detail screen which has its own endpoint).
    directory_ok = bool(perm_keys & {
        "user_manage", "menu_users", "department_manage", "menu_departments",
        "position_manage", "menu_positions", "flow_manage", "menu_flows",
    })
    user_rows = []
    if directory_ok:
        user_rows = [
            {
                "id": row["id"],
                "username": row["username"],
                "display_name": row["display_name"],
                "department": row["department"],
            }
            for row in db.execute(
                "SELECT id, username, display_name, department FROM user "
                "WHERE is_active = 1 ORDER BY display_name"
            ).fetchall()
        ]

    template_rows = db.execute(
        "SELECT id, name, contract_type, group_name FROM contract_template "
        "WHERE is_active = 1 ORDER BY id DESC"
    ).fetchall()
    tpl_tags = tag_map(db, "template", [row["id"] for row in template_rows])

    return ok({
        "version": APP_VERSION,
        "user": {
            "id": user["id"],
            "username": user["username"],
            "display_name": user["display_name"],
            "role": user["role"],
            "role_label": ROLE_LABELS.get(user["role"], user["role"]),
            "department": user["department"],
            "department_id": user["department_id"],
            "position_id": user["position_id"] if "position_id" in user.keys() else None,
            "position_name": position_name,
            "original_location": user["original_location"],
        },
        "archive_location": unified_archive_location(),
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
            "pricing_type": dict_options(db, "pricing_type", include_inactive=True),
            "fee_pricing_basis": dict_options(
                db, "fee_pricing_basis", include_inactive=True
            ),
            "gender": dict_options(db, "gender"),
            "counterparty_category": dict_options(
                db, "counterparty_category", include_inactive=True
            ),
            "sealed_scan_ext": dict_options(
                db, "sealed_scan_ext", include_inactive=True
            ),
        },
        "tags": tag_options(db, include_inactive=True),
        "attachment_rules": attachment_limits(db),
        "sealed_scan_rules": sealed_scan_limits(db),
        "table_paging": table_page_size_config(db),
        "groups": [
            {
                "id": row["id"],
                "name": row["name"],
                "is_active": bool(row["is_active"]),
            }
            for row in group_choices(db, include_inactive=True)
        ],
        # Least-privilege choice list; sensitive fields are gated above.
        "counterparties": counterparty_rows,
        # Our own company profile powers the fixed template variables.
        "company": company_payload,
        "departments": departments,
        "users": user_rows,
        "templates": [
            {
                "id": row["id"],
                "name": row["name"],
                "contract_type": row["contract_type"],
                "group_name": row["group_name"],
                "tags": tpl_tags.get(row["id"], []),
            }
            for row in template_rows
        ],
        "unread_notifications": notify_count(db, user["id"]),
        "unread_todos": todo_unread_count(db, user["id"]),
        "positions": [
            {
                "id": row["id"], "name": row["name"], "code": row["code"],
                "department_id": row["department_id"],
                "scope": row["scope"] or (
                    "department" if row["department_id"] else "shared"
                ),
                "department_name": row["department_name"],
            }
            for row in db.execute(
                "SELECT p.id, p.name, p.code, p.department_id, p.scope, "
                "d.name AS department_name "
                "FROM position p LEFT JOIN department d ON d.id = p.department_id "
                "WHERE p.is_active = 1 ORDER BY p.sort_order, p.name"
            ).fetchall()
        ],
        "permission_catalog": PERMISSION_GROUPS,
        "permissions": {
            "is_admin": user["role"] == "admin",
            "is_privileged": user["role"] in ("admin", "legal"),
            "keys": sorted(perm_keys),
            "menus": {
                "dashboard": can("menu_dashboard"),
                "contracts": can("menu_contracts"),
                "signed_contracts": can("menu_signed_contracts"),
                "approvals": can("menu_approvals"),
                "notifications": can("menu_notifications"),
                "groups": can("menu_groups"),
                "group_summary": can("menu_group_summary"),
                "counterparties": can("menu_counterparties"),
                "templates": can("menu_templates"),
                "template_guide": can("menu_template_guide"),
                "users": can("menu_users"),
                "departments": can("menu_departments"),
                "positions": can("menu_positions"),
                "flows": can("menu_flows"),
                "dictionaries": can("menu_dictionaries"),
                "company": can("menu_company"),
                "email": can("menu_email"),
                "logs": can("menu_logs"),
                "contract_tags": can("menu_contract_tags"),
                "system_upgrade": can("menu_system_upgrade"),
            },
            "can_manage_groups": can("group_manage"),
            "can_manage_tags": can("tag_manage"),
            "can_manage_counterparties": can("counterparty_manage"),
            "can_manage_templates": can("template_manage"),
            "can_create_contract": can("contract_create"),
            "can_external_contract": can("contract_external"),
            "can_signed_entry": can("contract_signed_entry"),
            "can_import_contracts": can("contract_import"),
            "can_export_contracts": can("contract_export"),
            "can_edit_contract": can("contract_edit"),
            "can_submit_contract": can("contract_submit"),
            "can_sign_contract": can("contract_sign"),
            "can_renew_contract": can("contract_renew"),
            "can_archive_contract": can("contract_archive"),
            "can_terminate_contract": can("contract_terminate"),
            "can_delete_contract": can("contract_delete"),
            "can_manage_files": can("contract_manage_files"),
            "can_grant_manager": can("contract_grant"),
            "can_approve": can("contract_approve"),
            "can_manage_payments": can("payment_manage"),
            "can_manage_supplements": can("supplement_manage"),
            "can_manage_dicts": can("dict_manage"),
            "can_manage_flows": can("flow_manage"),
            "can_manage_company": can("company_manage"),
            "can_manage_users": can("user_manage"),
            "can_manage_departments": can("department_manage"),
            "can_manage_positions": can("position_manage"),
            "can_manage_email": can("email_manage"),
            "can_view_logs": can("logs_view"),
            "can_manage_upgrade": can("system_upgrade"),
        },
    })
