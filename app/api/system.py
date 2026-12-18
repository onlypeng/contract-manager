"""System upgrade endpoints: status, settings, progress, async upgrade/restore."""
from flask import request

from ..upgrader import (
    UpgradeError,
    latest_job,
    read_upgrade_settings,
    save_upgrade_settings,
    start_auto_upgrade,
    start_restore_upgrade,
    start_upload_upgrade,
    status_payload,
    check_for_update,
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


@api_bp.put("/system/upgrade/settings")
@api_permission_required("system_upgrade")
def update_upgrade_settings():
    payload = request.get_json(silent=True) or request.form or {}
    try:
        settings = save_upgrade_settings(payload)
    except UpgradeError as exc:
        return fail(exc.message, exc.status, exc.errors or None)
    from ..utils import log_action

    log_action(
        "system", "upgrade_settings",
        detail=(
            "更新在线升级网络设置："
            f"代理={settings.get('proxy') or '未设置'}，"
            f"GitHub 代理={settings.get('github_proxy') or '未设置'}"
        ),
    )
    return ok({"settings": settings}, message="在线升级网络设置已保存。")


@api_bp.get("/system/upgrade/progress")
@api_permission_required("system_upgrade")
def upgrade_progress():
    return ok({"job": latest_job()})


@api_bp.post("/system/upgrade/auto")
@api_permission_required("system_upgrade")
def auto_upgrade():
    user = resolve_user()
    payload = request.get_json(silent=True) or request.form or {}
    try:
        job = start_auto_upgrade(
            username=user["username"], force=_truthy(payload.get("force")),
        )
    except UpgradeError as exc:
        return fail(exc.message, exc.status, exc.errors or None)
    return ok(
        {"job": job},
        message="已开始自动升级，正在后台下载并校验升级包，请留意升级进度。",
    )


@api_bp.post("/system/upgrade")
@api_permission_required("system_upgrade")
def upload_upgrade():
    user = resolve_user()
    upload = request.files.get("package")
    force = _truthy(request.form.get("force"))
    try:
        job = start_upload_upgrade(
            upload, force=force, username=user["username"],
        )
    except UpgradeError as exc:
        return fail(exc.message, exc.status, exc.errors or None)
    return ok(
        {"job": job},
        message="升级包已上传，正在后台部署并迁移数据库，请留意升级进度。",
    )


@api_bp.post("/system/upgrade/restore")
@api_permission_required("system_upgrade")
def restore_upgrade():
    user = resolve_user()
    payload = request.get_json(silent=True) or request.form or {}
    release = payload.get("release") or ""
    try:
        job = start_restore_upgrade(release, username=user["username"])
    except UpgradeError as exc:
        return fail(exc.message, exc.status, exc.errors or None)
    return ok(
        {"job": job},
        message="已开始还原历史版本，请留意还原进度。",
    )
