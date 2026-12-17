"""System upgrade endpoints (admin upload of a release package)."""
from flask import request

from ..upgrader import (
    UpgradeError, apply_latest_release, apply_release_zip, check_for_update,
    mark_restart_ready, status_payload,
)
from ._helpers import (
    api_bp, api_permission_required, fail, ok, resolve_user,
)


@api_bp.get("/system/upgrade")
@api_permission_required("system_upgrade")
def get_upgrade_status():
    return ok(status_payload())


def _truthy(value):
    return str(value or "").strip().lower() in ("1", "true", "yes", "on")


@api_bp.get("/system/upgrade/check")
@api_permission_required("system_upgrade")
def check_upgrade():
    try:
        result = check_for_update()
    except UpgradeError as exc:
        return fail(exc.message, exc.status, exc.errors or None)
    return ok(result)


@api_bp.post("/system/upgrade/auto")
@api_permission_required("system_upgrade")
def auto_upgrade():
    user = resolve_user()
    payload = request.get_json(silent=True) or request.form or {}
    try:
        result = apply_latest_release(
            username=user["username"], force=_truthy(payload.get("force")),
            defer_restart=True,
        )
    except UpgradeError as exc:
        return fail(exc.message, exc.status, exc.errors or None)
    response = ok(
        result,
        message=(
            f"新版本 {result['version']} 已自动下载并通过 SHA-256 校验，"
            "数据库迁移完成，服务正在重启，请稍等数秒后刷新页面。"
        ),
    )
    if result.get("restarting"):
        # Do not let the supervisor kill gunicorn before this response reaches
        # the browser; otherwise a successful upgrade looks like a failure.
        response.call_on_close(mark_restart_ready)
    return response


@api_bp.post("/system/upgrade")
@api_permission_required("system_upgrade")
def upload_upgrade():
    user = resolve_user()
    upload = request.files.get("package")
    force = _truthy(request.form.get("force"))
    try:
        result = apply_release_zip(
            upload, force=force, username=user["username"], defer_restart=True
        )
    except UpgradeError as exc:
        return fail(exc.message, exc.status, exc.errors or None)
    response = ok(
        result,
        message=(
            f"升级包 {result['version']} 已部署"
            + ("，数据库迁移完成" if result.get("db_migrated") else "")
            + "，服务正在重启并加载新版本，请稍等数秒后刷新页面。"
        ),
    )
    if result.get("restarting"):
        response.call_on_close(mark_restart_ready)
    return response
