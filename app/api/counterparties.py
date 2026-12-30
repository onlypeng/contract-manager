"""Counterparty (customer/supplier) master data API."""
from flask import request

from ..counterparties import counterparty_choices, counterparty_references
from ..dictionaries import active_dict_values
from ..db import get_db
from ..file_names import clean_display_name
from ..master_links import (
    link_filter, load_tags, parse_links, save_tags, tag_map,
)
from ..permission_catalog import COUNTERPARTY_READ_PERMS, user_permission_keys
from ..permissions import visible_contract_where
from ..uploads import (
    bind_counterparty_staged_uploads, prepare_counterparty_staged_uploads,
    resolve_staged_tokens,
)
from ..utils import log_action, now_str
from ._helpers import (
    api_bp, api_login_required, api_permission_required, as_list, body, fail,
    ok, resolve_user,
)

FIELDS = (
    "name", "category", "contact_person", "contact_phone", "email",
    "address", "tax_no", "bank_name", "bank_account", "group_name", "remark",
)


def _payload_fields(db, payload, current=None):
    current = current or {}
    cleaned = {
        key: ("" if payload.get(key) is None else str(payload.get(key)).strip())
        for key in FIELDS
    }
    errors = []
    if not cleaned["name"]:
        errors.append("相对方名称不能为空。")
    # One shared rule set for phone / email / credit code / bank account and
    # text length; no per-endpoint regex duplicates.
    from ..validators import validate_fields
    validate_fields(
        cleaned, errors=errors,
        labels={"email": "联系邮箱", "name": "相对方名称", "group_name": "分组"},
        limits={"group_name": 50},
    )
    category = cleaned["category"]
    if category and category != (current.get("category") or ""):
        allowed = active_dict_values(db, "counterparty_category")
        if category not in allowed:
            errors.append(
                f"相对方类别「{category}」不在启用字典中，请从下拉框选择"
                "（可在数据字典「相对方类别」中维护）。"
            )
    existing_tags = current.get("tags") if isinstance(current, dict) else None
    group, tags, errors = parse_links(
        db, cleaned["group_name"], payload.get("tags"), errors,
        current_group=current.get("group_name"), current_tags=existing_tags,
    )
    cleaned["group_name"] = group or ""
    return cleaned, tags, errors


def _prepare_file_changes(db, cp_id, payload, user):
    """Validate staged uploads, deletions and renames sent with the form.

    Returns ``(plan, errors)``; nothing is written yet so the caller can abort
    the whole save (including the counterparty itself) on any invalid input.
    """
    errors = []
    delete_ids = []
    for raw in (payload.get("delete_file_ids") or []):
        try:
            delete_ids.append(int(raw))
        except (TypeError, ValueError):
            errors.append("附件删除标识无效。")
    delete_ids = list(dict.fromkeys(delete_ids))
    if delete_ids:
        placeholders = ",".join("?" for _ in delete_ids)
        live_ids = {
            row["id"] for row in db.execute(
                "SELECT id FROM counterparty_file "
                "WHERE counterparty_id = ? AND deleted_at IS NULL "
                f"AND id IN ({placeholders})",
                (cp_id, *delete_ids),
            )
        }
        delete_ids = [i for i in delete_ids if i in live_ids]

    raw_renames = payload.get("rename_files") or {}
    if isinstance(raw_renames, dict):
        rename_items = list(raw_renames.items())
    elif isinstance(raw_renames, list):
        rename_items = [
            (it.get("id"), it.get("name")) for it in raw_renames
            if isinstance(it, dict)
        ]
    else:
        errors.append("附件改名信息格式无效。")
        rename_items = []
    renames = []
    for raw_id, raw_name in rename_items:
        try:
            file_id = int(raw_id)
        except (TypeError, ValueError):
            errors.append("附件改名标识无效。")
            continue
        row = db.execute(
            "SELECT * FROM counterparty_file "
            "WHERE id = ? AND counterparty_id = ? AND deleted_at IS NULL",
            (file_id, cp_id),
        ).fetchone()
        if row is None or file_id in delete_ids:
            errors.append("部分附件不存在或已删除，请刷新后重试。")
            continue
        new_name, name_error = clean_display_name(raw_name, row["original_name"])
        if name_error:
            errors.append(f"「{row['original_name']}」：{name_error}")
        elif new_name != row["original_name"]:
            renames.append((file_id, row["original_name"], new_name))

    token_errors = []
    staged_rows = resolve_staged_tokens(
        db, payload.get("file_tokens"), user, token_errors
    )
    errors.extend(token_errors)
    if any(row["file_category"] != "counterparty" for row in staged_rows):
        errors.append("上传文件类别无效，请重新选择文件。")

    existing = db.execute(
        "SELECT COUNT(*) AS c FROM counterparty_file "
        "WHERE counterparty_id = ? AND deleted_at IS NULL",
        (cp_id,),
    ).fetchone()["c"]
    if not errors and staged_rows:
        quota_error = prepare_counterparty_staged_uploads(
            db, staged_rows, cp_id, existing_count=existing - len(delete_ids)
        )
        if quota_error:
            errors.append(quota_error)

    return {
        "delete_ids": delete_ids,
        "renames": renames,
        "staged_rows": staged_rows,
    }, errors


