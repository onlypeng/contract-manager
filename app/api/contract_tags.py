"""Contract tag master CRUD (independent from 数据字典 and 分组)."""
from ..db import get_db
from ..master_links import reference_counts
from ..permission_catalog import TAG_READ_PERMS, user_permission_keys
from ..permissions import visible_contract_where
from ..tags import tag_choices, tag_group_options
from ..utils import log_action, now_str
from ._helpers import (
    api_bp, api_login_required, api_permission_required, as_list, body, fail,
    ok, resolve_user,
)


def _validate_payload(db, payload, tag_id=None):
    name = (payload.get("name") or "").strip()
    group_name = (payload.get("group_name") or "").strip()
    errors = []
    from ..validators import validate_fields
    validate_fields(payload, errors=errors, limits={"name": 50}, labels={
        "name": "标签名称", "description": "标签说明", "sort_order": "排序号",
    })
    if not name:
        errors.append("标签名称不能为空。")
    elif db.execute(
        "SELECT 1 FROM contract_tag_master WHERE name = ? AND id IS NOT ?",
        (name, tag_id),
    ).fetchone():
        errors.append("标签名称已存在，请换一个名称。")
    if len(group_name) > 50:
        errors.append("标签分组名称不能超过 50 个字符。")
    if group_name:
        # A tag group must come from the group master so it stays consistent
        # with the contract group selector. Allow an unchanged legacy value so
        # historical tags remain editable before the group migration runs.
        current = ""
        if tag_id is not None:
            existing = db.execute(
                "SELECT group_name FROM contract_tag_master WHERE id = ?", (tag_id,)
            ).fetchone()
            current = (existing["group_name"] or "").strip() if existing else ""
        if group_name != current and not db.execute(
            "SELECT 1 FROM contract_group WHERE name = ?", (group_name,)
        ).fetchone():
            errors.append("标签分组必须来自「分组管理」中已有的分组，请先在分组管理中创建。")
    return name, group_name, errors


@api_bp.get("/tags")
@api_permission_required(*TAG_READ_PERMS)
def list_tags():
    db = get_db()
    user = resolve_user()
    scope_sql, scope_params = visible_contract_where(user)
    rows = db.execute(
        f"""SELECT t.*,
                   COUNT(DISTINCT c.id) AS contract_count,
                   (SELECT COUNT(*) FROM counterparty_tag ct2
                     WHERE ct2.tag = t.name) AS counterparty_count,
                   (SELECT COUNT(*) FROM template_tag tt2
                     WHERE tt2.tag = t.name) AS template_count
              FROM contract_tag_master t
              LEFT JOIN contract_tag ct ON ct.tag = t.name
              LEFT JOIN contract c ON c.id = ct.contract_id AND ({scope_sql})
             GROUP BY t.id
             ORDER BY CASE WHEN t.group_name IS NULL OR t.group_name = '' THEN 1 ELSE 0 END,
                      t.group_name, t.is_active DESC, t.sort_order, t.name""",
        scope_params,
    ).fetchall()
    total_links = db.execute(
        f"""SELECT COUNT(*) AS c FROM contract_tag ct
              JOIN contract c ON c.id = ct.contract_id
             WHERE ({scope_sql})""",
        scope_params,
    ).fetchone()["c"]
    groups = {}
    for row in rows:
        group = row["group_name"] or ""
        groups[group] = groups.get(group, 0) + 1
    return ok({
        "items": as_list(rows),
        "total_links": total_links,
        "groups": [
            {"name": name, "count": count}
            for name, count in sorted(
                groups.items(), key=lambda item: (item[0] == "", item[0])
            )
        ],
        "group_options": tag_group_options(db, include_inactive=True),
        "can_manage": "tag_manage" in user_permission_keys(db, user),
    })


