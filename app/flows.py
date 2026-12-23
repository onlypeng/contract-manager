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


