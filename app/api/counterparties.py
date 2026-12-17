"""Counterparty (customer/supplier) master data API."""
import re

from flask import request

from ..counterparties import counterparty_choices, counterparty_references
from ..dictionaries import active_dict_values
from ..db import get_db
from ..permission_catalog import user_permission_keys
from ..permissions import visible_contract_where
from ..utils import log_action, now_str
from ._helpers import (
    api_bp, api_login_required, api_permission_required, as_list, body, fail,
    ok, resolve_user,
)

MANAGERS = ("admin", "legal")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

FIELDS = (
    "name", "category", "contact_person", "contact_phone", "email",
    "address", "tax_no", "bank_name", "bank_account", "remark",
)


def _payload_fields(db, payload, current_category=None):
    cleaned = {
        key: ("" if payload.get(key) is None else str(payload.get(key)).strip())
        for key in FIELDS
    }
    errors = []
    if not cleaned["name"]:
        errors.append("相对方名称不能为空。")
    elif len(cleaned["name"]) > 100:
        errors.append("相对方名称不能超过 100 个字符。")
    if cleaned["email"] and not EMAIL_RE.match(cleaned["email"]):
        errors.append("联系邮箱格式不正确。")
    from ..validators import validate_profile_fields
    validate_profile_fields(cleaned, errors=errors)
    category = cleaned["category"]
    if category and category != (current_category or ""):
        allowed = active_dict_values(db, "counterparty_category")
        if category not in allowed:
            errors.append(
                f"相对方类别「{category}」不在启用字典中，请从下拉框选择"
                "（可在数据字典「相对方类别」中维护）。"
            )
    return cleaned, errors


@api_bp.get("/counterparties")
@api_login_required
def list_counterparties():
    db = get_db()
    user = resolve_user()
    scope_sql, scope_params = visible_contract_where(user)
    keyword = request.args.get("keyword", "").strip()
    params = list(scope_params)
    where = "1=1"
    if keyword:
        where += " AND (c.name LIKE ? OR c.contact_person LIKE ? OR c.tax_no LIKE ?)"
        like = f"%{keyword}%"
        params += [like, like, like]
    rows = db.execute(
        f"""SELECT cp.*,
                   COUNT(c.id) AS contract_count,
                   SUM(CASE WHEN c.status NOT IN ('archived','terminated')
                            THEN 1 ELSE 0 END) AS active_count,
                   SUM(COALESCE(c.amount, 0)) AS amount_sum
              FROM counterparty cp
              LEFT JOIN contract c
                ON c.counterparty = cp.name AND ({scope_sql})
             WHERE {where}
             GROUP BY cp.id
             ORDER BY cp.is_active DESC, cp.name""",
        params,
    ).fetchall()
    perm_keys = user_permission_keys(db, user)
    can_manage = "counterparty_manage" in perm_keys
    can_view_detail = can_manage or "menu_counterparties" in perm_keys
    sensitive = (
        "contact_person", "contact_phone", "email", "address",
        "tax_no", "bank_name", "bank_account", "remark",
    )
    items = []
    for row in rows:
        item = dict(row)
        if not can_view_detail:
            for key in sensitive:
                item.pop(key, None)
        items.append(item)
    return ok({
        "items": items,
        "can_manage": can_manage,
    })


@api_bp.get("/counterparties/options")
@api_login_required
def counterparty_options():
    db = get_db()
    keyword = request.args.get("keyword", "").strip()
    rows = [dict(r) for r in db.execute(
        "SELECT id, name, category FROM counterparty WHERE is_active = 1 ORDER BY name"
    ).fetchall()]
    if keyword:
        low = keyword.lower()
        rows = [r for r in rows if low in r["name"].lower()]
    return ok(rows)


