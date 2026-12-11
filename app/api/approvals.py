"""Approval inbox and node actions."""
from flask import current_app

from ..approvals import advance_instance
from ..db import get_db
from ..notifications import (
    notify_approval_completed, prepare_recipients, read_recipient_selection,
    save_recipient_selection,
)
from ..utils import log_action, now_str
from ._helpers import (
    api_bp, api_login_required, as_list, body, fail, ok, resolve_user,
)


def _load_node(node_id):
    db = get_db()
    node = db.execute(
        "SELECT * FROM approval_node WHERE id = ?", (node_id,)
    ).fetchone()
    if node is None:
        return None, None, None
    instance = db.execute(
        "SELECT * FROM approval_instance WHERE id = ?", (node["instance_id"],)
    ).fetchone()
    contract = db.execute(
        "SELECT * FROM contract WHERE id = ?", (instance["contract_id"],)
    ).fetchone() if instance else None
    return node, instance, contract


def _actionable(node, instance, contract):
    """Return an error message when the node cannot be acted on."""
    user = resolve_user()
    if node["approver_id"] != user["id"] and user["role"] != "admin":
        return "你不是该节点的审批人。", 403
    if contract["status"] != "approving" or instance["status"] != "pending":
        return "该审批流程已结束，不能重复操作。", 409
    if node["result"] != "pending" or node["node_order"] != instance["current_node_order"]:
        return "该审批节点当前不可操作。", 409
    return None, None


@api_bp.get("/approvals")
@api_login_required
def list_approvals():
    db = get_db()
    user = resolve_user()

    todos = db.execute(
        """SELECT n.id, n.node_order, n.node_name, n.created_at,
                  c.id AS contract_id, c.title, c.contract_no,
                  c.status AS contract_status, c.counterparty, c.owner_id,
                  i.created_at AS instance_created,
                  i.notify_user_ids, i.notify_emails, i.notify_message
             FROM approval_node n
             JOIN approval_instance i ON n.instance_id = i.id
             JOIN contract c ON i.contract_id = c.id
            WHERE n.approver_id = ?
              AND n.result = 'pending'
              AND i.status = 'pending'
              AND n.node_order = i.current_node_order
            ORDER BY n.created_at, n.id""",
        (user["id"],),
    ).fetchall()

    # Prefill the recipient picker with the selection saved by an earlier
    # approver (or the contract owner as a sensible default).
    todo_rows = []
    for row in todos:
        item = dict(row)
        saved_ids, saved_emails, saved_message = read_recipient_selection(row)
        item["notify_user_ids"] = saved_ids
        item["notify_emails"] = saved_emails
        item["notify_message"] = saved_message
        if not item["notify_user_ids"]:
            item["notify_user_ids"] = [row["owner_id"]]
        todo_rows.append(item)

    done = db.execute(
        """SELECT n.id, n.node_order, n.node_name, n.result, n.comment,
                  n.acted_at, c.title, c.contract_no, c.counterparty
             FROM approval_node n
             JOIN approval_instance i ON n.instance_id = i.id
             JOIN contract c ON i.contract_id = c.id
            WHERE n.approver_id = ? AND n.result != 'pending'
            ORDER BY n.acted_at DESC, n.id DESC LIMIT 100""",
        (user["id"],),
    ).fetchall()

    return ok({
        "todos": todo_rows,
        "done": as_list(done),
        "users": as_list(db.execute(
            "SELECT id, username, display_name, department, email FROM user "
            "WHERE is_active = 1 ORDER BY display_name"
        ).fetchall()),
    })


