"""Fixed approval chain: instance/node creation, todo list and actions."""
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from .contract_body import freeze_contract_body
from .db import get_db
from .flow_rules import condition_matches, normalize_mode, resolve_approvers
from .notifications import sync_todo_notifications
from .permissions import current_user, login_required
from .utils import load_approval_chains, log_action, now_str, resolve_approver

approvals_bp = Blueprint("approvals", __name__)


def create_approval_instance(contract_id):
    """Expand the configured chain into concrete approval nodes.

    Returns the new instance id, or ``None`` when no valid approver exists.
    """
    db = get_db()
    contract = db.execute(
        "SELECT * FROM contract WHERE id = ?", (contract_id,)
    ).fetchone()
    if contract is None:
        return None

    # Database-backed flows first; the legacy JSON file is a fallback for
    # databases that somehow have no flow rows at all.
    flow = None
    if contract["source"] == "external":
        # Counterparty-stamped external contracts use the dedicated external
        # flow regardless of contract type; if it is disabled/missing we fall
        # back to the type / default flows below.
        flow = db.execute(
            "SELECT id FROM approval_flow WHERE source = 'external' AND is_active = 1 "
            "ORDER BY id LIMIT 1"
        ).fetchone()
    if flow is None:
        flow = db.execute(
            "SELECT id FROM approval_flow WHERE contract_type = ? AND is_active = 1 "
            "AND source = 'internal'",
            (contract["contract_type"],),
        ).fetchone()
    if flow is None:
        flow = db.execute(
            "SELECT id FROM approval_flow WHERE contract_type = 'default' AND is_active = 1 "
            "AND source = 'internal'"
        ).fetchone()

    # Each entry: (name, mode, [approver_id, ...]). Nodes whose condition does
    # not match this contract are skipped entirely and the remaining nodes are
    # renumbered, so skipped gates never block the flow.
    valid_nodes = []
    if flow is not None:
        for node in db.execute(
            "SELECT * FROM approval_flow_node WHERE flow_id = ? ORDER BY node_order, id",
            (flow["id"],),
        ).fetchall():
            if not condition_matches(node, contract):
                continue
            mode = normalize_mode(
                node["sign_mode"] if "sign_mode" in node.keys() else "single"
            )
            approver_ids = resolve_approvers(
                {
                    "approver_type": node["approver_type"],
                    "approver_role": node["approver_role"],
                    "department_id": node["department_id"],
                },
                db,
                contract,
            )
            if not approver_ids:
                continue
            if mode == "single":
                approver_ids = approver_ids[:1]
            valid_nodes.append((node["node_name"], mode, approver_ids))
    else:
        chains = load_approval_chains()
        configured = chains.get(contract["contract_type"]) or chains.get("default", [])
        for node_config in configured:
            approver_ids = resolve_approvers(node_config, db, contract)
            if not approver_ids:
                continue
            valid_nodes.append((node_config.get("name", "审批节点"), "single", approver_ids[:1]))
    if not valid_nodes:
        return None

    now = now_str()
    cursor = db.execute(
        """INSERT INTO approval_instance
             (contract_id, status, current_node_order, created_at)
           VALUES (?, 'pending', 1, ?)""",
        (contract_id, now),
    )
    instance_id = cursor.lastrowid
    for order, (name, mode, approver_ids) in enumerate(valid_nodes, start=1):
        # Peers in one logical node share a group_id so the engine can treat
        # or-sign / and-sign groups as a single step.
        group_id = None
        if mode in ("or", "and") and len(approver_ids) > 1:
            group_id = db.execute(
                "INSERT INTO approval_node_sign_group(instance_id, node_order, mode, created_at) "
                "VALUES(?, ?, ?, ?)",
                (instance_id, order, mode, now),
            ).lastrowid
        for approver_id in approver_ids:
            db.execute(
                """INSERT INTO approval_node
                     (instance_id, node_order, node_name, approver_id, result,
                      sign_mode, group_id, created_at)
                   VALUES (?, ?, ?, ?, 'pending', ?, ?, ?)""",
                (instance_id, order, name, approver_id, mode, group_id, now),
            )
    db.commit()

    # Immediately remind the first approver that a contract awaits them.
    sync_todo_notifications(db, instance_id)
    return instance_id


def _settle_group(db, instance_id, nodes):
    """Resolve a just-approved or/and group; mark peers skipped when or-sign.

    Called after a node is approved. Returns True when the group is now fully
    resolved (so the caller may advance), False when peers are still pending.
    """
    approved = [n for n in nodes if n["result"] == "approved"]
    if not approved:
        return False
    focus = approved[-1]
    group_id = focus["group_id"] if "group_id" in focus.keys() else None
    if not group_id:
        return True  # plain single-approver node
    peers = [n for n in nodes
             if ("group_id" in n.keys() and n["group_id"] == group_id)]
    mode = focus["sign_mode"] if "sign_mode" in focus.keys() else "single"
    if mode == "and":
        return all(n["result"] == "approved" for n in peers)
    if mode == "or":
        now = now_str()
        for peer in peers:
            if peer["result"] == "pending":
                db.execute(
                    """UPDATE approval_node
                          SET result = 'skipped',
                              comment = CASE WHEN comment IS NULL OR comment = ''
                                             THEN '或签节点，已由其他审批人通过'
                                             ELSE comment END,
                              acted_at = ?
                        WHERE id = ? AND result = 'pending'""",
                    (now, peer["id"]),
                )
        db.commit()
        return True
    return all(n["result"] == "approved" for n in peers)


