"""Visual approval-flow configuration backed by the database.

Each flow is keyed by contract type. Nodes are stored in order and describe
HOW an approver is resolved (by role, or by a department manager), not a fixed
username — so adding users or changing a manager never requires editing a flow.
"""
import json

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from .db import get_db
from .dictionaries import dict_options
from .permissions import login_required, role_required
from .utils import log_action, now_str

flows_bp = Blueprint("flows", __name__)

ROLES = ("admin", "legal", "business", "approver", "viewer")
ROLE_LABELS = {
    "admin": "管理员", "legal": "法务", "business": "业务发起人",
    "approver": "审批人", "viewer": "只读",
}
APPROVER_TYPES = ("role", "department_manager")


def _editor_context(db, flow=None, nodes=None):
    # sqlite3.Row has no .get(); templates use dict-style access with defaults.
    if flow is not None and not isinstance(flow, dict):
        flow = dict(flow)
    return {
        "departments": db.execute(
            "SELECT id, name FROM department WHERE is_active = 1 "
            "ORDER BY sort_order, name"
        ).fetchall(),
        "roles": ROLES,
        "role_labels": ROLE_LABELS,
        "type_options": dict_options(db, "contract_type"),
        "flow": flow,
        "nodes": nodes or [],
    }


@flows_bp.route("/admin/flows")
@role_required("admin")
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
    return render_template("flows/list.html", flows=rows)


@flows_bp.route("/admin/flows/new", methods=["GET", "POST"])
@role_required("admin")
def new_flow():
    db = get_db()
    if request.method == "POST":
        form = request.form
        name = form.get("name", "").strip()
        contract_type = form.get("contract_type", "").strip()
        errors = []
        if not name or not contract_type:
            errors.append("流程名称与适用合同类型必填。")
        elif contract_type != "default" and contract_type not in {
            row["value"] for row in dict_options(db, "contract_type")
        }:
            errors.append("适用合同类型不在启用字典中，请从下拉框选择。")
        elif db.execute(
            "SELECT 1 FROM approval_flow WHERE contract_type = ?",
            (contract_type,),
        ).fetchone():
            errors.append("该合同类型已有流程，请直接编辑。")
        if errors:
            for error in errors:
                flash(error, "danger")
            return render_template("flows/form.html", **_editor_context(db, flow=form))

        now = now_str()
        cursor = db.execute(
            """INSERT INTO approval_flow
                 (name, contract_type, description, is_active, created_at, updated_at)
               VALUES (?, ?, ?, 1, ?, ?)""",
            (name, contract_type, form.get("description", "").strip() or None,
             now, now),
        )
        db.commit()
        log_action("approval_flow", "create", object_id=cursor.lastrowid,
                   detail=f"新建审批流程 {name}（{contract_type}）")
        flash(f"流程「{name}」已创建，接下来添加审批节点。", "success")
        return redirect(url_for("flows.edit_flow", flow_id=cursor.lastrowid))

    return render_template("flows/form.html", **_editor_context(db))


def _parse_nodes(db, raw):
    """Validate the submitted node configuration, returning (nodes, errors)."""
    try:
        payload = json.loads(raw or "[]")
    except (ValueError, TypeError):
        return None, ["节点配置格式不正确。"]
    if not isinstance(payload, list) or not payload:
        return None, ["请至少添加一个审批节点。"]

    nodes = []
    errors = []
    for index, item in enumerate(payload, start=1):
        if not isinstance(item, dict):
            errors.append(f"第 {index} 个节点格式不正确。")
            continue
        node_name = (item.get("node_name") or "").strip()
        approver_type = (item.get("approver_type") or "").strip()
        role = (item.get("approver_role") or "").strip() or None
        department_id = item.get("department_id")
        try:
            department_id = int(department_id) if department_id else None
        except (ValueError, TypeError):
            department_id = None
        if not node_name:
            errors.append(f"第 {index} 个节点缺少名称。")
        if approver_type not in APPROVER_TYPES:
            errors.append(f"第 {index} 个节点的审批人来源无效，应为按角色或按部门负责人。")
            continue
        elif approver_type == "role":
            if role not in ROLES:
                errors.append(f"第 {index} 个节点请选择有效的角色。")
        elif approver_type == "department_manager":
            if department_id and not db.execute(
                "SELECT 1 FROM department WHERE id = ?", (department_id,)
            ).fetchone():
                errors.append(f"第 {index} 个节点选择的部门不存在。")
                department_id = None
        from .flow_rules import VALID_MODES, VALID_OPS

        sign_mode = (item.get("sign_mode") or "single").strip()
        if sign_mode not in VALID_MODES:
            errors.append(f"第 {index} 个节点的签署方式无效。")
            sign_mode = "single"
        condition_field = (item.get("condition_field") or "").strip() or None
        condition_op = (item.get("condition_op") or "eq").strip() or "eq"
        condition_value = item.get("condition_value")
        condition_value = "" if condition_value is None else str(condition_value).strip()
        if condition_field and condition_op not in VALID_OPS:
            errors.append(f"第 {index} 个节点的判断条件运算符无效。")
            condition_op = "eq"
        nodes.append({
            "node_name": node_name,
            "approver_type": approver_type,
            "approver_role": role if approver_type == "role" else None,
            "department_id": department_id if approver_type == "department_manager" else None,
            "sign_mode": sign_mode,
            "condition_field": condition_field,
            "condition_op": condition_op if condition_field else None,
            "condition_value": condition_value if condition_field else None,
        })
    return nodes, errors


