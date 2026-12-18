"""Approval flow configuration (nodes resolved by role or department manager)."""
from ..db import get_db
from ..dictionaries import dict_options
from ..flows import APPROVER_TYPES, ROLE_LABELS, ROLES, _parse_nodes
from ..utils import log_action, now_str, resolve_approver
from ._helpers import (
    api_bp, api_permission_required, as_list, body, fail, ok,
)


@api_bp.get("/flows")
@api_permission_required("menu_flows", "flow_manage")
def list_flows():
    db = get_db()
    rows = db.execute(
        """SELECT f.*, COUNT(n.id) AS node_count,
                  SUM(CASE WHEN n.approver_type = 'department_manager'
                           THEN 1 ELSE 0 END) AS dept_node_count
             FROM approval_flow f
             LEFT JOIN approval_flow_node n ON n.flow_id = f.id
            GROUP BY f.id
            ORDER BY f.is_active DESC, f.contract_type"""
    ).fetchall()
    return ok({
        "items": as_list(rows),
        "options": {
            "contract_types": dict_options(db, "contract_type"),
            "roles": [{"value": key, "label": ROLE_LABELS[key]} for key in ROLES],
            "approver_types": [
                {"value": "role", "label": "按角色"},
                {"value": "department_manager", "label": "按部门负责人"},
            ],
            "sign_modes": [
                {"value": "single", "label": "单人审批"},
                {"value": "or", "label": "或签（任一人通过）"},
                {"value": "and", "label": "会签（全部通过）"},
            ],
            "condition_fields": [
                {"value": "amount", "label": "合同金额"},
                {"value": "contract_type", "label": "合同类型"},
                {"value": "counterparty", "label": "相对方"},
                {"value": "source", "label": "合同来源"},
            ],
            "condition_ops": [
                {"value": "eq", "label": "等于"},
                {"value": "ne", "label": "不等于"},
                {"value": "gt", "label": "大于"},
                {"value": "gte", "label": "大于等于"},
                {"value": "lt", "label": "小于"},
                {"value": "lte", "label": "小于等于"},
                {"value": "contains", "label": "包含"},
            ],
            "departments": as_list(db.execute(
                "SELECT id, name FROM department WHERE is_active = 1 "
                "ORDER BY sort_order, name"
            ).fetchall()),
        },
    })


@api_bp.get("/flows/<int:flow_id>")
@api_permission_required("menu_flows", "flow_manage")
def flow_detail(flow_id):
    db = get_db()
    flow = db.execute(
        "SELECT * FROM approval_flow WHERE id = ?", (flow_id,)
    ).fetchone()
    if flow is None:
        return fail("流程不存在。", 404)
    return ok({
        "flow": dict(flow),
        "nodes": as_list(db.execute(
            "SELECT * FROM approval_flow_node WHERE flow_id = ? ORDER BY node_order, id",
            (flow_id,),
        ).fetchall()),
    })