@api_bp.post("/tags")
@api_permission_required("tag_manage")
def create_tag():
    db = get_db()
    payload = body()
    name, group_name, errors = _validate_payload(db, payload)
    if errors:
        return fail("提交的信息有误。", 422, errors)
    now = now_str()
    cursor = db.execute(
        """INSERT INTO contract_tag_master
             (name, group_name, description, sort_order, is_active,
              renewal_enabled, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            name,
            group_name or None,
            (payload.get("description") or "").strip() or None,
            int(payload.get("sort_order") or 0),
            1 if payload.get("is_active", True) else 0,
            1 if payload.get("renewal_enabled", True) else 0,
            now, now,
        ),
    )
    db.commit()
    log_action("tag", "create", object_id=cursor.lastrowid, detail=f"新建标签 {name}")
    return ok({"id": cursor.lastrowid}, message=f"标签「{name}」已创建。")


@api_bp.get("/tags/<int:tag_id>")
@api_permission_required(*TAG_READ_PERMS)
def tag_detail(tag_id):
    db = get_db()
    row = db.execute(
        "SELECT * FROM contract_tag_master WHERE id = ?", (tag_id,)
    ).fetchone()
    if row is None:
        return fail("标签不存在。", 404)
    scope_sql, scope_params = visible_contract_where(resolve_user())
    linked = db.execute(
        f"""SELECT COUNT(*) AS c FROM contract_tag ct
              JOIN contract c ON c.id = ct.contract_id
             WHERE ct.tag = ? AND ({scope_sql})""",
        [row["name"]] + scope_params,
    ).fetchone()["c"]
    linked_contracts = [
        dict(item) for item in db.execute(
            f"""SELECT c.id, c.contract_no, c.title, c.status
                  FROM contract_tag ct
                  JOIN contract c ON c.id = ct.contract_id
                 WHERE ct.tag = ? AND ({scope_sql})
                 ORDER BY c.updated_at DESC, c.id DESC LIMIT 12""",
            [row["name"]] + scope_params,
        ).fetchall()
    ]
    refs = reference_counts(db, tag_name=row["name"])
    counterparts = [
        dict(item) for item in db.execute(
            """SELECT cp.id, cp.name, cp.is_active
                 FROM counterparty_tag ct
                 JOIN counterparty cp ON cp.id = ct.counterparty_id
                WHERE ct.tag = ? ORDER BY cp.name LIMIT 12""",
            (row["name"],),
        ).fetchall()
    ]
    template_samples = [
        dict(item) for item in db.execute(
            """SELECT t.id, t.name, t.is_active
                 FROM template_tag tt
                 JOIN contract_template t ON t.id = tt.template_id
                WHERE tt.tag = ? ORDER BY t.name LIMIT 12""",
            (row["name"],),
        ).fetchall()
    ]
    return ok({
        "tag": dict(row),
        "linked": linked,
        "linked_contracts": linked_contracts,
        "linked_counterparties": refs["counterparties"],
        "linked_templates": refs["templates"],
        "counterparty_samples": counterparts,
        "template_samples": template_samples,
    })


@api_bp.put("/tags/<int:tag_id>")
@api_permission_required("tag_manage")
def update_tag(tag_id):
    db = get_db()
    row = db.execute(
        "SELECT * FROM contract_tag_master WHERE id = ?", (tag_id,)
    ).fetchone()
    if row is None:
        return fail("标签不存在。", 404)

    payload = body()
    name, group_name, errors = _validate_payload(db, payload, tag_id)
    linked = db.execute(
        "SELECT COUNT(*) AS c FROM contract_tag WHERE tag = ?", (row["name"],)
    ).fetchone()["c"]
    renamed = name != row["name"]
    if renamed and linked and not payload.get("sync_contracts"):
        errors.append(
            f"该标签已被 {linked} 份合同使用，请勾选「同步更新已关联合同的标签」后再改名。"
        )
    if errors:
        return fail("提交的信息有误。", 422, errors)

    synced = 0
    synced_counterparties = 0
    synced_templates = 0
    if renamed:
        if linked:
            synced = linked
            db.execute(
                """INSERT OR IGNORE INTO contract_tag (contract_id, tag, created_at)
                   SELECT contract_id, ?, created_at FROM contract_tag WHERE tag = ?""",
                (name, row["name"]),
            )
            db.execute("DELETE FROM contract_tag WHERE tag = ?", (row["name"],))
        # Counterparty and template tag links follow the canonical tag name too.
        for table, id_col in (
            ("counterparty_tag", "counterparty_id"),
            ("template_tag", "template_id"),
        ):
            count = db.execute(
                f"SELECT COUNT(*) FROM {table} WHERE tag = ?", (row["name"],)
            ).fetchone()[0]
            if count:
                db.execute(
                    f"INSERT OR IGNORE INTO {table} ({id_col}, tag, created_at) "
                    f"SELECT {id_col}, ?, created_at FROM {table} WHERE tag = ?",
                    (name, row["name"]),
                )
                db.execute(f"DELETE FROM {table} WHERE tag = ?", (row["name"],))
                if table == "counterparty_tag":
                    synced_counterparties = count
                else:
                    synced_templates = count

    db.execute(
        """UPDATE contract_tag_master SET
             name = ?, group_name = ?, description = ?, sort_order = ?,
             is_active = ?, renewal_enabled = ?, updated_at = ?
           WHERE id = ?""",
        (
            name,
            group_name or None,
            (payload.get("description") or "").strip() or None,
            int(payload.get("sort_order") or 0),
            1 if payload.get("is_active", True) else 0,
            1 if payload.get("renewal_enabled", row["renewal_enabled"]) else 0,
            now_str(), tag_id,
        ),
    )
    db.commit()
    detail = f"编辑标签 {row['name']} → {name}"
    parts = []
    if synced:
        parts.append(f"{synced} 份合同")
        detail += f"，同步 {synced} 份合同"
    if synced_counterparties:
        parts.append(f"{synced_counterparties} 个相对方")
        detail += f"，同步 {synced_counterparties} 个相对方"
    if synced_templates:
        parts.append(f"{synced_templates} 个模板")
        detail += f"，同步 {synced_templates} 个模板"
    log_action("tag", "update", object_id=tag_id, detail=detail)
    return ok(
        {
            "id": tag_id, "renamed": renamed, "synced": synced,
            "synced_counterparties": synced_counterparties,
            "synced_templates": synced_templates, "linked": linked,
        },
        message=f"标签「{name}」已更新"
                + (f"，并同步更新了 {'、'.join(parts)}的标签引用。" if parts else "。"),
    )


@api_bp.post("/tags/<int:tag_id>/renewal")
@api_permission_required("tag_manage")
def toggle_tag_renewal(tag_id):
    """开启/关闭某标签的续签提醒（一次性/单次合同标签可关闭）。"""
    db = get_db()
    row = db.execute(
        "SELECT id, name, renewal_enabled FROM contract_tag_master WHERE id = ?",
        (tag_id,),
    ).fetchone()
    if row is None:
        return fail("标签不存在。", 404)
    payload = body() or {}
    if "renewal_enabled" in payload:
        new_value = 1 if payload.get("renewal_enabled") else 0
    else:
        new_value = 0 if row["renewal_enabled"] else 1
    db.execute(
        "UPDATE contract_tag_master SET renewal_enabled = ?, updated_at = ? WHERE id = ?",
        (new_value, now_str(), tag_id),
    )
    db.commit()
    log_action(
        "tag", "renewal", object_id=tag_id,
        detail=f"标签 {row['name']} 设为{'需要续签提醒' if new_value else '无需续签提醒（一次性/单次合同）'}",
    )
    return ok(
        {"renewal_enabled": bool(new_value)},
        message=f"标签「{row['name']}」已设为{'需要续签提醒' if new_value else '无需续签提醒'}。",
    )


@api_bp.post("/tags/<int:tag_id>/toggle")
@api_permission_required("tag_manage")
def toggle_tag(tag_id):
    db = get_db()
    row = db.execute(
        "SELECT id, name, is_active FROM contract_tag_master WHERE id = ?",
        (tag_id,),
    ).fetchone()
    if row is None:
        return fail("标签不存在。", 404)
    new_value = 0 if row["is_active"] else 1
    db.execute(
        "UPDATE contract_tag_master SET is_active = ?, updated_at = ? WHERE id = ?",
        (new_value, now_str(), tag_id),
    )
    db.commit()
    log_action(
        "tag", "toggle", object_id=tag_id,
        detail=f"标签 {row['name']} 设为{'启用' if new_value else '停用'}",
    )
    return ok(
        {"is_active": bool(new_value)},
        message=f"标签「{row['name']}」已{'启用' if new_value else '停用'}。",
    )


@api_bp.delete("/tags/<int:tag_id>")
@api_permission_required("tag_manage")
def delete_tag(tag_id):
    db = get_db()
    row = db.execute(
        "SELECT id, name FROM contract_tag_master WHERE id = ?", (tag_id,)
    ).fetchone()
    if row is None:
        return fail("标签不存在。", 404)

    linked = db.execute(
        "SELECT COUNT(*) AS c FROM contract_tag WHERE tag = ?", (row["name"],)
    ).fetchone()["c"]
    refs = reference_counts(db, tag_name=row["name"])
    total_refs = linked + refs["counterparties"] + refs["templates"]
    payload = body() or {}
    if total_refs and not payload.get("force"):
        details = []
        if linked:
            details.append(f"{linked} 份合同")
        if refs["counterparties"]:
            details.append(f"{refs['counterparties']} 个相对方")
        if refs["templates"]:
            details.append(f"{refs['templates']} 个模板")
        return fail(
            "该标签已被 " + "、".join(details)
            + " 使用，请确认同时移除所有引用后再删除。",
            422,
        )
    if total_refs:
        db.execute("DELETE FROM contract_tag WHERE tag = ?", (row["name"],))
        db.execute("DELETE FROM counterparty_tag WHERE tag = ?", (row["name"],))
        db.execute("DELETE FROM template_tag WHERE tag = ?", (row["name"],))
    db.execute("DELETE FROM contract_tag_master WHERE id = ?", (tag_id,))
    db.commit()
    parts = []
    if linked:
        parts.append(f"{linked} 份合同")
    if refs["counterparties"]:
        parts.append(f"{refs['counterparties']} 个相对方")
    if refs["templates"]:
        parts.append(f"{refs['templates']} 个模板")
    log_action(
        "tag", "delete", object_id=tag_id,
        detail=f"删除标签 {row['name']}"
               + (f"，并从 {'、'.join(parts)} 移除" if parts else ""),
    )
    return ok(
        {
            "removed_links": linked,
            "removed_counterparty_links": refs["counterparties"],
            "removed_template_links": refs["templates"],
        },
        message=f"标签「{row['name']}」已删除" + (
            f"，已从 {'、'.join(parts)} 中移除。" if parts else "。"
        ),
    )


@api_bp.get("/tags/options")
@api_permission_required(*TAG_READ_PERMS)
def tag_options_api():
    db = get_db()
    return ok([
        {
            "id": row["id"],
            "name": row["name"],
            "group": row.get("group_name") or "",
            "is_active": bool(row["is_active"]),
        }
        for row in tag_choices(db, include_inactive=False)
    ])
