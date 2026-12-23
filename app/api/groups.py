"""Contract groups (project / business line / customer group)."""
from ..db import get_db
from ..groups import MANAGERS, active_group_names, group_choices
from ..permission_catalog import GROUP_READ_PERMS, user_permission_keys
from ..permissions import visible_contract_where
from ..utils import log_action, now_str
from ._helpers import (
    api_bp, api_login_required, api_permission_required, as_list, body, fail,
    ok, resolve_user,
)


@api_bp.get("/groups")
@api_permission_required(*GROUP_READ_PERMS)
def list_groups():
    db = get_db()
    user = resolve_user()
    scope_sql, scope_params = visible_contract_where(user)
    rows = db.execute(
        f"""SELECT g.*, COUNT(c.id) AS contract_count,
                   (SELECT COUNT(*) FROM contract_tag_master t
                     WHERE t.group_name = g.name) AS tag_count,
                   (SELECT COUNT(*) FROM counterparty cp
                     WHERE cp.group_name = g.name) AS counterparty_count,
                   (SELECT COUNT(*) FROM contract_template tpl
                     WHERE tpl.group_name = g.name) AS template_count,
                   SUM(CASE WHEN c.status NOT IN ('archived', 'terminated')
                            THEN 1 ELSE 0 END) AS active_count,
                   SUM(CASE WHEN c.source = 'external' THEN 1 ELSE 0 END) AS external_count,
                   SUM(COALESCE(c.amount, 0)) AS amount_sum
              FROM contract_group g
              LEFT JOIN contract c ON c.group_name = g.name AND ({scope_sql})
             GROUP BY g.id
             ORDER BY g.is_active DESC, g.sort_order, g.name""",
        scope_params,
    ).fetchall()
    unassigned = db.execute(
        f"""SELECT COUNT(*) AS total, SUM(COALESCE(amount, 0)) AS amount_sum
              FROM contract c
             WHERE ({scope_sql}) AND (c.group_name IS NULL OR c.group_name = '')""",
        scope_params,
    ).fetchone()
    return ok({
        "items": as_list(rows),
        "unassigned": dict(unassigned),
        "all_groups": as_list(db.execute(
            "SELECT id, name FROM contract_group ORDER BY sort_order, name"
        ).fetchall()),
        "can_manage": "group_manage" in user_permission_keys(db, user),
    })