def advance_instance(instance_id):
    """Move to the next pending node, or complete the instance.

    Returns ``True`` when every node has been approved. A rejection is handled
    by ``reject`` directly and never reaches this function. For or/and groups
    ``_settle_group`` has already marked skipped peers before this runs.
    """
    db = get_db()
    nodes = db.execute(
        "SELECT * FROM approval_node WHERE instance_id = ? ORDER BY node_order, id",
        (instance_id,),
    ).fetchall()
    pending = [node for node in nodes if node["result"] == "pending"]
    if not pending:
        # Transferred nodes were superseded by the new pending node inserted
        # for the target approver, so they must not block completion.
        effective = [
            n for n in nodes if n["result"] not in ("skipped", "transferred")
        ]
        all_approved = bool(effective) and all(
            node["result"] == "approved" for node in effective
        )
        if all_approved:
            db.execute(
                """UPDATE approval_instance
                      SET status = 'approved', finished_at = ?, current_node_order = NULL
                    WHERE id = ?""",
                (now_str(), instance_id),
            )
            db.commit()
            # No active node remains: clear any outstanding todo reminders.
            sync_todo_notifications(db, instance_id)
        return all_approved

    db.execute(
        "UPDATE approval_instance SET current_node_order = ? WHERE id = ?",
        (pending[0]["node_order"], instance_id),
    )
    db.commit()
    # Remind the approver(s) of the newly-active node.
    sync_todo_notifications(db, instance_id)
    return False


def _load_action_context(node_id):
    db = get_db()
    node = db.execute(
        "SELECT * FROM approval_node WHERE id = ?", (node_id,)
    ).fetchone()
    if node is None:
        abort(404)
    instance = db.execute(
        "SELECT * FROM approval_instance WHERE id = ?", (node["instance_id"],)
    ).fetchone()
    if instance is None:
        abort(404)
    contract = db.execute(
        "SELECT * FROM contract WHERE id = ?", (instance["contract_id"],)
    ).fetchone()
    if contract is None:
        abort(404)
    return node, instance, contract


def _check_actionable(node, instance, contract):
    """Abort unless the current user owns the active node."""
    user = current_user()
    if node["approver_id"] != user["id"] and user["role"] != "admin":
        abort(403)
    if contract["status"] != "approving" or instance["status"] != "pending":
        flash("该审批流程已结束，不能重复操作。", "warning")
        return False
    if node["result"] != "pending" or node["node_order"] != instance["current_node_order"]:
        flash("该审批节点当前不可操作。", "warning")
        return False
    return True


@approvals_bp.route("/approvals")
@login_required
def list_approvals():
    db = get_db()
    user_id = current_user()["id"]

    todos = db.execute(
        """SELECT n.*, c.id AS contract_id, c.title, c.contract_no,
                  c.status AS contract_status, c.counterparty,
                  i.created_at AS instance_created
             FROM approval_node n
             JOIN approval_instance i ON n.instance_id = i.id
             JOIN contract c ON i.contract_id = c.id
            WHERE n.approver_id = ?
              AND n.result = 'pending'
              AND i.status = 'pending'
              AND n.node_order = i.current_node_order
            ORDER BY n.created_at, n.id""",
        (user_id,),
    ).fetchall()

    done = db.execute(
        """SELECT n.*, c.title, c.contract_no, c.status AS contract_status,
                  c.counterparty, u.display_name AS approver_name
             FROM approval_node n
             JOIN approval_instance i ON n.instance_id = i.id
             JOIN contract c ON i.contract_id = c.id
             LEFT JOIN user u ON u.id = n.approver_id
            WHERE n.approver_id = ? AND n.result != 'pending'
            ORDER BY n.acted_at DESC, n.id DESC LIMIT 100""",
        (user_id,),
    ).fetchall()

    users = db.execute(
        "SELECT id, username, display_name FROM user WHERE is_active = 1 "
        "ORDER BY display_name"
    ).fetchall()
    return render_template(
        "approvals/list.html", todos=todos, done=done, users=users
    )


