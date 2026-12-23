"""Approval inbox and node actions."""
from flask import current_app

from ..approvals import _settle_group, advance_instance
from ..contract_body import freeze_contract_body
from ..db import get_db
from ..files import has_current_sealed_scan
from ..notifications import (
    notify_approval_completed, prepare_recipients, read_recipient_selection,
    save_recipient_selection, sync_todo_notifications,
)
from ..permission_catalog import has_permission, user_permission_keys
from ..utils import log_action, now_str
from ._helpers import (
    api_bp, api_permission_required, as_list, body, fail, ok, resolve_user,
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
    if not has_permission(get_db(), user, "contract_approve"):
        return "你没有审批权限。", 403
    if node["approver_id"] != user["id"] and user["role"] != "admin":
        return "你不是该节点的审批人。", 403
    if contract["status"] != "approving" or instance["status"] != "pending":
        return "该审批流程已结束，不能重复操作。", 409
    if node["result"] != "pending" or node["node_order"] != instance["current_node_order"]:
        return "该审批节点当前不可操作。", 409
    return None, None


@api_bp.get("/approvals")
@api_permission_required("menu_approvals", "contract_approve")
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

    # Only users who can actually act on an approval are offered as transfer
    # targets; the response carries identity fields only (no e-mails/roles).
    transfer_candidates = []
    for row in db.execute(
        "SELECT id, username, display_name, role, department FROM user "
        "WHERE is_active = 1 ORDER BY display_name"
    ).fetchall():
        if has_permission(db, row, "contract_approve"):
            transfer_candidates.append({
                "id": row["id"],
                "username": row["username"],
                "display_name": row["display_name"],
                "department": row["department"],
            })

    return ok({
        "todos": todo_rows,
        "done": as_list(done),
        "users": transfer_candidates,
    })


def _perform_approve(node, instance, contract, user, payload):
    """Approve one node.

    Returns ``(data, message, error_status)``: when ``error_status`` is set the
    request failed and ``message`` is the reason; otherwise ``data``/``message``
    form a successful response. Shared by the single and batch endpoints.
    """
    db = get_db()
    payload = payload or {}
    comment = (payload.get("comment") or "").strip()
    node_id = node["id"]

    # Separation of duties (F-04): the contract author must not approve their
    # own contract. Non-admins are blocked; an admin override is allowed but
    # recorded in the audit log. This applies to both single and batch paths.
    if node["approver_id"] == contract["owner_id"]:
        if user["role"] != "admin":
            return None, "不能审批本人发起的合同（职责分离）。", 403
        log_action("contract", "self_approve_override", object_id=node_id,
                   contract_id=contract["id"],
                   detail="管理员覆写职责分离：审批人即合同发起人")

    # Atomically claim the node: the conditional UPDATE is the concurrency
    # guard, so a double-click or two simultaneous requests can only advance
    # the flow once. A losing request sees rowcount == 0 and is rejected.
    cursor = db.execute(
        "UPDATE approval_node SET result = 'approved', comment = ?, acted_at = ? "
        "WHERE id = ? AND result = 'pending' AND node_order = ?",
        (comment, now_str(), node_id, node["node_order"]),
    )
    if cursor.rowcount == 0:
        return None, "该审批已被处理，请刷新后重试。", 409
    db.commit()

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

    log_action("contract", "approve", object_id=node_id,
               contract_id=contract["id"],
               detail=f"{node['node_name']} 通过，意见：{comment or '无'}")

    # For or-sign, clear peer todos; for and-sign, keep waiting for peers.
    fresh_nodes = db.execute(
        "SELECT * FROM approval_node WHERE instance_id = ?", (instance["id"],)
    ).fetchall()
    _settle_group(db, instance["id"], fresh_nodes)

    if advance_instance(instance["id"]):
        # Counterparty-stamped external contracts become signed directly once
        # internally approved (their stamped scan is already on file); ordinary
        # contracts stop at approved until a sealed scan is uploaded.
        external_signed = (
            contract["source"] == "external"
            and has_current_sealed_scan(contract["id"])
        )
        final_status = "signed" if external_signed else "approved"
        final_label = "已签署" if external_signed else "已通过"
        db.execute(
            "UPDATE contract SET status = ?, updated_at = ? WHERE id = ?",
            (final_status, now_str(), contract["id"]),
        )
        db.commit()
        log_action("contract", "approve", object_id=contract["id"],
                   contract_id=contract["id"],
                   detail=f"审批全部通过，合同状态更新为{final_label}")

        # The body present at approval time becomes the approved version.
        frozen = freeze_contract_body(contract["id"], user["id"])
        if frozen:
            log_action("contract", "body_version", object_id=frozen["file_id"],
                       contract_id=contract["id"],
                       detail=f"正文定版 v{frozen['version_no']}")

        # Deliver the completion notice to the selected recipients.
        fresh_instance = db.execute(
            "SELECT * FROM approval_instance WHERE id = ?", (instance["id"],)
        ).fetchone()
        saved_ids, saved_emails, saved_message = read_recipient_selection(fresh_instance)
        recipients = prepare_recipients(db, saved_ids, saved_emails)
        delivery = None
        if recipients["user_ids"] or recipients["emails_all"]:
            delivery = notify_approval_completed(
                current_app, contract, instance["id"], recipients, saved_message,
            )

        message = (
            "审批全部通过，外部合同已进入「已签署」状态。"
            if external_signed
            else "审批全部通过，合同已进入「已通过」状态。"
        )
        if delivery:
            bits = []
            if delivery["in_app_count"]:
                bits.append(f"站内通知 {delivery['in_app_count']} 人")
            if delivery["email_count"]:
                bits.append(f"邮件 {delivery['email_count']} 封")
            if bits:
                message += "；已发送" + "、".join(bits)
        return {"instance": "approved", "notification": delivery}, message, None
    return {"instance": "pending"}, "已通过，流程已转到下一节点。", None


@api_bp.post("/approvals/<int:node_id>/approve")
@api_permission_required("contract_approve")
def approve(node_id):
    node, instance, contract = _load_node(node_id)
    if node is None:
        return fail("审批节点不存在。", 404)
    message, status = _actionable(node, instance, contract)
    if message:
        return fail(message, status)

    from ..validators import validate_fields
    payload = body()
    errors = validate_fields(payload, labels={"comment": "审批意见"})
    if errors:
        return fail("提交的信息有误，请检查。", 422, errors)
    data, message, error_status = _perform_approve(
        node, instance, contract, resolve_user(), payload
    )
    if error_status:
        return fail(message, error_status)
    return ok(data, message=message)


@api_bp.post("/approvals/batch-approve")
@api_permission_required("contract_approve")
def batch_approve():
    """Approve several todo nodes at once with one shared comment."""
    payload = body() or {}
    from ..validators import validate_fields
    errors = validate_fields(payload, labels={"comment": "批量审批意见"})
    if errors:
        return fail("提交的信息有误，请检查。", 422, errors)
    raw_ids = payload.get("node_ids")
    if not isinstance(raw_ids, list) or not raw_ids:
        return fail("请选择要审批的待办。", 422)
    if len(raw_ids) > 100:
        return fail("单次最多批量通过 100 条。", 422)

    user = resolve_user()
    comment = (payload.get("comment") or "").strip()
    items = []
    approved = 0
    seen = set()
    for raw_id in raw_ids:
        try:
            node_id = int(raw_id)
        except (TypeError, ValueError):
            items.append({"node_id": raw_id, "ok": False, "message": "无效的待办编号。"})
            continue
        if node_id in seen:
            continue
        seen.add(node_id)

        node, instance, contract = _load_node(node_id)
        if node is None:
            items.append({"node_id": node_id, "ok": False, "message": "审批节点不存在。"})
            continue
        message, status = _actionable(node, instance, contract)
        if message:
            items.append({"node_id": node_id, "ok": False, "message": message})
            continue
        try:
            data, message, error_status = _perform_approve(
                node, instance, contract, user, {"comment": comment}
            )
        except Exception:
            get_db().rollback()
            data, message, error_status = None, "审批处理失败，请稍后重试。", 500
        if error_status:
            items.append({"node_id": node_id, "ok": False, "message": message})
        else:
            approved += 1
            items.append({
                "node_id": node_id, "ok": True, "message": message, "data": data,
            })

    failed = len(seen) - approved
    return ok(
        {"total": len(seen), "approved": approved, "failed": failed, "items": items},
        message=f"批量审批完成：成功 {approved} 条，失败 {failed} 条。",
    )


@api_bp.post("/approvals/<int:node_id>/reject")
@api_permission_required("contract_approve")
def reject(node_id):
    node, instance, contract = _load_node(node_id)
    if node is None:
        return fail("审批节点不存在。", 404)
    message, status = _actionable(node, instance, contract)
    if message:
        return fail(message, status)

    db = get_db()
    from ..validators import validate_fields
    payload = body()
    errors = validate_fields(payload, labels={"comment": "退回原因"})
    if errors:
        return fail("提交的信息有误，请检查。", 422, errors)
    comment = (payload.get("comment") or "").strip()
    if not comment:
        return fail("退回时必须填写原因。", 422)
    now = now_str()
    cursor = db.execute(
        "UPDATE approval_node SET result = 'rejected', comment = ?, acted_at = ? "
        "WHERE id = ? AND result = 'pending' AND node_order = ?",
        (comment, now, node_id, node["node_order"]),
    )
    if cursor.rowcount == 0:
        return fail("该审批已被处理，请刷新后重试。", 409)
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
    sync_todo_notifications(db, instance["id"])
    log_action("contract", "reject", object_id=node_id,
               contract_id=contract["id"],
               detail=f"{node['node_name']} 退回，意见：{comment}")
    return ok({"instance": "rejected"}, message="已退回，合同回到草稿状态。")


@api_bp.post("/approvals/<int:node_id>/transfer")
@api_permission_required("contract_approve")
def transfer(node_id):
    node, instance, contract = _load_node(node_id)
    if node is None:
        return fail("审批节点不存在。", 404)
    message, status = _actionable(node, instance, contract)
    if message:
        return fail(message, status)

    db = get_db()
    payload = body()
    from ..validators import validate_fields
    errors = validate_fields(payload, labels={"to_username": "转交用户名"})
    if errors:
        return fail("提交的信息有误，请检查。", 422, errors)
    username = (payload.get("to_username") or "").strip()
    if not username:
        return fail("请选择转交接收人。", 422)
    target = db.execute(
        "SELECT id, username, display_name, role, department, is_active "
        "FROM user WHERE username = ?",
        (username,),
    ).fetchone()
    if target is None:
        return fail("未找到该用户，请检查用户名。", 404)
    if not target["is_active"]:
        return fail("只能转交给启用状态的用户。", 422)
    if not has_permission(db, target, "contract_approve"):
        return fail("转交对象必须具备审批权限。", 422)
    if target["id"] == node["approver_id"]:
        return fail("不能转交给当前审批人。", 409)

    now = now_str()
    reason = (payload.get("comment") or "").strip()
    cursor = db.execute(
        "UPDATE approval_node SET result = 'transferred', comment = ?, acted_at = ? "
        "WHERE id = ? AND result = 'pending' AND node_order = ?",
        (reason, now, node_id, node["node_order"]),
    )
    if cursor.rowcount == 0:
        return fail("该审批已被处理，请刷新后重试。", 409)
    # Inherit sign_mode / group_id so an or/and group node stays part of its
    # group after transfer. Without them _settle_group treats the new node as
    # a single signer, skips peer handling, and the flow can stall forever.
    db.execute(
        """INSERT INTO approval_node
             (instance_id, node_order, node_name, approver_id, result, comment,
              sign_mode, group_id, created_at)
           VALUES (?, ?, ?, ?, 'pending', ?, ?, ?, ?)""",
        (instance["id"], node["node_order"], node["node_name"], target["id"],
         f"由 {resolve_user()['display_name']} 转交",
         node["sign_mode"] if "sign_mode" in node.keys() else "single",
         node["group_id"] if "group_id" in node.keys() else None,
         now),
    )
    db.commit()
    advance_instance(instance["id"])
    log_action("contract", "transfer", object_id=node_id,
               contract_id=contract["id"],
               detail=f"{node['node_name']} 转交给 {target['display_name']}")
    return ok({"message": f"已转交给 {target['display_name']}。"})