@flows_bp.route("/admin/flows/<int:flow_id>/edit", methods=["GET", "POST"])
@role_required("admin")
def edit_flow(flow_id):
    db = get_db()
    flow = db.execute(
        "SELECT * FROM approval_flow WHERE id = ?", (flow_id,)
    ).fetchone()
    if flow is None:
        abort(404)

    if request.method == "POST":
        form = request.form
        name = form.get("name", "").strip()
        contract_type = form.get("contract_type", "").strip()
        errors = []
        valid_types = {row["value"] for row in dict_options(db, "contract_type")}
        valid_types.add("default")
        valid_types.add(flow["contract_type"])  # keep historical flows editable
        if not name or not contract_type:
            errors.append("流程名称与适用合同类型必填。")
        elif contract_type not in valid_types:
            errors.append("适用合同类型不在启用字典中，请从下拉框选择。")
        elif db.execute(
            "SELECT 1 FROM approval_flow WHERE contract_type = ? AND id != ?",
            (contract_type, flow_id),
        ).fetchone():
            errors.append("该合同类型已有其他流程。")
        nodes, node_errors = _parse_nodes(db, form.get("nodes_json"))
        errors.extend(node_errors)
        if errors:
            for error in errors:
                flash(error, "danger")
            context = _editor_context(db, flow=form)
            try:
                context["nodes"] = json.loads(form.get("nodes_json") or "[]")
            except (ValueError, TypeError):
                context["nodes"] = []
            return render_template("flows/form.html", **context)

        now = now_str()
        db.execute(
            """UPDATE approval_flow SET name = ?, contract_type = ?, description = ?,
                    is_active = ?, updated_at = ? WHERE id = ?""",
            (name, contract_type, form.get("description", "").strip() or None,
             1 if form.get("is_active") else 0, now, flow_id),
        )
        # Nodes are replaced as a set: the visual editor submits the full order.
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
        flash(f"流程「{name}」已保存（{len(nodes)} 个节点）。", "success")
        return redirect(url_for("flows.list_flows"))

    nodes = [dict(row) for row in db.execute(
        "SELECT * FROM approval_flow_node WHERE flow_id = ? ORDER BY node_order, id",
        (flow_id,),
    ).fetchall()]
    return render_template("flows/form.html", **_editor_context(db, flow=flow, nodes=nodes))


@flows_bp.route("/admin/flows/<int:flow_id>/toggle", methods=["POST"])
@role_required("admin")
def toggle_flow(flow_id):
    db = get_db()
    flow = db.execute(
        "SELECT id, name, is_active FROM approval_flow WHERE id = ?", (flow_id,)
    ).fetchone()
    if flow is None:
        abort(404)
    new_value = 0 if flow["is_active"] else 1
    db.execute(
        "UPDATE approval_flow SET is_active = ?, updated_at = ? WHERE id = ?",
        (new_value, now_str(), flow_id),
    )
    db.commit()
    log_action("approval_flow", "toggle", object_id=flow_id,
               detail=f"流程 {flow['name']} 设为{'启用' if new_value else '停用'}")
    flash(f"流程「{flow['name']}」已{'启用' if new_value else '停用'}。", "success")
    return redirect(url_for("flows.list_flows"))


@flows_bp.route("/admin/flows/<int:flow_id>/delete", methods=["POST"])
@role_required("admin")
def delete_flow(flow_id):
    db = get_db()
    flow = db.execute(
        "SELECT id, name FROM approval_flow WHERE id = ?", (flow_id,)
    ).fetchone()
    if flow is None:
        abort(404)
    db.execute("DELETE FROM approval_flow_node WHERE flow_id = ?", (flow_id,))
    db.execute("DELETE FROM approval_flow WHERE id = ?", (flow_id,))
    db.commit()
    log_action("approval_flow", "delete", object_id=flow_id,
               detail=f"删除审批流程 {flow['name']}")
    flash(f"流程「{flow['name']}」已删除。", "success")
    return redirect(url_for("flows.list_flows"))
