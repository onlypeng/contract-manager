"""Approval flow configuration (nodes resolved by role or department manager)."""
from ..db import get_db
from ..dictionaries import dict_options
from ..flows import APPROVER_TYPES, ROLE_LABELS, ROLES, _parse_nodes
from ..utils import log_action, now_str
from ._helpers import (
    api_bp, api_role_required, as_list, body, fail, ok,
)


@api_bp.get("/flows")
@api_role_required("admin")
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
            "departments": as_list(db.execute(
                "SELECT id, name FROM department WHERE is_active = 1 "
                "ORDER BY sort_order, name"
            ).fetchall()),
        },
    })


@api_bp.get("/flows/<int:flow_id>")
@api_role_required("admin")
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


@api_bp.post("/flows")
@api_role_required("admin")
def create_flow():
    db = get_db()
    payload = body()
    name = (payload.get("name") or "").strip()
    contract_type = (payload.get("contract_type") or "").strip()
    errors = []
    if not name or not contract_type:
        errors.append("流程名称与适用合同类型必填。")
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

    now = now_str()
    cursor = db.execute(
        """INSERT INTO approval_flow
             (name, contract_type, description, is_active, created_at, updated_at)
           VALUES (?, ?, ?, 1, ?, ?)""",
        (name, contract_type, (payload.get("description") or "").strip() or None, now, now),
    )
    db.commit()
    log_action("approval_flow", "create", object_id=cursor.lastrowid,
               detail=f"新建审批流程 {name}（{contract_type}）")
    return ok({"id": cursor.lastrowid}, message=f"流程「{name}」已创建，接下来添加审批节点。")


@api_bp.put("/flows/<int:flow_id>")
@api_role_required("admin")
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
    errors = []
    valid_types = {row["value"] for row in dict_options(db, "contract_type")}
    valid_types.update({"default", flow["contract_type"]})
    if not name or not contract_type:
        errors.append("流程名称与适用合同类型必填。")
    elif contract_type not in valid_types:
        errors.append("适用合同类型不在启用字典中，请从下拉框选择。")
    elif db.execute(
        "SELECT 1 FROM approval_flow WHERE contract_type = ? AND id != ?",
        (contract_type, flow_id),
    ).fetchone():
        errors.append("该合同类型已有其他流程。")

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
                  approver_role, department_id, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (flow_id, order, node["node_name"], node["approver_type"],
             node["approver_role"], node["department_id"], now),
        )
    db.commit()
    log_action("approval_flow", "update", object_id=flow_id,
               detail=f"编辑审批流程 {name}，共 {len(nodes)} 个节点")
    return ok({"id": flow_id, "node_count": len(nodes)},
              message=f"流程「{name}」已保存（{len(nodes)} 个节点）。")


@api_bp.post("/flows/<int:flow_id>/toggle")
@api_role_required("admin")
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
@api_role_required("admin")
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
