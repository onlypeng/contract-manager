"""System upgrade endpoints (admin upload of a release package)."""
from flask import request

from ..upgrader import UpgradeError, apply_release_zip, status_payload
from ._helpers import (
    api_bp, api_permission_required, fail, ok, resolve_user,
)


@api_bp.get("/system/upgrade")
@api_permission_required("system_upgrade")
def get_upgrade_status():
    return ok(status_payload())


@api_bp.post("/system/upgrade")
@api_permission_required("system_upgrade")
def upload_upgrade():
    user = resolve_user()
    upload = request.files.get("package")
    force = str(request.form.get("force") or "").strip().lower() in ("1", "true", "yes", "on")
    try:
        result = apply_release_zip(upload, force=force, username=user["username"])
    except UpgradeError as exc:
        return fail(exc.message, exc.status, exc.errors or None)
    return ok(
        result,
        message=(
            f"升级包 {result['version']} 已部署，服务正在重启并加载新版本，"
            "请稍等数秒后刷新页面。"
        ),
    )
