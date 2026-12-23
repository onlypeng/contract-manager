"""合同收付款计划的 JSON 接口。

读取沿用合同可见范围；写入沿用合同编辑权限，因此归档/终止的合同自动只读。
"""
from datetime import date

from ..db import get_db
from ..payments import (
    DIRECTION_LABELS,
    DIRECTIONS,
    EPSILON,
    can_manage_payments,
    decorate_payment,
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

MAX_AMOUNT = 1_000_000_000_000


def _clean_text(value, limit=120):
    if value is None:
        return None
    text = str(value).strip()[:limit]
    return text or None


def _as_text(value):
    """JSON clients may send numbers; the shared parsers expect strings."""
    return "" if value is None else str(value)


def _validate_payment(payload):
    """Return ``(values, errors)`` for a create/update payload."""
    from ..validators import validate_fields

    errors = []
    direction = _as_text(payload.get("direction") or "receivable").strip()
    if direction not in DIRECTIONS:
        errors.append("收付方向无效，应为应收或应付。")

    # amount / due_date have dedicated parsers below; other fields go through
    # the shared rule set so stage/method/note limits match the browser.
    validate_fields(
        {k: v for k, v in payload.items() if k not in ("amount", "due_date")},
        errors=errors,
        labels={"stage": "阶段", "method": "收付方式", "note": "备注"},
    )
    due_date = parse_form_date(_as_text(payload.get("due_date")), "计划日期", errors)

    raw_amount = _as_text(payload.get("amount"))
    if not raw_amount.strip():
        errors.append("请填写计划金额。")
    amount = parse_amount(
        raw_amount, errors, label="计划金额", positive=True, maximum=MAX_AMOUNT
    )

    values = {
        "direction": direction,
        "stage": _clean_text(payload.get("stage"), 60),
        "due_date": due_date,
        "amount": round(amount or 0, 2),
        "method": _clean_text(payload.get("method"), 40),
        "note": _clean_text(payload.get("note"), 200),
    }
    return values, errors


def _load_payment(payment_id):
    """Load one payment row plus its contract and enforce the write rule."""
    db = get_db()
    payment = db.execute(
        "SELECT * FROM contract_payment WHERE id = ?", (payment_id,)
    ).fetchone()
    if payment is None:
        return None, None, fail("收付款记录不存在。", 404)
    contract, error = load_contract(payment["contract_id"])
    if error:
        return None, None, error
    if not can_manage_payments(resolve_user(), contract):
        return None, None, fail("合同已归档/终止，或你没有维护收付款的权限。", 403)
    return payment, contract, None


# ---------------------------------------------------------------------------
# Read
# ---------------------------------------------------------------------------
@api_bp.get("/contracts/<int:contract_id>/payments")
@api_permission_required(*CONTRACT_READ_PERMS)
def list_contract_payments(contract_id):
    contract, error = load_contract(contract_id)
    if error:
        return error

    db = get_db()
    user = resolve_user()
    rows = db.execute(
        """SELECT p.*, u.display_name AS creator_name
             FROM contract_payment p
             LEFT JOIN user u ON u.id = p.created_by
            WHERE p.contract_id = ?
            ORDER BY p.direction, COALESCE(p.due_date, ''), p.id""",
        (contract_id,),
    ).fetchall()

    today = date.today().isoformat()
    items = [decorate_payment(row, today) for row in rows]

    return ok({
        "contract_id": contract_id,
        "items": items,
        "summary": summarize(items, today),
        "currency": contract["currency"] or "CNY",
        "directions": [
            {"value": value, "label": DIRECTION_LABELS[value]}
            for value in DIRECTIONS
        ],
        "permissions": {"can_edit_payments": can_manage_payments(user, contract)},
    })


# ---------------------------------------------------------------------------
# Create / update / delete
# ---------------------------------------------------------------------------
@api_bp.post("/contracts/<int:contract_id>/payments")
@api_permission_required("payment_manage")
def create_contract_payment(contract_id):
    contract, error = load_contract(contract_id)
    if error:
        return error

    user = resolve_user()
    if not can_manage_payments(user, contract):
        return fail("合同已归档/终止，或你没有维护收付款的权限。", 403)

    values, errors = _validate_payment(body())
    if errors:
        return fail("提交的信息有误，请检查。", 422, errors)

    db = get_db()
    now = now_str()
    cursor = db.execute(
        """INSERT INTO contract_payment
             (contract_id, direction, stage, due_date, amount, paid_amount,
              method, note, created_by, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?)""",
        (contract_id, values["direction"], values["stage"], values["due_date"],
         values["amount"], values["method"], values["note"], user["id"], now, now),
    )
    db.commit()
    payment_id = cursor.lastrowid
    log_action(
        "payment", "create", object_id=payment_id, contract_id=contract_id,
        detail=f"{DIRECTION_LABELS[values['direction']]}计划 {values['amount']:.2f}",
    )

    row = db.execute(
        "SELECT * FROM contract_payment WHERE id = ?", (payment_id,)
    ).fetchone()
    return ok({
        "message": "收付款计划已添加。",
        "payment": decorate_payment(row),
    })


@api_bp.put("/payments/<int:payment_id>")
@api_permission_required("payment_manage")
def update_contract_payment(payment_id):
    payment, contract, error = _load_payment(payment_id)
    if error:
        return error

    values, errors = _validate_payment(body())
    if errors:
        return fail("提交的信息有误，请检查。", 422, errors)

    db = get_db()
    db.execute(
        """UPDATE contract_payment
              SET direction = ?, stage = ?, due_date = ?, amount = ?,
                  method = ?, note = ?, updated_at = ?
            WHERE id = ?""",
        (values["direction"], values["stage"], values["due_date"],
         values["amount"], values["method"], values["note"], now_str(), payment_id),
    )
    db.commit()
    log_action(
        "payment", "update", object_id=payment_id,
        contract_id=contract["id"],
        detail=f"计划金额调整为 {values['amount']:.2f}",
    )

    row = db.execute(
        "SELECT * FROM contract_payment WHERE id = ?", (payment_id,)
    ).fetchone()
    return ok({
        "message": "收付款计划已更新。",
        "payment": decorate_payment(row),
    })


@api_bp.delete("/payments/<int:payment_id>")
@api_permission_required("payment_manage")
def delete_contract_payment(payment_id):
    payment, contract, error = _load_payment(payment_id)
    if error:
        return error

    db = get_db()
    db.execute("DELETE FROM contract_payment WHERE id = ?", (payment_id,))
    db.commit()
    log_action(
        "payment", "delete", object_id=payment_id,
        contract_id=contract["id"],
        detail=f"删除{DIRECTION_LABELS.get(payment['direction'], '')}计划",
    )
    return ok({"message": "收付款计划已删除。"})


# ---------------------------------------------------------------------------
# Settle / reset
# ---------------------------------------------------------------------------
@api_bp.post("/payments/<int:payment_id>/settle")
@api_permission_required("payment_manage")
def settle_contract_payment(payment_id):
    payment, contract, error = _load_payment(payment_id)
    if error:
        return error

    payload = body()
    errors = []
    raw_amount = _as_text(payload.get("amount"))
    if not raw_amount.strip():
        errors.append("请填写本次收付金额。")
    amount = parse_amount(raw_amount, errors, label="本次收付金额", positive=True)

    paid_date = parse_form_date(_as_text(payload.get("paid_date")), "收付日期", errors)
    paid_date = paid_date or date.today().isoformat()

    if errors:
        return fail("提交的信息有误，请检查。", 422, errors)

    plan_amount = float(payment["amount"] or 0)
    already_paid = float(payment["paid_amount"] or 0)
    remaining = round(plan_amount - already_paid, 2)
    if remaining <= EPSILON:
        return fail("该期计划已结清，无需再次登记。", 409)
    if amount > remaining + EPSILON:
        return fail(
            f"本次金额超过未收付余额 {remaining:.2f}，请调整后再提交。", 422
        )

    new_paid = round(already_paid + amount, 2)
    db = get_db()
    db.execute(
        """UPDATE contract_payment
              SET paid_amount = ?, paid_date = ?, updated_at = ?
            WHERE id = ?""",
        (new_paid, paid_date, now_str(), payment_id),
    )
    db.commit()
    log_action(
        "payment", "settle", object_id=payment_id,
        contract_id=contract["id"],
        detail=f"登记{DIRECTION_LABELS.get(payment['direction'], '')} {amount:.2f}",
    )

    row = db.execute(
        "SELECT * FROM contract_payment WHERE id = ?", (payment_id,)
    ).fetchone()
    return ok({
        "message": "收付记录已登记。",
        "payment": decorate_payment(row),
    })


@api_bp.post("/payments/<int:payment_id>/reset")
@api_permission_required("payment_manage")
def reset_contract_payment(payment_id):
    payment, contract, error = _load_payment(payment_id)
    if error:
        return error

    if float(payment["paid_amount"] or 0) <= 0:
        return fail("该期还没有收付记录。", 409)

    db = get_db()
    db.execute(
        """UPDATE contract_payment
              SET paid_amount = 0, paid_date = NULL, updated_at = ?
            WHERE id = ?""",
        (now_str(), payment_id),
    )
    db.commit()
    log_action(
        "payment", "reset", object_id=payment_id,
        contract_id=contract["id"],
        detail="清除该期收付记录",
    )

    row = db.execute(
        "SELECT * FROM contract_payment WHERE id = ?", (payment_id,)
    ).fetchone()
    return ok({
        "message": "该期的收付记录已清除。",
        "payment": decorate_payment(row),
    })