@approvals_bp.route("/approvals/<int:node_id>/approve", methods=["POST"])
@login_required
def approve(node_id):
    node, instance, contract = _load_action_context(node_id)
    if not _check_actionable(node, instance, contract):
        return redirect(url_for("approvals.list_approvals"))

    db = get_db()
    comment = request.form.get("comment", "").strip()
    cursor = db.execute(
        "UPDATE approval_node SET result = 'approved', comment = ?, acted_at = ? "
        "WHERE id = ? AND result = 'pending' AND node_order = ?",
        (comment, now_str(), node_id, node["node_order"]),
    )
    if cursor.rowcount == 0:
        flash("该审批已被处理，请刷新后重试。", "warning")
        return redirect(url_for("approvals.list_approvals"))
    db.commit()
    log_action("contract", "approve", object_id=node_id,
               contract_id=contract["id"],
               detail=f"{node['node_name']} 通过，意见：{comment or '无'}")

    fresh_nodes = db.execute(
        "SELECT * FROM approval_node WHERE instance_id = ?", (instance["id"],)
    ).fetchall()
    _settle_group(db, instance["id"], fresh_nodes)

    if advance_instance(instance["id"]):
        db.execute(
            "UPDATE contract SET status = 'approved', updated_at = ? WHERE id = ?",
            (now_str(), contract["id"]),
        )
        db.commit()
        log_action("contract", "approve", object_id=contract["id"],
                   contract_id=contract["id"], detail="审批全部通过，合同状态更新为已通过")
        # Freeze the body as the approved version (best-effort).
        freeze_contract_body(contract["id"], current_user()["id"])
        flash("审批全部通过，合同已进入“已通过”状态。", "success")
    else:
        flash("已通过，流程已转到下一节点。", "success")
    return redirect(url_for("approvals.list_approvals"))


@approvals_bp.route("/approvals/<int:node_id>/reject", methods=["POST"])
@login_required
def reject(node_id):
    node, instance, contract = _load_action_context(node_id)
    if not _check_actionable(node, instance, contract):
        return redirect(url_for("approvals.list_approvals"))

    db = get_db()
    comment = request.form.get("comment", "").strip() or "未说明"
    now = now_str()
    cursor = db.execute(
        "UPDATE approval_node SET result = 'rejected', comment = ?, acted_at = ? "
        "WHERE id = ? AND result = 'pending' AND node_order = ?",
        (comment, now, node_id, node["node_order"]),
    )
    if cursor.rowcount == 0:
        flash("该审批已被处理，请刷新后重试。", "warning")
        return redirect(url_for("approvals.list_approvals"))
    db.execute(
        """UPDATE approval_instance
              SET status = 'rejected', finished_at = ?, current_node_order = NULL
            WHERE id = ?""",
        (now, instance["id"]),
    )
    db.execute(
        "UPDATE contract SET status = 'draft', updated_at = ? WHERE id = ?",
        (now, contract["id"]),
    )
    db.commit()
    # Flow ended with a rejection: clear the outstanding todo reminder.
    sync_todo_notifications(db, instance["id"])
    log_action("contract", "reject", object_id=node_id,
               contract_id=contract["id"],
               detail=f"{node['node_name']} 退回，意见：{comment}")
    flash("已退回，合同回到草稿状态。", "success")
    return redirect(url_for("approvals.list_approvals"))


@approvals_bp.route("/approvals/<int:node_id>/transfer", methods=["POST"])
@login_required
def transfer(node_id):
    node, instance, contract = _load_action_context(node_id)
    if not _check_actionable(node, instance, contract):
        return redirect(url_for("approvals.list_approvals"))

    db = get_db()
    target_username = request.form.get("to_username", "").strip()
    target = db.execute(
        "SELECT id, display_name FROM user WHERE username = ? AND is_active = 1",
        (target_username,),
    ).fetchone()
    if target is None:
        flash("未找到该用户，请检查用户名。", "danger")
        return redirect(url_for("approvals.list_approvals"))
    if target["id"] == node["approver_id"]:
        flash("不能转交给当前审批人。", "warning")
        return redirect(url_for("approvals.list_approvals"))

    now = now_str()
    reason = request.form.get("comment", "").strip()
    cursor = db.execute(
        "UPDATE approval_node SET result = 'transferred', comment = ?, acted_at = ? "
        "WHERE id = ? AND result = 'pending' AND node_order = ?",
        (reason, now, node_id, node["node_order"]),
    )
    if cursor.rowcount == 0:
        flash("该审批已被处理，请刷新后重试。", "warning")
        return redirect(url_for("approvals.list_approvals"))
    # Inherit sign_mode / group_id so an or/and group node stays part of its
    # group after transfer; otherwise _settle_group misreads it as a single
    # signer and an or-sign group can never complete.
    db.execute(
        """INSERT INTO approval_node
             (instance_id, node_order, node_name, approver_id, result, comment,
              sign_mode, group_id, created_at)
           VALUES (?, ?, ?, ?, 'pending', ?, ?, ?, ?)""",
        (instance["id"], node["node_order"], node["node_name"],
         target["id"], f"由 {current_user()['display_name']} 转交",
         node["sign_mode"] if "sign_mode" in node.keys() else "single",
         node["group_id"] if "group_id" in node.keys() else None,
         now),
    )
    db.commit()
    advance_instance(instance["id"])
    log_action("contract", "transfer", object_id=node_id,
               contract_id=contract["id"],
               detail=f"{node['node_name']} 转交给 {target['display_name']}")
    flash(f"已转交给 {target['display_name']}。", "success")
    return redirect(url_for("approvals.list_approvals"))