@api_bp.post("/flows/<int:flow_id>/preview")
@api_permission_required("menu_flows", "flow_manage")
def preview_flow(flow_id):
    """Dry-run each node against current users/departments.

    Accepts the same node list as ``update_flow`` so unsaved editor changes can
    be previewed; falls back to the stored nodes when none is supplied.
    """
    db = get_db()
    flow = db.execute(
        "SELECT * FROM approval_flow WHERE id = ?", (flow_id,)
    ).fetchone()
    if flow is None:
        return fail("流程不存在。", 404)

    payload = body()
    raw_nodes = payload.get("nodes")
    if raw_nodes is not None:
        nodes, errors = _parse_nodes(db, _dumps(raw_nodes))
        if errors:
            return fail("节点配置有误。", 422, errors)
    else:
        nodes = as_list(db.execute(
            "SELECT * FROM approval_flow_node WHERE flow_id = ? ORDER BY node_order, id",
            (flow_id,),
        ).fetchall())

    # Optional department to simulate the contract's own department.
    department_id = payload.get("department_id")
    try:
        department_id = int(department_id) if department_id else None
    except (TypeError, ValueError):
        department_id = None
    contract = {"department_id": department_id}

    items = []
    warnings = []
    for order, node in enumerate(nodes, start=1):
        approver_id = resolve_approver(node, db, contract)
        user = None
        if approver_id:
            row = db.execute(
                """SELECT u.id, u.display_name, u.username, u.role, d.name AS department
                     FROM user u LEFT JOIN department d ON d.id = u.department_id
                    WHERE u.id = ?""",
                (approver_id,),
            ).fetchone()
            user = dict(row) if row else None

        fallback = False
        if user:
            if node.get("approver_type") == "role":
                fallback = node.get("approver_role") != "admin" and user["role"] == "admin"
            elif node.get("approver_type") == "department_manager":
                target = node.get("department_id") or department_id
                if target:
                    manager = db.execute(
                        "SELECT manager_id FROM department WHERE id = ?", (target,)
                    ).fetchone()
                    fallback = not manager or manager["manager_id"] != user["id"]

        if node.get("approver_type") == "role":
            source = f"角色 · {ROLE_LABELS.get(node.get('approver_role'), node.get('approver_role'))}"
        else:
            dep = db.execute(
                "SELECT name FROM department WHERE id = ?",
                (node.get("department_id") or department_id or -1,),
            ).fetchone()
            source = f"部门负责人 · {dep['name'] if dep else '合同所属部门'}"

        items.append({
            "order": order,
            "node_name": node.get("node_name"),
            "source": source,
            "user": user,
            "fallback": fallback,
        })
        if not user:
            warnings.append(f"第 {order} 级「{node.get('node_name')}」无可用审批人，提交审批会被跳过。")
        elif fallback:
            warnings.append(
                f"第 {order} 级「{node.get('node_name')}」未匹配到目标审批人，"
                f"将临时回退到 {user['display_name']}。"
            )

    return ok({"items": items, "warnings": warnings})


@api_bp.post("/flows")
@api_permission_required("flow_manage")
def create_flow():
    db = get_db()
    payload = body()
    name = (payload.get("name") or "").strip()
    contract_type = (payload.get("contract_type") or "").strip()
    # External contracts share one flow matched by source, not by contract type.
    is_external = payload.get("source") == "external" or contract_type == "__external__"
    errors = []
    from ..validators import validate_fields
    validate_fields(payload, errors=errors, labels={
        "name": "流程名称", "description": "流程说明",
    })
    if not name or not contract_type:
        errors.append("流程名称与适用合同类型必填。")
    elif is_external:
        if db.execute(
            "SELECT 1 FROM approval_flow WHERE source = 'external'"
        ).fetchone():
            errors.append("已存在外部合同审批流程，请直接编辑。")
    elif contract_type != "default" and contract_type not in {
        row["value"] for row in dict_options(db, "contract_type")
    }:
        errors.append("适用合同类型不在启用字典中，请从下拉框选择。")
    elif db.execute(
        "SELECT 1 FROM approval_flow WHERE contract_type = ?", (contract_type,)
    ).fetchone():
        errors.append("该合同类型已有流程，请直接编辑。")
    if errors:
        return fail("提交的信息有误。", 422, errors)

    if is_external:
        contract_type = "__external__"
    source = "external" if is_external else "internal"
    now = now_str()
    cursor = db.execute(
        """INSERT INTO approval_flow
             (name, contract_type, source, description, is_active, created_at, updated_at)
           VALUES (?, ?, ?, ?, 1, ?, ?)""",
        (name, contract_type, source,
         (payload.get("description") or "").strip() or None, now, now),
    )
    db.commit()
    log_action("approval_flow", "create", object_id=cursor.lastrowid,
               detail=f"新建审批流程 {name}（{contract_type}）")
    return ok({"id": cursor.lastrowid}, message=f"流程「{name}」已创建，接下来添加审批节点。")