@api_bp.post("/groups")
@api_permission_required("group_manage")
def create_group():
    db = get_db()
    payload = body()
    name = (payload.get("name") or "").strip()
    errors = []
    from ..validators import validate_fields
    validate_fields(payload, errors=errors, limits={"name": 50}, labels={
        "name": "分组名称", "description": "分组说明", "sort_order": "排序号",
    })
    if not name:
        errors.append("分组名称不能为空。")
    elif name == "未分组":
        errors.append("「未分组」是系统保留名称，不能用作分组名。")
    elif db.execute("SELECT 1 FROM contract_group WHERE name = ?", (name,)).fetchone():
        errors.append("分组名称已存在，请换一个名称。")
    if errors:
        return fail("提交的信息有误。", 422, errors)

    now = now_str()
    cursor = db.execute(
        """INSERT INTO contract_group
             (name, description, is_active, sort_order, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (name, (payload.get("description") or "").strip() or None,
         1 if payload.get("is_active", True) else 0,
         int(payload.get("sort_order") or 0), now, now),
    )
    db.commit()
    log_action("group", "create", object_id=cursor.lastrowid,
               detail=f"新建分组 {name}")
    return ok({"id": cursor.lastrowid}, message=f"分组「{name}」已创建。")


@api_bp.put("/groups/<int:group_id>")
@api_permission_required("group_manage")
def update_group(group_id):
    db = get_db()
    group = db.execute(
        "SELECT * FROM contract_group WHERE id = ?", (group_id,)
    ).fetchone()
    if group is None:
        return fail("分组不存在。", 404)

    payload = body()
    name = (payload.get("name") or "").strip()
    errors = []
    from ..validators import validate_fields
    validate_fields(payload, errors=errors, limits={"name": 50}, labels={
        "name": "分组名称", "description": "分组说明", "sort_order": "排序号",
    })
    if not name:
        errors.append("分组名称不能为空。")
    elif name == "未分组":
        errors.append("「未分组」是系统保留名称，不能用作分组名。")
    elif db.execute(
        "SELECT 1 FROM contract_group WHERE name = ? AND id != ?", (name, group_id)
    ).fetchone():
        errors.append("分组名称已存在，请换一个名称。")
    if errors:
        return fail("提交的信息有误。", 422, errors)

    linked = db.execute(
        "SELECT COUNT(*) AS c FROM contract WHERE group_name = ?", (group["name"],)
    ).fetchone()["c"]
    linked_tags = db.execute(
        "SELECT COUNT(*) AS c FROM contract_tag_master WHERE group_name = ?",
        (group["name"],),
    ).fetchone()["c"]
    linked_counterparties = db.execute(
        "SELECT COUNT(*) AS c FROM counterparty WHERE group_name = ?",
        (group["name"],),
    ).fetchone()["c"]
    linked_templates = db.execute(
        "SELECT COUNT(*) AS c FROM contract_template WHERE group_name = ?",
        (group["name"],),
    ).fetchone()["c"]
    renamed = name != group["name"]
    synced = 0
    synced_tags = 0
    synced_counterparties = 0
    synced_templates = 0
    now = now_str()
    if renamed:
        # Renaming a group must keep every reference in sync: contracts, tags,
        # counterparties and templates all store the group name as plain text.
        if linked:
            synced = linked
            db.execute(
                "UPDATE contract SET group_name = ?, updated_at = ? WHERE group_name = ?",
                (name, now, group["name"]),
            )
        if linked_tags:
            synced_tags = linked_tags
            db.execute(
                "UPDATE contract_tag_master SET group_name = ?, updated_at = ? "
                "WHERE group_name = ?",
                (name, now, group["name"]),
            )
        if linked_counterparties:
            synced_counterparties = linked_counterparties
            db.execute(
                "UPDATE counterparty SET group_name = ?, updated_at = ? "
                "WHERE group_name = ?",
                (name, now, group["name"]),
            )
        if linked_templates:
            synced_templates = linked_templates
            db.execute(
                "UPDATE contract_template SET group_name = ? WHERE group_name = ?",
                (name, group["name"]),
            )

    db.execute(
        """UPDATE contract_group SET
             name = ?, description = ?, is_active = ?, sort_order = ?, updated_at = ?
           WHERE id = ?""",
        (name, (payload.get("description") or "").strip() or None,
         1 if payload.get("is_active", True) else 0,
         int(payload.get("sort_order") or 0), now, group_id),
    )
    db.commit()
    detail = f"编辑分组 {group['name']} → {name}"
    for count, label in (
        (synced, "合同"), (synced_tags, "标签"),
        (synced_counterparties, "相对方"), (synced_templates, "模板"),
    ):
        if count:
            detail += f"，同步 {count} 个{label}"
    log_action("group", "update", object_id=group_id, detail=detail)
    if renamed:
        parts = []
        for count, label in (
            (synced, "份合同"), (synced_tags, "个标签"),
            (synced_counterparties, "个相对方"), (synced_templates, "个模板"),
        ):
            if count:
                parts.append(f"{count} {label}")
        message = (
            "分组已更新，并同步更新了 " + "、".join(parts) + "的分组引用。"
            if parts else "分组已更新。"
        )
    else:
        message = "分组已更新。"
    return ok({
        "id": group_id,
        "renamed": renamed,
        "synced": synced,
        "synced_tags": synced_tags,
        "synced_counterparties": synced_counterparties,
        "synced_templates": synced_templates,
        "linked": linked,
        "linked_tags": linked_tags,
        "linked_counterparties": linked_counterparties,
        "linked_templates": linked_templates,
    }, message=message)


@api_bp.get("/groups/<int:group_id>")
@api_permission_required("group_manage")
def group_detail(group_id):
    db = get_db()
    group = db.execute(
        "SELECT * FROM contract_group WHERE id = ?", (group_id,)
    ).fetchone()
    if group is None:
        return fail("分组不存在。", 404)
    linked = db.execute(
        "SELECT COUNT(*) AS c FROM contract WHERE group_name = ?", (group["name"],)
    ).fetchone()["c"]
    contract_samples = [
        dict(row) for row in db.execute(
            """SELECT id, contract_no, title, status
                 FROM contract WHERE group_name = ?
                ORDER BY updated_at DESC, id DESC LIMIT 12""",
            (group["name"],),
        ).fetchall()
    ]
    linked_tags = db.execute(
        "SELECT COUNT(*) AS c FROM contract_tag_master WHERE group_name = ?",
        (group["name"],),
    ).fetchone()["c"]
    tag_samples = [
        dict(row) for row in db.execute(
            """SELECT id, name, is_active
                 FROM contract_tag_master WHERE group_name = ?
                ORDER BY sort_order, name LIMIT 12""",
            (group["name"],),
        ).fetchall()
    ]
    linked_counterparties = db.execute(
        "SELECT COUNT(*) AS c FROM counterparty WHERE group_name = ?",
        (group["name"],),
    ).fetchone()["c"]
    counterparty_samples = [
        dict(row) for row in db.execute(
            """SELECT id, name, is_active FROM counterparty
                WHERE group_name = ? ORDER BY name LIMIT 12""",
            (group["name"],),
        ).fetchall()
    ]
    linked_templates = db.execute(
        "SELECT COUNT(*) AS c FROM contract_template WHERE group_name = ?",
        (group["name"],),
    ).fetchone()["c"]
    template_samples = [
        dict(row) for row in db.execute(
            """SELECT id, name, is_active FROM contract_template
                WHERE group_name = ? ORDER BY name LIMIT 12""",
            (group["name"],),
        ).fetchall()
    ]
    return ok({
        "group": dict(group),
        "linked": linked,
        "linked_tags": linked_tags,
        "linked_counterparties": linked_counterparties,
        "linked_templates": linked_templates,
        "contract_samples": contract_samples,
        "tag_samples": tag_samples,
        "counterparty_samples": counterparty_samples,
        "template_samples": template_samples,
    })


@api_bp.post("/groups/<int:group_id>/toggle")
@api_permission_required("group_manage")
def toggle_group(group_id):
    db = get_db()
    group = db.execute(
        "SELECT id, name, is_active FROM contract_group WHERE id = ?", (group_id,)
    ).fetchone()
    if group is None:
        return fail("分组不存在。", 404)
    new_value = 0 if group["is_active"] else 1
    db.execute(
        "UPDATE contract_group SET is_active = ?, updated_at = ? WHERE id = ?",
        (new_value, now_str(), group_id),
    )
    db.commit()
    log_action("group", "toggle", object_id=group_id,
               detail=f"分组 {group['name']} 设为{'启用' if new_value else '停用'}")
    return ok({"is_active": bool(new_value)},
              message=f"分组「{group['name']}」已{'启用' if new_value else '停用'}。")


@api_bp.delete("/groups/<int:group_id>")
@api_permission_required("group_manage")
def delete_group(group_id):
    db = get_db()
    group = db.execute(
        "SELECT id, name FROM contract_group WHERE id = ?", (group_id,)
    ).fetchone()
    if group is None:
        return fail("分组不存在。", 404)

    linked = db.execute(
        "SELECT COUNT(*) AS c FROM contract WHERE group_name = ?", (group["name"],)
    ).fetchone()["c"]
    linked_tags = db.execute(
        "SELECT COUNT(*) AS c FROM contract_tag_master WHERE group_name = ?",
        (group["name"],),
    ).fetchone()["c"]
    linked_counterparties = db.execute(
        "SELECT COUNT(*) AS c FROM counterparty WHERE group_name = ?",
        (group["name"],),
    ).fetchone()["c"]
    linked_templates = db.execute(
        "SELECT COUNT(*) AS c FROM contract_template WHERE group_name = ?",
        (group["name"],),
    ).fetchone()["c"]
    payload = body()
    migrate_to = (payload.get("migrate_to") or "").strip()
    target_name = None
    if linked or linked_tags or linked_counterparties or linked_templates:
        if linked and not migrate_to:
            return fail(f"该分组下还有 {linked} 个合同，请先选择迁移目标。", 422)
        if migrate_to and migrate_to != "__none__":
            try:
                target_id = int(migrate_to)
            except (TypeError, ValueError):
                return fail("迁移目标无效。", 422)
            target = db.execute(
                "SELECT name FROM contract_group WHERE id = ? AND id != ?",
                (target_id, group_id),
            ).fetchone()
            if target is None:
                return fail("迁移目标不存在。", 422)
            target_name = target["name"]
        now = now_str()
        if linked:
            db.execute(
                "UPDATE contract SET group_name = ?, updated_at = ? WHERE group_name = ?",
                (target_name, now, group["name"]),
            )
        if linked_tags:
            # Tags without an explicit target become ungrouped (NULL), matching
            # how contracts fall back to 未分组.
            db.execute(
                "UPDATE contract_tag_master SET group_name = ?, updated_at = ? "
                "WHERE group_name = ?",
                (target_name, now, group["name"]),
            )
        if linked_counterparties:
            db.execute(
                "UPDATE counterparty SET group_name = ?, updated_at = ? "
                "WHERE group_name = ?",
                (target_name, now, group["name"]),
            )
        if linked_templates:
            db.execute(
                "UPDATE contract_template SET group_name = ? WHERE group_name = ?",
                (target_name, group["name"]),
            )
    db.execute("DELETE FROM contract_group WHERE id = ?", (group_id,))
    db.commit()
    detail = f"删除分组 {group['name']}"
    for count, label in (
        (linked, "合同"), (linked_tags, "标签"),
        (linked_counterparties, "相对方"), (linked_templates, "模板"),
    ):
        if count:
            detail += f"，{count} 个{label}迁移到 {target_name or '未分组'}"
    log_action("group", "delete", object_id=group_id, detail=detail)
    parts = []
    for count, label in (
        (linked, "份合同"), (linked_tags, "个标签"),
        (linked_counterparties, "个相对方"), (linked_templates, "个模板"),
    ):
        if count:
            parts.append(f"已迁移 {count} {label}")
    return ok({
        "migrated": linked,
        "migrated_tags": linked_tags,
        "migrated_counterparties": linked_counterparties,
        "migrated_templates": linked_templates,
    }, message=f"分组「{group['name']}」已删除" + ("，" + "，".join(parts) if parts else "") + "。")


@api_bp.get("/groups/options")
@api_permission_required(*GROUP_READ_PERMS)
def group_options():
    db = get_db()
    return ok([
        {"id": row["id"], "name": row["name"], "is_active": bool(row["is_active"])}
        for row in group_choices(db, include_inactive=False)
    ])
