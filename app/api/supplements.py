"""合同补充协议的 JSON 接口。

补充协议记录签约后的变更（金额增减、到期日调整），可选择"应用"回主合同。
应用是一次性、幂等操作：applied_at 一旦写入即锁定关键字段与删除，避免账实不符。
盖章件复用 contract_file 的 supplement 类别，下载走既有 files 端点。
"""
from flask import request

from ..db import get_db
from ..files import save_contract_file
from ..supplements import (
    STATUSES,
    STATUS_LABELS,
    SUPP_TYPES,
    TYPE_LABELS,
    can_manage_supplements,
    decorate_supplement,
    summarize,
)
from ..permission_catalog import CONTRACT_READ_PERMS
from ..utils import log_action, now_str, parse_amount, parse_form_date
from ._helpers import (
    api_bp,
    api_permission_required,
    body,
    fail,
    load_contract,
    ok,
    resolve_user,
)

MAX_ABS_DELTA = 1_000_000_000_000


def _clean_text(value, limit=120):
    if value is None:
        return None
    text = str(value).strip()[:limit]
    return text or None


def _as_text(value):
    return "" if value is None else str(value)


def _parse_delta(value, errors):
    """金额变动可为负；复用统一严格金额解析（最多两位小数）。"""
    raw = _as_text(value).strip()
    if not raw:
        return 0.0
    return parse_amount(
        raw, errors, label="金额变动", allow_negative=True,
        maximum=MAX_ABS_DELTA,
    )


def _validate(payload):
    """Return ``(values, errors)`` for a create/update payload."""
    from ..validators import validate_fields

    errors = []
    # Dates and amount_delta have dedicated parsers; the remaining fields
    # (number / title / reason / note) use the shared format + length rules.
    parsed_fields = {"amount_delta", "signed_date", "effective_date", "new_end_date"}
    validate_fields(
        {k: v for k, v in payload.items() if k not in parsed_fields},
        errors=errors,
        labels={"supplement_no": "补充协议编号", "title": "补充协议名称",
                "reason": "变更原因", "note": "备注"},
    )
    supplement_no = _clean_text(payload.get("supplement_no"), 60)
    if not supplement_no:
        errors.append("请填写补充协议编号。")
    title = _clean_text(payload.get("title"), 200)
    if not title:
        errors.append("请填写补充协议名称。")

    supp_type = _as_text(payload.get("supp_type") or "other").strip()
    if supp_type not in SUPP_TYPES:
        errors.append("变更类型无效。")

    status = _as_text(payload.get("status") or "effective").strip()
    if status not in STATUSES:
        errors.append("状态无效。")

    signed_date = parse_form_date(_as_text(payload.get("signed_date")), "签署日期", errors)
    effective_date = parse_form_date(
        _as_text(payload.get("effective_date")), "生效日期", errors
    )
    new_end_date = parse_form_date(_as_text(payload.get("new_end_date")), "变更后到期日", errors)
    if effective_date and new_end_date and new_end_date < effective_date:
        errors.append("变更后到期日不能早于生效日期。")

    delta = _parse_delta(payload.get("amount_delta"), errors)

    return {
        "supplement_no": supplement_no,
        "title": title,
        "supp_type": supp_type,
        "status": status,
        "signed_date": signed_date,
        "effective_date": effective_date,
        "new_end_date": new_end_date,
        "amount_delta": delta or 0,
        "reason": _clean_text(payload.get("reason"), 500),
        "note": _clean_text(payload.get("note"), 500),
    }, errors


def _attachment_query(alias="s"):
    """标量子查询：取某补充协议当前有效的盖章件 id / 名称。"""
    return (
        "(SELECT f.id FROM contract_file f WHERE f.contract_id = s.contract_id "
        "AND f.file_category = 'supplement' AND f.file_type = CAST(s.id AS TEXT) "
        "AND f.is_current = 1 AND f.deleted_at IS NULL ORDER BY f.id DESC LIMIT 1)"
    )


def _list_rows(db, contract_id):
    return db.execute(
        f"""SELECT s.*, u.display_name AS creator_name,
                   {_attachment_query()} AS attachment_id,
                   (SELECT f.original_name FROM contract_file f
                      WHERE f.contract_id = s.contract_id
                        AND f.file_category = 'supplement'
                        AND f.file_type = CAST(s.id AS TEXT)
                        AND f.is_current = 1 AND f.deleted_at IS NULL
                      ORDER BY f.id DESC LIMIT 1) AS attachment_name
              FROM contract_supplement s
              LEFT JOIN user u ON u.id = s.created_by
             WHERE s.contract_id = ?
             ORDER BY COALESCE(s.effective_date, s.signed_date, s.created_at) DESC, s.id DESC""",
        (contract_id,),
    ).fetchall()