@api_bp.put("/flows/<int:flow_id>")
@api_permission_required("flow_manage")
def update_flow(flow_id):
    db = get_db()
    flow = db.execute(
        "SELECT * FROM approval_flow WHERE id = ?", (flow_id,)
    ).fetchone()
    if flow is None:
        return fail("流程不存在。", 404)

    payload = body()
    name = (payload.get("name") or "").strip()
    contract_type = (payload.get("contract_type") or "").strip()
    flow_source = flow["source"] if "source" in flow.keys() else "internal"
    errors = []
    from ..validators import validate_fields
    validate_fields(payload, errors=errors, labels={
        "name": "流程名称", "description": "流程说明",
    })
    for node in as_list(payload.get("nodes")):
        validate_fields(node, errors=errors, labels={"node_name": "节点名称"},
                        limits={"node_name": 100})
    if flow_source == "external":
        # The external flow is always keyed by the reserved source marker.
        contract_type = "__external__"
    else:
        valid_types = {row["value"] for row in dict_options(db, "contract_type")}
        valid_types.update({"default", flow["contract_type"]})
        valid_types.discard("__external__")
        if not name or not contract_type:
            errors.append("流程名称与适用合同类型必填。")
        elif contract_type not in valid_types:
            errors.append("适用合同类型不在启用字典中，请从下拉框选择。")
        elif db.execute(
            "SELECT 1 FROM approval_flow WHERE contract_type = ? AND id != ?",
            (contract_type, flow_id),
        ).fetchone():
            errors.append("该合同类型已有其他流程。")
    if flow_source == "external" and not name:
        errors.append("流程名称必填。")

    raw_nodes = payload.get("nodes") or []
    nodes, node_errors = _parse_nodes(db, _dumps(raw_nodes))
    errors.extend(node_errors or [])
    if errors:
        return fail("提交的信息有误。", 422, errors)

    now = now_str()
    db.execute(
        """UPDATE approval_flow SET name = ?, contract_type = ?, description = ?,
                is_active = ?, updated_at = ? WHERE id = ?""",
        (name, contract_type, (payload.get("description") or "").strip() or None,
         1 if payload.get("is_active", True) else 0, now, flow_id),
    )
    db.execute("DELETE FROM approval_flow_node WHERE flow_id = ?", (flow_id,))
    for order, node in enumerate(nodes, start=1):
        db.execute(
            """INSERT INTO approval_flow_node
                 (flow_id, node_order, node_name, approver_type,
                  approver_role, department_id, sign_mode,
                  condition_field, condition_op, condition_value, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (flow_id, order, node["node_name"], node["approver_type"],
             node["approver_role"], node["department_id"], node["sign_mode"],
             node["condition_field"], node["condition_op"],
             node["condition_value"], now),
        )
    db.commit()
    log_action("approval_flow", "update", object_id=flow_id,
               detail=f"编辑审批流程 {name}，共 {len(nodes)} 个节点")
    return ok({"id": flow_id, "node_count": len(nodes)},
              message=f"流程「{name}」已保存（{len(nodes)} 个节点）。")


@api_bp.post("/flows/<int:flow_id>/toggle")
@api_permission_required("flow_manage")
def toggle_flow(flow_id):
    db = get_db()
    flow = db.execute(
        "SELECT id, name, is_active FROM approval_flow WHERE id = ?", (flow_id,)
    ).fetchone()
    if flow is None:
        return fail("流程不存在。", 404)
    new_value = 0 if flow["is_active"] else 1
    db.execute(
        "UPDATE approval_flow SET is_active = ?, updated_at = ? WHERE id = ?",
        (new_value, now_str(), flow_id),
    )
    db.commit()
    log_action("approval_flow", "toggle", object_id=flow_id,
               detail=f"流程 {flow['name']} 设为{'启用' if new_value else '停用'}")
    return ok({"is_active": bool(new_value)},
              message=f"流程「{flow['name']}」已{'启用' if new_value else '停用'}。")


@api_bp.delete("/flows/<int:flow_id>")
@api_permission_required("flow_manage")
def delete_flow(flow_id):
    db = get_db()
    flow = db.execute(
        "SELECT id, name FROM approval_flow WHERE id = ?", (flow_id,)
    ).fetchone()
    if flow is None:
        return fail("流程不存在。", 404)
    db.execute("DELETE FROM approval_flow_node WHERE flow_id = ?", (flow_id,))
    db.execute("DELETE FROM approval_flow WHERE id = ?", (flow_id,))
    db.commit()
    log_action("approval_flow", "delete", object_id=flow_id,
               detail=f"删除审批流程 {flow['name']}")
    return ok({"message": f"流程「{flow['name']}」已删除。"})


def _dumps(nodes):
    import json

    try:
        return json.dumps(nodes, ensure_ascii=False)
    except (TypeError, ValueError):
        return "[]"