@api_bp.get("/counterparties/<int:cp_id>")
@api_login_required
def counterparty_detail(cp_id):
    db = get_db()
    perm_keys = user_permission_keys(db, resolve_user())
    if not ({"counterparty_manage", "menu_counterparties"} & perm_keys):
        return fail("你没有权限查看相对方详情。", 403)
    row = db.execute("SELECT * FROM counterparty WHERE id = ?", (cp_id,)).fetchone()
    if row is None:
        return fail("相对方不存在。", 404)
    refs = counterparty_references(db, row["name"])
    return ok({"counterparty": dict(row), "references": refs})


@api_bp.post("/counterparties")
@api_permission_required("counterparty_manage")
def create_counterparty():
    db = get_db()
    payload = body()
    values, errors = _payload_fields(db, payload)
    if errors:
        return fail("提交的信息有误。", 422, errors)
    if db.execute(
        "SELECT 1 FROM counterparty WHERE name = ?", (values["name"],)
    ).fetchone():
        return fail("提交的信息有误。", 422, ["同名相对方已存在。"])

    now = now_str()
    cursor = db.execute(
        """INSERT INTO counterparty
             (name, category, contact_person, contact_phone, email, address,
              tax_no, bank_name, bank_account, remark, is_active,
              created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            values["name"], values["category"] or None,
            values["contact_person"] or None, values["contact_phone"] or None,
            values["email"] or None, values["address"] or None,
            values["tax_no"] or None, values["bank_name"] or None,
            values["bank_account"] or None,
            values["remark"] or None,
            1 if payload.get("is_active", True) else 0, now, now,
        ),
    )
    db.commit()
    log_action("counterparty", "create", object_id=cursor.lastrowid,
               detail=f"新建相对方 {values['name']}")
    return ok({"id": cursor.lastrowid}, message=f"相对方「{values['name']}」已创建。")


@api_bp.put("/counterparties/<int:cp_id>")
@api_permission_required("counterparty_manage")
def update_counterparty(cp_id):
    db = get_db()
    row = db.execute("SELECT * FROM counterparty WHERE id = ?", (cp_id,)).fetchone()
    if row is None:
        return fail("相对方不存在。", 404)
    payload = body()
    values, errors = _payload_fields(db, payload, current_category=row["category"])
    if errors:
        return fail("提交的信息有误。", 422, errors)
    if db.execute(
        "SELECT 1 FROM counterparty WHERE name = ? AND id != ?",
        (values["name"], cp_id),
    ).fetchone():
        return fail("提交的信息有误。", 422, ["同名相对方已存在。"])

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
             bank_account = ?, remark = ?,
             is_active = ?, updated_at = ?
           WHERE id = ?""",
        (
            values["name"], values["category"] or None,
            values["contact_person"] or None, values["contact_phone"] or None,
            values["email"] or None, values["address"] or None,
            values["tax_no"] or None, values["bank_name"] or None,
            values["bank_account"] or None,
            values["remark"] or None,
            1 if payload.get("is_active", True) else 0, now_str(), cp_id,
        ),
    )
    db.commit()
    detail = f"编辑相对方 {row['name']} → {values['name']}"
    if synced:
        detail += f"，同步 {synced} 份合同"
    log_action("counterparty", "update", object_id=cp_id, detail=detail)
    return ok({"id": cp_id, "synced": synced},
              message="相对方已更新" + (f"，并同步了 {synced} 份合同。" if synced else "。"))


@api_bp.post("/counterparties/<int:cp_id>/toggle")
@api_permission_required("counterparty_manage")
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
@api_permission_required("counterparty_manage")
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
@api_login_required
def counterparty_choices_route():
    """Choice list including the current contract's historical value."""
    db = get_db()
    current = request.args.get("current", "").strip()
    rows = counterparty_choices(db, current=current, include_inactive=True)
    perm_keys = user_permission_keys(db, resolve_user())
    if not ({"counterparty_manage", "menu_counterparties"} & perm_keys):
        safe = []
        for row in rows:
            safe.append({
                "id": row.get("id"),
                "name": row.get("name"),
                "category": row.get("category"),
                "is_active": row.get("is_active"),
                **({"historical": True} if row.get("historical") else {}),
            })
        rows = safe
    return ok(rows)
