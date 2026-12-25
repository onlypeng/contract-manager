"""Data dictionary types and entries."""
from ..db import get_db
from ..dictionaries import _entry_references
from ..utils import log_action, now_str
from ._helpers import (
    api_bp, api_login_required, api_permission_required, as_list, body, fail, ok,
)


@api_bp.get("/dictionaries")
@api_permission_required("dictionary:read", "dictionary:manage")
def list_dictionaries():
    db = get_db()
    types = db.execute(
        """SELECT t.*, COUNT(e.id) AS entry_count,
                  SUM(CASE WHEN e.is_active = 1 THEN 1 ELSE 0 END) AS active_count
             FROM dict_type t
             LEFT JOIN dict_entry e ON e.type_code = t.code
            GROUP BY t.code
            ORDER BY t.sort_order, t.code"""
    ).fetchall()
    entries = db.execute(
        "SELECT * FROM dict_entry ORDER BY type_code, sort_order, id"
    ).fetchall()
    grouped = {}
    for entry in entries:
        grouped.setdefault(entry["type_code"], []).append(dict(entry))
    return ok({
        "types": as_list(types),
        "grouped": grouped,
        "can_manage": True,
    })


@api_bp.post("/dictionaries/types")
@api_permission_required("dictionary:manage")
def create_type():
    db = get_db()
    payload = body()
    code = (payload.get("code") or "").strip().lower()
    name = (payload.get("name") or "").strip()
    errors = []
    from ..validators import validate_fields
    validate_fields(payload, errors=errors, labels={
        "code": "类型编码", "name": "类型名称", "description": "类型说明",
        "sort_order": "排序号",
    })
    if not code or not name:
        errors.append("类型编码和名称均为必填项。")
    elif not all(ch.isalnum() or ch == "_" for ch in code):
        errors.append("类型编码只能包含字母、数字和下划线。")
    elif db.execute("SELECT 1 FROM dict_type WHERE code = ?", (code,)).fetchone():
        errors.append("该类型编码已存在。")
    if errors:
        return fail("提交的信息有误。", 422, errors)

    now = now_str()
    db.execute(
        """INSERT INTO dict_type
             (code, name, description, is_system, sort_order, created_at, updated_at)
           VALUES (?, ?, ?, 0, ?, ?, ?)""",
        (code, name, (payload.get("description") or "").strip() or None,
         int(payload.get("sort_order") or 0), now, now),
    )
    db.commit()
    log_action("dict_type", "create", object_id=code,
               detail=f"新建字典类型 {name} ({code})")
    return ok({"code": code}, message=f"字典类型「{name}」已创建。")


@api_bp.put("/dictionaries/types/<code>")
@api_permission_required("dictionary:manage")
def update_type(code):
    db = get_db()
    type_row = db.execute(
        "SELECT * FROM dict_type WHERE code = ?", (code,)
    ).fetchone()
    if type_row is None:
        return fail("字典类型不存在。", 404)

    payload = body()
    name = (payload.get("name") or "").strip()
    if not name:
        return fail("类型名称不能为空。", 422)
    db.execute(
        """UPDATE dict_type SET name = ?, description = ?, sort_order = ?, updated_at = ?
           WHERE code = ?""",
        (name, (payload.get("description") or "").strip() or None,
         int(payload.get("sort_order") or 0), now_str(), code),
    )
    db.commit()
    log_action("dict_type", "update", object_id=code, detail=f"编辑字典类型 {code} → {name}")
    return ok({"code": code}, message=f"字典类型「{name}」已更新。")


@api_bp.delete("/dictionaries/types/<code>")
@api_permission_required("dictionary:manage")
def delete_type(code):
    db = get_db()
    type_row = db.execute(
        "SELECT * FROM dict_type WHERE code = ?", (code,)
    ).fetchone()
    if type_row is None:
        return fail("字典类型不存在。", 404)
    if type_row["is_system"]:
        return fail("系统内置字典类型不能删除。", 409)
    entry_count = db.execute(
        "SELECT COUNT(*) AS c FROM dict_entry WHERE type_code = ?", (code,)
    ).fetchone()["c"]
    if entry_count:
        return fail("请先删除该类型下的所有选项，再删除字典类型。", 409)

    db.execute("DELETE FROM dict_type WHERE code = ?", (code,))
    db.commit()
    log_action("dict_type", "delete", object_id=code, detail=f"删除字典类型 {code}")
    return ok({"message": f"字典类型「{type_row['name']}」已删除。"})


