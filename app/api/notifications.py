"""Personal notification inbox."""
from ..db import get_db
from ..notifications import (
    VALID_CONTRACT_NOTICE,
    notify_count,
    purge_invalid_notifications,
    todo_unread_count,
)
from ..permission_catalog import has_permission
from ..utils import now_str
from ._helpers import (
    api_bp, api_permission_required, arg, arg_int, as_list, fail, ok,
    resolve_user,
)

LIMIT = 200
VALID_TYPES = {"approval_todo", "approval_completed"}


@api_bp.get("/notifications")
@api_permission_required("notification:read")
def list_notifications():
    db = get_db()
    user = resolve_user()
    unread_only = arg_int("unread", 0) == 1
    notify_type = arg("type")
    clauses = ["n.user_id = ?", VALID_CONTRACT_NOTICE]
    params = [user["id"]]
    if unread_only:
        clauses.append("n.is_read = 0")
    if notify_type in VALID_TYPES:
        clauses.append("n.notify_type = ?")
        params.append(notify_type)
    where = " AND ".join(clauses)
    rows = db.execute(
        f"""SELECT n.id, n.contract_id, n.instance_id, n.notify_type,
                   n.title, n.body, n.link, n.is_read, n.created_at, n.read_at,
                   c.contract_no, c.status AS contract_status
              FROM notification n
              LEFT JOIN contract c ON c.id = n.contract_id
             WHERE {where}
             ORDER BY n.is_read, n.created_at DESC, n.id DESC
             LIMIT ?""",
        (*params, LIMIT),
    ).fetchall()
    return ok({
        "items": as_list(rows),
        "unread_count": notify_count(db, user["id"]),
        "unread_todos": todo_unread_count(db, user["id"]),
    })


@api_bp.get("/notifications/unread-count")
@api_permission_required("notification:read")
def unread_count():
    db = get_db()
    user_id = resolve_user()["id"]
    return ok({
        "count": notify_count(db, user_id),
        "todos": todo_unread_count(db, user_id),
    })


@api_bp.post("/notifications/<int:notification_id>/read")
@api_permission_required("notification:read")
def mark_read(notification_id):
    db = get_db()
    user = resolve_user()
    row = db.execute(
        "SELECT id, user_id, is_read FROM notification WHERE id = ?",
        (notification_id,),
    ).fetchone()
    if row is None:
        return fail("通知不存在。", 404)
    if row["user_id"] != user["id"]:
        return fail("无权操作该通知。", 403)
    if not row["is_read"]:
        db.execute(
            "UPDATE notification SET is_read = 1, read_at = ? WHERE id = ?",
            (now_str(), notification_id),
        )
        db.commit()
    return ok({"id": notification_id})


@api_bp.post("/notifications/read-all")
@api_permission_required("notification:read")
def mark_all_read():
    db = get_db()
    user = resolve_user()
    cursor = db.execute(
        "UPDATE notification SET is_read = 1, read_at = ? "
        "WHERE user_id = ? AND is_read = 0",
        (now_str(), user["id"]),
    )
    db.commit()
    return ok({"updated": cursor.rowcount},
              message=f"已将 {cursor.rowcount} 条通知标记为已读。")


@api_bp.delete("/notifications/<int:notification_id>")
@api_permission_required("notification:read")
def delete_notification(notification_id):
    db = get_db()
    user = resolve_user()
    row = db.execute(
        "SELECT id, user_id FROM notification WHERE id = ?", (notification_id,)
    ).fetchone()
    if row is None:
        return fail("通知不存在。", 404)
    if row["user_id"] != user["id"] and not has_permission(db, user, "notification:manage"):
        return fail("无权删除该通知。", 403)
    db.execute("DELETE FROM notification WHERE id = ?", (notification_id,))
    db.commit()
    return ok({"id": notification_id}, message="通知已删除。")


@api_bp.delete("/notifications/invalid")
@api_permission_required("notification:manage")
def delete_invalid_notifications():
    """Clean up historical notifications pointing at deleted/missing contracts."""
    deleted = purge_invalid_notifications(get_db())
    return ok({"deleted": deleted}, message=f"已清理 {deleted} 条失效通知。")