def _apply_file_changes(db, cp_id, plan, party_name):
    """Persist validated file changes; safe to call after all checks passed."""
    now = now_str()
    for file_id in plan["delete_ids"]:
        row = db.execute(
            "SELECT original_name FROM counterparty_file WHERE id = ?", (file_id,)
        ).fetchone()
        db.execute(
            "UPDATE counterparty_file SET deleted_at = ? WHERE id = ?",
            (now, file_id),
        )
        log_action("counterparty_file", "delete", object_id=file_id,
                   detail=f"相对方「{party_name}」删除资质附件：{row['original_name']}")
    for file_id, old_name, new_name in plan["renames"]:
        db.execute(
            "UPDATE counterparty_file SET original_name = ?, updated_at = ? WHERE id = ?",
            (new_name, now, file_id),
        )
        log_action("counterparty_file", "rename", object_id=file_id,
                   detail=f"相对方「{party_name}」附件改名为：{new_name}")
    warnings = []
    saved = bind_counterparty_staged_uploads(db, plan["staged_rows"], cp_id, warnings)
    for item in saved:
        log_action("counterparty_file", "upload", object_id=item["id"],
                   detail=f"相对方「{party_name}」上传资质附件：{item['original_name']}")
    return len(saved), warnings


def _filter_args():
    """Group / tag filter values accepted by list & options endpoints."""
    raw_tags = request.args.getlist("tags") + request.args.getlist("tag")
    tags = []
    for item in raw_tags:
        for part in str(item or "").replace("，", ",").replace("、", ",").split(","):
            text = part.strip()
            if text and text not in tags:
                tags.append(text)
    return (
        request.args.get("group_name", "").strip(),
        tags,
        request.args.get("strict_group", "") in ("1", "true", "True"),
    )


@api_bp.get("/counterparties")
@api_permission_required(*COUNTERPARTY_READ_PERMS)
def list_counterparties():
    db = get_db()
    user = resolve_user()
    scope_sql, scope_params = visible_contract_where(user)
    keyword = request.args.get("keyword", "").strip()
    group_name, tags, strict_group = _filter_args()
    params = list(scope_params)
    where = "1=1"
    if keyword:
        where += (
            " AND (cp.name LIKE ? OR cp.contact_person LIKE ? "
            "OR cp.tax_no LIKE ? OR cp.group_name LIKE ?)"
        )
        like = f"%{keyword}%"
        params += [like, like, like, like]
    link_sql, link_params = link_filter(
        "counterparty", "cp", group_name, tags, strict_group=strict_group
    )
    where += f" AND ({link_sql})"
    params += link_params
    rows = db.execute(
        f"""SELECT cp.*,
                   COUNT(c.id) AS contract_count,
                   SUM(CASE WHEN c.status NOT IN ('archived','terminated')
                            THEN 1 ELSE 0 END) AS active_count,
                   SUM(COALESCE(c.amount, 0)) AS amount_sum,
                   (SELECT COUNT(*) FROM counterparty_file cf
                     WHERE cf.counterparty_id = cp.id AND cf.deleted_at IS NULL) AS file_count
              FROM counterparty cp
              LEFT JOIN contract c
                ON c.counterparty = cp.name AND ({scope_sql})
             WHERE {where}
             GROUP BY cp.id
             ORDER BY cp.is_active DESC, cp.name""",
        params,
    ).fetchall()
    tags_by_id = tag_map(db, "counterparty", [row["id"] for row in rows])
    perm_keys = user_permission_keys(db, user)
    can_manage = "counterparty:manage" in perm_keys
    can_view_detail = can_manage or "counterparty:read" in perm_keys
    sensitive = (
        "contact_person", "contact_phone", "email", "address",
        "tax_no", "bank_name", "bank_account", "remark",
    )
    items = []
    for row in rows:
        item = dict(row)
        item["tags"] = tags_by_id.get(row["id"], [])
        if not can_view_detail:
            for key in sensitive:
                item.pop(key, None)
            item.pop("file_count", None)
        items.append(item)
    return ok({
        "items": items,
        "can_manage": can_manage,
    })