def _decorate(row):
    keys = row.keys()
    attachment = None
    if "attachment_id" in keys and row["attachment_id"]:
        attachment = {"id": row["attachment_id"], "original_name": row["attachment_name"]}
    return decorate_supplement(row, attachment)


# ---------------------------------------------------------------------------
# Read
# ---------------------------------------------------------------------------
@api_bp.get("/contracts/<int:contract_id>/supplements")
@api_permission_required(*CONTRACT_READ_PERMS)
def list_supplements(contract_id):
    contract, error = load_contract(contract_id)
    if error:
        return error

    db = get_db()
    user = resolve_user()
    items = [_decorate(row) for row in _list_rows(db, contract_id)]
    return ok({
        "contract_id": contract_id,
        "items": items,
        "summary": summarize(items, contract),
        "currency": contract["currency"] or "CNY",
        "types": [{"value": v, "label": TYPE_LABELS[v]} for v in SUPP_TYPES],
        "statuses": [{"value": v, "label": STATUS_LABELS[v]} for v in STATUSES],
        "permissions": {"can_edit": can_manage_supplements(user, contract)},
    })


# ---------------------------------------------------------------------------
# Create / update / delete
# ---------------------------------------------------------------------------
@api_bp.post("/contracts/<int:contract_id>/supplements")
@api_permission_required("supplement:manage")
def create_supplement(contract_id):
    contract, error = load_contract(contract_id)
    if error:
        return error
    user = resolve_user()
    if not can_manage_supplements(user, contract):
        return fail("合同已归档/终止，或你没有维护补充协议的权限。", 403)

    values, errors = _validate(body())
    if errors:
        return fail("提交的信息有误，请检查。", 422, errors)

    db = get_db()
    now = now_str()
    cursor = db.execute(
        """INSERT INTO contract_supplement
             (contract_id, supplement_no, title, supp_type, signed_date,
              effective_date, amount_delta, new_end_date, reason, note, status,
              created_by, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (contract_id, values["supplement_no"], values["title"], values["supp_type"],
         values["signed_date"], values["effective_date"], values["amount_delta"],
         values["new_end_date"], values["reason"], values["note"], values["status"],
         user["id"], now, now),
    )
    db.commit()
    supplement_id = cursor.lastrowid
    log_action(
        "supplement", "create", object_id=supplement_id, contract_id=contract_id,
        detail=f"{values['supplement_no']} {values['title']}",
    )
    row = db.execute(
        "SELECT * FROM contract_supplement WHERE id = ?", (supplement_id,)
    ).fetchone()
    return ok({"message": "补充协议已添加。", "supplement": _decorate(row)})


@api_bp.put("/supplements/<int:supplement_id>")
@api_permission_required("supplement:manage")
def update_supplement(supplement_id):
    db = get_db()
    row = db.execute(
        "SELECT * FROM contract_supplement WHERE id = ?", (supplement_id,)
    ).fetchone()
    if row is None:
        return fail("补充协议不存在。", 404)
    contract, error = load_contract(row["contract_id"])
    if error:
        return error
    if not can_manage_supplements(resolve_user(), contract):
        return fail("你没有维护补充协议的权限。", 403)
    if row["applied_at"]:
        return fail("该补充协议已应用到主合同，关键字段不可再修改。", 409)

    values, errors = _validate(body())
    if errors:
        return fail("提交的信息有误，请检查。", 422, errors)

    db.execute(
        """UPDATE contract_supplement
              SET supplement_no = ?, title = ?, supp_type = ?, signed_date = ?,
                  effective_date = ?, amount_delta = ?, new_end_date = ?,
                  reason = ?, note = ?, status = ?, updated_at = ?
            WHERE id = ?""",
        (values["supplement_no"], values["title"], values["supp_type"],
         values["signed_date"], values["effective_date"], values["amount_delta"],
         values["new_end_date"], values["reason"], values["note"], values["status"],
         now_str(), supplement_id),
    )
    db.commit()
    log_action(
        "supplement", "update", object_id=supplement_id,
        contract_id=contract["id"], detail=f"更新补充协议 {values['supplement_no']}",
    )
    updated = db.execute(
        "SELECT * FROM contract_supplement WHERE id = ?", (supplement_id,)
    ).fetchone()
    return ok({"message": "补充协议已更新。", "supplement": _decorate(updated)})


@api_bp.delete("/supplements/<int:supplement_id>")
@api_permission_required("supplement:manage")
def delete_supplement(supplement_id):
    db = get_db()
    row = db.execute(
        "SELECT * FROM contract_supplement WHERE id = ?", (supplement_id,)
    ).fetchone()
    if row is None:
        return fail("补充协议不存在。", 404)
    contract, error = load_contract(row["contract_id"])
    if error:
        return error
    if not can_manage_supplements(resolve_user(), contract):
        return fail("你没有维护补充协议的权限。", 403)
    if row["applied_at"]:
        return fail("该补充协议已应用到主合同，为避免账实不符不可删除。", 409)

    db.execute("DELETE FROM contract_supplement WHERE id = ?", (supplement_id,))
    db.commit()
    log_action(
        "supplement", "delete", object_id=supplement_id,
        contract_id=contract["id"], detail=f"删除补充协议 {row['supplement_no']}",
    )
    return ok({"message": "补充协议已删除。"})


# ---------------------------------------------------------------------------
# Apply changes back to the master contract (idempotent)
# ---------------------------------------------------------------------------
@api_bp.post("/supplements/<int:supplement_id>/apply")
@api_permission_required("supplement:manage")
def apply_supplement(supplement_id):
    db = get_db()
    row = db.execute(
        "SELECT * FROM contract_supplement WHERE id = ?", (supplement_id,)
    ).fetchone()
    if row is None:
        return fail("补充协议不存在。", 404)
    contract, error = load_contract(row["contract_id"])
    if error:
        return error
    user = resolve_user()
    if not can_manage_supplements(user, contract):
        return fail("你没有应用补充协议的权限。", 403)
    if row["status"] != "effective":
        return fail("草拟中的补充协议不能应用，请先标记为已生效。", 409)
    if row["applied_at"]:
        return fail("该补充协议已应用过，不可重复应用。", 409)

    delta = float(row["amount_delta"] or 0)
    new_end = (row["new_end_date"] or "").strip()
    if abs(delta) < 0.005 and not new_end:
        return fail("该补充协议没有可应用的金额变动或到期日变更。", 409)

    new_amount = round(float(contract["amount"] or 0) + delta, 2)
    if abs(delta) >= 0.005 and new_amount < 0:
        return fail("应用后合同金额将小于 0，请核对金额变动。", 422)

    now = now_str()
    # 条件更新保证并发/重复点击只有一次真正生效。
    claim = db.execute(
        """UPDATE contract_supplement
              SET applied_at = ?, applied_by = ?, updated_at = ?
            WHERE id = ? AND applied_at IS NULL""",
        (now, user["id"], now, supplement_id),
    )
    if claim.rowcount != 1:
        return fail("该补充协议已被应用，请刷新后重试。", 409)

    set_clauses = ["updated_at = ?"]
    params = [now]
    if abs(delta) >= 0.005:
        set_clauses.insert(0, "amount = ?")
        params.insert(0, new_amount)
    if new_end:
        set_clauses.insert(0, "end_date = ?")
        params.insert(0, new_end)
    params.append(contract["id"])
    db.execute(f"UPDATE contract SET {', '.join(set_clauses)} WHERE id = ?", params)
    db.commit()
    log_action(
        "supplement", "apply", object_id=supplement_id, contract_id=contract["id"],
        detail=(f"应用 {row['supplement_no']}：金额变动 {delta:+.2f}"
                + (f"，到期日变更为 {new_end}" if new_end else "")),
    )
    updated = db.execute(
        "SELECT * FROM contract_supplement WHERE id = ?", (supplement_id,)
    ).fetchone()
    return ok({"message": "补充协议已应用到主合同。", "supplement": _decorate(updated)})


# ---------------------------------------------------------------------------
# Attachment (sealed scan) — reuses contract_file storage
# ---------------------------------------------------------------------------
@api_bp.post("/contracts/<int:contract_id>/supplements/<int:supplement_id>/attachment")
@api_permission_required("supplement:manage")
def upload_supplement_attachment(contract_id, supplement_id):
    contract, error = load_contract(contract_id)
    if error:
        return error
    if not can_manage_supplements(resolve_user(), contract):
        return fail("你没有上传补充协议附件的权限。", 403)

    db = get_db()
    row = db.execute(
        "SELECT 1 FROM contract_supplement WHERE id = ? AND contract_id = ?",
        (supplement_id, contract_id),
    ).fetchone()
    if row is None:
        return fail("补充协议不存在。", 404)

    file_id, error = save_contract_file(
        contract_id,
        request.files.get("file"),
        "supplement",
        str(supplement_id),
    )
    if error:
        return fail(error, 422)
    log_action(
        "supplement", "upload_attachment", object_id=supplement_id,
        contract_id=contract_id, detail=f"上传补充协议盖章件 file#{file_id}",
    )
    return ok({"message": "附件已上传。", "file_id": file_id})