@api_bp.post("/approvals/<int:node_id>/approve")
@api_login_required
def approve(node_id):
    node, instance, contract = _load_node(node_id)
    if node is None:
        return fail("审批节点不存在。", 404)
    message, status = _actionable(node, instance, contract)
    if message:
        return fail(message, status)

    db = get_db()
    payload = body()
    comment = (payload.get("comment") or "").strip()

    # Recipients may be selected at any node; the last saved selection is the
    # one used when the flow completes. Omitting the keys keeps the previous
    # selection, while an explicit empty list clears it.
    raw_ids = None
    raw_emails = None
    if "notify_user_ids" in payload:
        value = payload.get("notify_user_ids")
        raw_ids = value if isinstance(value, list) else []
    if "notify_emails" in payload:
        value = payload.get("notify_emails")
        raw_emails = value if isinstance(value, list) else []
    notify_message = (payload.get("notify_message") or "").strip()

    if raw_ids is not None or raw_emails is not None or notify_message:
        previous_ids, previous_emails, previous_message = read_recipient_selection(instance)
        save_recipient_selection(
            db, instance["id"],
            raw_ids if raw_ids is not None else previous_ids,
            raw_emails if raw_emails is not None else previous_emails,
            notify_message or previous_message,
        )

    db.execute(
        "UPDATE approval_node SET result = 'approved', comment = ?, acted_at = ? "
        "WHERE id = ?",
        (comment, now_str(), node_id),
    )
    db.commit()
    log_action("contract", "approve", object_id=node_id,
               contract_id=contract["id"],
               detail=f"{node['node_name']} 通过，意见：{comment or '无'}")

    if advance_instance(instance["id"]):
        db.execute(
            "UPDATE contract SET status = 'approved', updated_at = ? WHERE id = ?",
            (now_str(), contract["id"]),
        )
        db.commit()
        log_action("contract", "approve", object_id=contract["id"],
                   contract_id=contract["id"],
                   detail="审批全部通过，合同状态更新为已通过")

        # Deliver the completion notice to the selected recipients.
        fresh_instance = db.execute(
            "SELECT * FROM approval_instance WHERE id = ?", (instance["id"],)
        ).fetchone()
        saved_ids, saved_emails, saved_message = read_recipient_selection(fresh_instance)
        recipients = prepare_recipients(db, saved_ids, saved_emails)
        delivery = None
        if recipients["user_ids"] or recipients["emails_all"]:
            delivery = notify_approval_completed(
                current_app._get_current_object(),
                contract, instance["id"], recipients, saved_message,
            )

        message = "审批全部通过，合同已进入「已通过」状态。"
        if delivery:
            bits = []
            if delivery["in_app_count"]:
                bits.append(f"站内通知 {delivery['in_app_count']} 人")
            if delivery["email_count"]:
                bits.append(f"邮件 {delivery['email_count']} 封")
            if bits:
                message += "；已发送" + "、".join(bits)
        return ok(
            {"instance": "approved", "notification": delivery},
            message=message,
        )
    return ok({"instance": "pending"}, message="已通过，流程已转到下一节点。")


@api_bp.post("/approvals/<int:node_id>/reject")
@api_login_required
def reject(node_id):
    node, instance, contract = _load_node(node_id)
    if node is None:
        return fail("审批节点不存在。", 404)
    message, status = _actionable(node, instance, contract)
    if message:
        return fail(message, status)

    db = get_db()
    comment = (body().get("comment") or "").strip()
    if not comment:
        return fail("退回时必须填写原因。", 422)
    now = now_str()
    db.execute(
        "UPDATE approval_node SET result = 'rejected', comment = ?, acted_at = ? "
        "WHERE id = ?",
        (comment, now, node_id),
    )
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
    # Clear any outstanding todo reminder since the flow has ended.
    from ..notifications import sync_todo_notifications
    sync_todo_notifications(db, instance["id"])
    log_action("contract", "reject", object_id=node_id,
               contract_id=contract["id"],
               detail=f"{node['node_name']} 退回，意见：{comment}")
    return ok({"instance": "rejected"}, message="已退回，合同回到草稿状态。")


@api_bp.post("/approvals/<int:node_id>/transfer")
@api_login_required
def transfer(node_id):
    node, instance, contract = _load_node(node_id)
    if node is None:
        return fail("审批节点不存在。", 404)
    message, status = _actionable(node, instance, contract)
    if message:
        return fail(message, status)

    db = get_db()
    payload = body()
    username = (payload.get("to_username") or "").strip()
    if not username:
        return fail("请选择转交接收人。", 422)
    target = db.execute(
        "SELECT id, display_name FROM user WHERE username = ? AND is_active = 1",
        (username,),
    ).fetchone()
    if target is None:
        return fail("未找到该用户，请检查用户名。", 404)
    if target["id"] == node["approver_id"]:
        return fail("不能转交给当前审批人。", 409)

    now = now_str()
    reason = (payload.get("comment") or "").strip()
    db.execute(
        "UPDATE approval_node SET result = 'transferred', comment = ?, acted_at = ? "
        "WHERE id = ?",
        (reason, now, node_id),
    )
    db.execute(
        """INSERT INTO approval_node
             (instance_id, node_order, node_name, approver_id, result, comment, created_at)
           VALUES (?, ?, ?, ?, 'pending', ?, ?)""",
        (instance["id"], node["node_order"], node["node_name"], target["id"],
         f"由 {resolve_user()['display_name']} 转交", now),
    )
    db.commit()
    advance_instance(instance["id"])
    log_action("contract", "transfer", object_id=node_id,
               contract_id=contract["id"],
               detail=f"{node['node_name']} 转交给 {target['display_name']}")
    return ok({"message": f"已转交给 {target['display_name']}。"})