@api_bp.get("/counterparties/options")
@api_permission_required(*COUNTERPARTY_READ_PERMS)
def counterparty_options():
    db = get_db()
    keyword = request.args.get("keyword", "").strip()
    group_name, tags, strict_group = _filter_args()
    link_sql, link_params = link_filter(
        "counterparty", "cp", group_name, tags, strict_group=strict_group
    )
    clauses = ["cp.is_active = 1", link_sql]
    params = list(link_params)
    if keyword:
        clauses.append("cp.name LIKE ?")
        params.append(f"%{keyword}%")
    rows = db.execute(
        f"SELECT cp.id, cp.name, cp.category, cp.group_name FROM counterparty cp "
        f"WHERE {' AND '.join(clauses)} ORDER BY cp.name",
        params,
    ).fetchall()
    tags_by_id = tag_map(db, "counterparty", [row["id"] for row in rows])
    return ok([
        {**dict(row), "tags": tags_by_id.get(row["id"], [])}
        for row in rows
    ])


@api_bp.get("/counterparties/<int:cp_id>")
@api_permission_required("counterparty:manage")
def counterparty_detail(cp_id):
    db = get_db()
    perm_keys = user_permission_keys(db, resolve_user())
    if not ({"counterparty:manage", "counterparty:read"} & perm_keys):
        return fail("你没有权限查看相对方详情。", 403)
    row = db.execute("SELECT * FROM counterparty WHERE id = ?", (cp_id,)).fetchone()
    if row is None:
        return fail("相对方不存在。", 404)
    item = dict(row)
    item["tags"] = load_tags(db, "counterparty", cp_id)
    from .. import counterparty_files as cp_files
    item["files"] = cp_files.list_files(db, cp_id)
    refs = counterparty_references(db, row["name"])
    return ok({"counterparty": item, "references": refs})


