"""Contract file upload, download and version management."""
import os

from flask import current_app, request, send_file

from ..db import get_db
from ..files import _type_clause, save_contract_file
from ..permissions import can_manage_contract, can_view_contract
from ..utils import log_action, now_str
from ._helpers import (
    api_bp, api_login_required, body, fail, ok, resolve_user,
)


def _load(contract_id, file_id):
    db = get_db()
    row = db.execute(
        """SELECT * FROM contract_file
            WHERE id = ? AND contract_id = ? AND deleted_at IS NULL""",
        (file_id, contract_id),
    ).fetchone()
    return db, row


@api_bp.post("/contracts/<int:contract_id>/files")
@api_login_required
def upload_file(contract_id):
    db = get_db()
    user = resolve_user()
    contract = db.execute(
        "SELECT * FROM contract WHERE id = ?", (contract_id,)
    ).fetchone()
    if contract is None:
        return fail("合同不存在。", 404)
    if not can_view_contract(user, contract):
        return fail("你没有权限访问这份合同。", 403)
    if user["role"] not in ("admin", "legal") and not can_manage_contract(user, contract):
        return fail("你没有权限上传文件。", 403)
    if contract["status"] in ("archived", "terminated"):
        return fail("合同已归档或终止，文件为只读。", 409)

    category = (request.form.get("file_category") or "attachment").strip()
    if category not in ("draft", "attachment", "sealed_scan"):
        category = "attachment"
    file_type = (request.form.get("file_type") or "").strip() or None
    if category != "sealed_scan":
        file_type = None
    remark = (request.form.get("remark") or "").strip() or None

    file_id, error = save_contract_file(
        contract_id, request.files.get("file"), category, file_type, remark
    )
    if error:
        return fail(error, 422)
    return ok({"id": file_id}, message="文件已上传。")


@api_bp.get("/contracts/<int:contract_id>/files/<int:file_id>")
@api_login_required
def download_file(contract_id, file_id):
    db = get_db()
    user = resolve_user()
    contract = db.execute(
        "SELECT * FROM contract WHERE id = ?", (contract_id,)
    ).fetchone()
    if contract is None:
        return fail("合同不存在。", 404)
    if not can_view_contract(user, contract):
        return fail("你没有权限下载该文件。", 403)

    db, row = _load(contract_id, file_id)
    if row is None:
        return fail("文件不存在。", 404)
    absolute = os.path.join(current_app.config["UPLOAD_FOLDER"], row["stored_path"])
    if not os.path.isfile(absolute):
        return fail("文件已丢失，请联系管理员。", 404)
    log_action("file", "download", object_id=file_id, contract_id=contract_id,
               detail=f"下载文件：{row['original_name']}")
    return send_file(
        absolute,
        mimetype=row["mime_type"] or "application/octet-stream",
        as_attachment=True,
        download_name=row["original_name"],
    )


@api_bp.post("/contracts/<int:contract_id>/files/<int:file_id>/set-current")
@api_login_required
def set_current(contract_id, file_id):
    db = get_db()
    user = resolve_user()
    contract = db.execute(
        "SELECT status FROM contract WHERE id = ?", (contract_id,)
    ).fetchone()
    if contract is None:
        return fail("合同不存在。", 404)
    if contract["status"] in ("archived", "terminated"):
        return fail("合同已归档或终止，文件为只读。", 409)

    db, row = _load(contract_id, file_id)
    if row is None:
        return fail("文件不存在。", 404)
    if row["file_category"] != "sealed_scan":
        return fail("只有已盖章扫描件可以设为当前版本。", 409)
    if user["role"] not in ("admin", "legal") and row["uploaded_by"] != user["id"]:
        return fail("你没有权限修改该文件。", 403)

    type_sql, type_value = _type_clause(row["file_type"])
    db.execute(
        f"""UPDATE contract_file SET is_current = 0
             WHERE contract_id = ? AND file_category = 'sealed_scan'
               AND {type_sql} AND id != ?""",
        (contract_id, type_value, file_id),
    )
    db.execute("UPDATE contract_file SET is_current = 1 WHERE id = ?", (file_id,))
    db.commit()
    log_action("file", "set_current", object_id=file_id, contract_id=contract_id,
               detail=f"设为当前盖章件：{row['original_name']}")
    return ok({"message": "已设为当前版本。"})


@api_bp.delete("/contracts/<int:contract_id>/files/<int:file_id>")
@api_login_required
def delete_file(contract_id, file_id):
    db = get_db()
    user = resolve_user()
    db, row = _load(contract_id, file_id)
    if row is None:
        return fail("文件不存在。", 404)
    if user["role"] != "admin" and row["uploaded_by"] != user["id"]:
        return fail("你没有权限删除该文件。", 403)
    contract = db.execute(
        "SELECT status FROM contract WHERE id = ?", (contract_id,)
    ).fetchone()
    if contract and contract["status"] in ("archived", "terminated"):
        return fail("合同已归档或终止，文件为只读。", 409)

    was_current = row["is_current"]
    db.execute(
        "UPDATE contract_file SET deleted_at = ?, is_current = 0 WHERE id = ?",
        (now_str(), file_id),
    )
    db.commit()
    log_action("file", "delete", object_id=file_id, contract_id=contract_id,
               detail=f"逻辑删除文件：{row['original_name']}")
    message = ("文件已删除，该类型暂无当前盖章件。"
               if was_current and row["file_category"] == "sealed_scan"
               else "文件已删除。")
    return ok({"message": message})