@api_bp.post("/dictionaries/entries")
@api_permission_required("dictionary:manage")
def create_entry():
    db = get_db()
    payload = body()
    code = (payload.get("type_code") or "").strip()
    value = (payload.get("value") or "").strip()
    label = (payload.get("label") or "").strip()
    errors = []
    from ..validators import validate_fields
    validate_fields(payload, errors=errors, labels={
        "label": "显示名称", "remark": "备注", "sort_order": "排序号",
    })
    if not code or not value or not label:
        errors.append("字典类型、选项值和显示名称均为必填项。")
    elif not db.execute("SELECT 1 FROM dict_type WHERE code = ?", (code,)).fetchone():
        errors.append("字典类型不存在。")
    elif db.execute(
        "SELECT 1 FROM dict_entry WHERE type_code = ? AND value = ?", (code, value)
    ).fetchone():
        errors.append("该选项值在此类型下已存在。")
    if errors:
        return fail("提交的信息有误。", 422, errors)

    now = now_str()
    cursor = db.execute(
        """INSERT INTO dict_entry
             (type_code, value, label, sort_order, is_active, is_default, remark,
              created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, 0, ?, ?, ?)""",
        (code, value, label, int(payload.get("sort_order") or 0),
         1 if payload.get("is_active", True) else 0,
         (payload.get("remark") or "").strip() or None, now, now),
    )
    db.commit()
    log_action("dict_entry", "create", detail=f"新建字典选项 {code}={value} ({label})")
    return ok({"id": cursor.lastrowid}, message=f"选项「{label}」已添加。")


@api_bp.put("/dictionaries/entries/<int:entry_id>")
@api_permission_required("dictionary:manage")
def update_entry(entry_id):
    db = get_db()
    entry = db.execute(
        "SELECT * FROM dict_entry WHERE id = ?", (entry_id,)
    ).fetchone()
    if entry is None:
        return fail("字典选项不存在。", 404)

    payload = body()
    label = (payload.get("label") or "").strip()
    if not label:
        return fail("显示名称不能为空。", 422)

    code = entry["type_code"]
    if payload.get("is_default"):
        db.execute("UPDATE dict_entry SET is_default = 0 WHERE type_code = ?", (code,))
    db.execute(
        """UPDATE dict_entry SET label = ?, sort_order = ?, is_active = ?,
                is_default = ?, remark = ?, updated_at = ? WHERE id = ?""",
        (label, int(payload.get("sort_order") or 0),
         1 if payload.get("is_active", True) else 0,
         1 if payload.get("is_default") else 0,
         (payload.get("remark") or "").strip() or None, now_str(), entry_id),
    )
    db.commit()
    log_action("dict_entry", "update", object_id=entry_id,
               detail=f"编辑字典选项 {code}={entry['value']} → {label}")
    return ok({"id": entry_id}, message=f"选项「{label}」已更新。")


@api_bp.post("/dictionaries/entries/<int:entry_id>/toggle")
@api_permission_required("dictionary:manage")
def toggle_entry(entry_id):
    db = get_db()
    entry = db.execute(
        "SELECT * FROM dict_entry WHERE id = ?", (entry_id,)
    ).fetchone()
    if entry is None:
        return fail("字典选项不存在。", 404)
    new_value = 0 if entry["is_active"] else 1
    db.execute(
        "UPDATE dict_entry SET is_active = ?, updated_at = ? WHERE id = ?",
        (new_value, now_str(), entry_id),
    )
    db.commit()
    log_action("dict_entry", "toggle", object_id=entry_id,
               detail=f"选项 {entry['type_code']}={entry['value']} 设为{'启用' if new_value else '停用'}")
    return ok({"is_active": bool(new_value)},
              message=f"选项「{entry['label']}」已{'启用' if new_value else '停用'}。")


@api_bp.delete("/dictionaries/entries/<int:entry_id>")
@api_permission_required("dictionary:manage")
def delete_entry(entry_id):
    db = get_db()
    entry = db.execute(
        "SELECT * FROM dict_entry WHERE id = ?", (entry_id,)
    ).fetchone()
    if entry is None:
        return fail("字典选项不存在。", 404)
    refs = _entry_references(db, entry)
    total = sum(refs.values())
    if total:
        return fail(
            f"选项「{entry['label']}」仍被 {total} 条记录使用，不能直接删除；"
            "如不再可选请将其停用。",
            409,
        )
    db.execute("DELETE FROM dict_entry WHERE id = ?", (entry_id,))
    db.commit()
    log_action("dict_entry", "delete", object_id=entry_id,
               detail=f"删除字典选项 {entry['type_code']}={entry['value']}")
    return ok({"message": f"选项「{entry['label']}」已删除。"})