@api_bp.post("/counterparties")
@api_permission_required("counterparty:manage")
def create_counterparty():
    db = get_db()
    payload = body()
    values, tags, errors = _payload_fields(db, payload)
    if errors:
        return fail("提交的信息有误。", 422, errors)
    if db.execute(
        "SELECT 1 FROM counterparty WHERE name = ?", (values["name"],)
    ).fetchone():
        return fail("提交的信息有误。", 422, ["同名相对方已存在。"])
    plan, file_errors = _prepare_file_changes(db, 0, payload, resolve_user())
    if file_errors:
        return fail("提交的信息有误。", 422, file_errors)

    now = now_str()
    cursor = db.execute(
        """INSERT INTO counterparty
             (name, category, contact_person, contact_phone, email, address,
              tax_no, bank_name, bank_account, group_name, remark, is_active,
              created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            values["name"], values["category"] or None,
            values["contact_person"] or None, values["contact_phone"] or None,
            values["email"] or None, values["address"] or None,
            values["tax_no"] or None, values["bank_name"] or None,
            values["bank_account"] or None, values["group_name"] or None,
            values["remark"] or None,
            1 if payload.get("is_active", True) else 0, now, now,
        ),
    )
    save_tags(db, "counterparty", cursor.lastrowid, tags)
    _apply_file_changes(db, cursor.lastrowid, plan, values["name"])
    db.commit()
    log_action("counterparty", "create", object_id=cursor.lastrowid,
               detail=f"新建相对方 {values['name']}")
    return ok({"id": cursor.lastrowid}, message=f"相对方「{values['name']}」已创建。")


@api_bp.put("/counterparties/<int:cp_id>")
@api_permission_required("counterparty:manage")
def update_counterparty(cp_id):
    db = get_db()
    row = db.execute("SELECT * FROM counterparty WHERE id = ?", (cp_id,)).fetchone()
    if row is None:
        return fail("相对方不存在。", 404)
    payload = body()
    current = dict(row)
    current["tags"] = load_tags(db, "counterparty", cp_id)
    values, tags, errors = _payload_fields(db, payload, current=current)
    if errors:
        return fail("提交的信息有误。", 422, errors)
    if db.execute(
        "SELECT 1 FROM counterparty WHERE name = ? AND id != ?",
        (values["name"], cp_id),
    ).fetchone():
        return fail("提交的信息有误。", 422, ["同名相对方已存在。"])
    plan, file_errors = _prepare_file_changes(db, cp_id, payload, resolve_user())
    if file_errors:
        return fail("提交的信息有误。", 422, file_errors)

    renamed = values["name"] != row["name"]
    synced = 0
    if renamed and payload.get("sync_contracts"):
        synced = db.execute(
            "UPDATE contract SET counterparty = ?, updated_at = ? WHERE counterparty = ?",
            (values["name"], now_str(), row["name"]),
        ).rowcount

    db.execute(
        """UPDATE counterparty SET
             name = ?, category = ?, contact_person = ?, contact_phone = ?,
             email = ?, address = ?, tax_no = ?, bank_name = ?,
             bank_account = ?, group_name = ?, remark = ?,
             is_active = ?, updated_at = ?
           WHERE id = ?""",
        (
            values["name"], values["category"] or None,
            values["contact_person"] or None, values["contact_phone"] or None,
            values["email"] or None, values["address"] or None,
            values["tax_no"] or None, values["bank_name"] or None,
            values["bank_account"] or None, values["group_name"] or None,
            values["remark"] or None,
            1 if payload.get("is_active", True) else 0, now_str(), cp_id,
        ),
    )
    save_tags(db, "counterparty", cp_id, tags)
    _apply_file_changes(db, cp_id, plan, values["name"])
    db.commit()
    detail = f"编辑相对方 {row['name']} → {values['name']}"
    if synced:
        detail += f"，同步 {synced} 份合同"
    log_action("counterparty", "update", object_id=cp_id, detail=detail)
    return ok({"id": cp_id, "synced": synced},
              message="相对方已更新" + (f"，并同步了 {synced} 份合同。" if synced else "。"))


@api_bp.post("/counterparties/<int:cp_id>/toggle")
@api_permission_required("counterparty:manage")
def toggle_counterparty(cp_id):
    db = get_db()
    row = db.execute("SELECT id, name, is_active FROM counterparty WHERE id = ?", (cp_id,)).fetchone()
    if row is None:
        return fail("相对方不存在。", 404)
    new_value = 0 if row["is_active"] else 1
    db.execute(
        "UPDATE counterparty SET is_active = ?, updated_at = ? WHERE id = ?",
        (new_value, now_str(), cp_id),
    )
    db.commit()
    log_action("counterparty", "toggle", object_id=cp_id,
               detail=f"相对方 {row['name']} 设为{'启用' if new_value else '停用'}")
    return ok({"is_active": bool(new_value)},
              message=f"相对方「{row['name']}」已{'启用' if new_value else '停用'}。")


@api_bp.delete("/counterparties/<int:cp_id>")
@api_permission_required("counterparty:manage")
def delete_counterparty(cp_id):
    db = get_db()
    row = db.execute("SELECT id, name FROM counterparty WHERE id = ?", (cp_id,)).fetchone()
    if row is None:
        return fail("相对方不存在。", 404)
    refs = counterparty_references(db, row["name"])
    payload = body()
    migrate_to = (payload.get("migrate_to") or "").strip()
    if refs["contracts"]:
        if not migrate_to:
            return fail(
                f"「{row['name']}」下还有 {refs['contracts']} 份合同，请先选择迁移目标。", 422,
            )
        if migrate_to != "__none__":
            try:
                target_id = int(migrate_to)
            except (TypeError, ValueError):
                return fail("迁移目标无效。", 422)
            target = db.execute(
                "SELECT name FROM counterparty WHERE id = ? AND id != ?",
                (target_id, cp_id),
            ).fetchone()
            if target is None:
                return fail("迁移目标不存在。", 422)
            # Re-point contracts at the target's canonical name. "__none__"
            # keeps the existing free-text value (the contract schema forbids
            # a blank counterparty), so no UPDATE is needed in that case.
            db.execute(
                "UPDATE contract SET counterparty = ?, updated_at = ? WHERE counterparty = ?",
                (target["name"], now_str(), row["name"]),
            )
    db.execute("DELETE FROM counterparty WHERE id = ?", (cp_id,))
    db.commit()
    log_action("counterparty", "delete", object_id=cp_id,
               detail=f"删除相对方 {row['name']}")
    return ok({"migrated": refs["contracts"]}, message=f"相对方「{row['name']}」已删除。")


@api_bp.get("/counterparties/choices")
@api_permission_required(*COUNTERPARTY_READ_PERMS)
def counterparty_choices_route():
    """Choice list including the current contract's historical value."""
    db = get_db()
    current = request.args.get("current", "").strip()
    rows = counterparty_choices(db, current=current, include_inactive=True)
    tags_by_id = tag_map(
        db, "counterparty", [row["id"] for row in rows if row.get("id")]
    )
    for row in rows:
        row["tags"] = tags_by_id.get(row.get("id"), [])
    perm_keys = user_permission_keys(db, resolve_user())
    if not ({"counterparty:manage", "counterparty:read"} & perm_keys):
        safe = []
        for row in rows:
            safe.append({
                "id": row.get("id"),
                "name": row.get("name"),
                "category": row.get("category"),
                "group_name": row.get("group_name"),
                "tags": row.get("tags", []),
                "is_active": row.get("is_active"),
                **({"historical": True} if row.get("historical") else {}),
            })
        rows = safe
    return ok(rows)
