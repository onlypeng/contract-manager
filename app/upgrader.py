"""In-app background upgrade support.

The Docker image only ships the runtime (Python dependencies + LibreOffice and
fonts). Application code lives in immutable release directories under a
persistent volume:

    data/releases/<version>-<timestamp>/   # app/, web/dist, wsgi.py, config.py ...
    data/releases/.current                 # pointer file with the active release
    /app/current -> data/releases/<active> # symlink used as working dir

Admins upload a release zip built by ``scripts/build_release.py``. The zip is
validated, extracted into a new release directory, a database backup is taken
and the ``current`` symlink is switched atomically. A tiny supervisor process
(``deploy/supervisor.py`` inside the image) watches the restart request file
and restarts gunicorn on the new release, so no Docker image rebuild or
LibreOffice re-download is needed.
"""
import json
import os
import re
import shutil
import sqlite3
import tempfile
import time
import uuid
import zipfile

from flask import current_app

from .utils import log_action, now_str
from .version import APP_VERSION

REQUIRED_ENTRIES = ("app/__init__.py", "wsgi.py", "config.py", "web/dist/index.html")


class UpgradeError(Exception):
    def __init__(self, message, status=400, errors=None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.errors = errors or []


def _paths():
    cfg = current_app.config
    releases = (cfg.get("APP_RELEASES_DIR") or "").rstrip("/\\")
    link = cfg.get("APP_CURRENT_LINK") or ""
    restart = cfg.get("UPGRADE_RESTART_FILE") or ""
    state_dir = os.path.dirname(restart) if restart else (
        os.path.join(os.path.dirname(releases), "upgrade") if releases else ""
    )
    return cfg, releases, link, restart, state_dir


def upgrade_enabled():
    cfg, releases, link, restart, _state = _paths()
    return bool(cfg.get("APP_UPGRADE_ENABLED") and releases and link and restart)


def _read_pointer(releases):
    pointer = os.path.join(releases, ".current") if releases else ""
    if pointer and os.path.isfile(pointer):
        try:
            with open(pointer, encoding="utf-8") as handle:
                value = handle.read().strip()
            if value:
                return value
        except OSError:
            pass
    return ""


def _active_release_dir(releases, link):
    name = _read_pointer(releases)
    if name:
        candidate = os.path.join(releases, name)
        if os.path.isdir(candidate):
            return candidate
    if link and os.path.islink(link):
        try:
            return os.path.realpath(link)
        except OSError:
            return ""
    return ""


def history_path(state_dir):
    return os.path.join(state_dir, "history.json") if state_dir else ""


def read_history(limit=20):
    path = history_path(_paths()[4])
    if not path or not os.path.isfile(path):
        return []
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        return data[-limit:][::-1] if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _append_history(state_dir, entry):
    path = history_path(state_dir)
    os.makedirs(state_dir, exist_ok=True)
    data = []
    if os.path.isfile(path):
        try:
            with open(path, encoding="utf-8") as handle:
                loaded = json.load(handle)
            if isinstance(loaded, list):
                data = loaded
        except (OSError, ValueError):
            data = []
    data.append(entry)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(data[-50:], handle, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def status_payload():
    cfg, releases, link, restart, state_dir = _paths()
    enabled = upgrade_enabled()
    active_dir = _active_release_dir(releases, link) if releases else ""
    return {
        "enabled": enabled,
        "version": APP_VERSION,
        "release_dir": active_dir,
        "releases_dir": releases,
        "restart_file": restart,
        "runtime": {
            "max_package_mb": int(cfg.get("UPGRADE_PACKAGE_MAX_BYTES", 0) / (1024 * 1024)),
        },
        "history": read_history(),
        "instructions": {
            "build": "python scripts/build_release.py",
            "package": "dist/contract-manager-release-<version>.zip",
        },
    }


def _safe_name(name):
    cleaned = str(name or "").replace("\\", "/").strip("/")
    parts = []
    for part in cleaned.split("/"):
        if part in ("", "."):
            continue
        if part == ".." or ":" in part or part.startswith("/"):
            raise UpgradeError("升级包包含不安全的路径，已拒绝。", 422)
        parts.append(part)
    return "/".join(parts)


def _validate_and_extract(zip_path, dest_dir, max_files, max_bytes):
    try:
        archive = zipfile.ZipFile(zip_path)
    except zipfile.BadZipFile:
        raise UpgradeError("升级包不是有效的 ZIP 文件。", 422)
    with archive:
        infos = archive.infolist()
        if not infos:
            raise UpgradeError("升级包为空。", 422)
        if len(infos) > max_files:
            raise UpgradeError(f"升级包文件数量过多（上限 {max_files} 个）。", 422)
        total = 0
        files = {}
        for info in infos:
            raw = info.filename.replace("\\", "/")
            if not raw or raw.endswith("/"):
                continue
            name = _safe_name(raw)
            # Reject symlinks and other special entries.
            mode = (info.external_attr >> 16) & 0o170000
            if mode and mode not in (0o100000, 0o110000):
                raise UpgradeError(f"升级包包含不支持的条目类型：{raw}", 422)
            total += info.file_size
            if total > max_bytes:
                raise UpgradeError("升级包解压后体积过大，已拒绝。", 422)
            files[name] = info
            if name not in files:
                continue
        missing = [entry for entry in REQUIRED_ENTRIES if entry not in files]
        if missing:
            raise UpgradeError(
                "升级包缺少必要文件：" + "、".join(missing)
                + "。请使用 scripts/build_release.py 打包。",
                422,
            )
        os.makedirs(dest_dir, exist_ok=True)
        for name, info in files.items():
            target = os.path.join(dest_dir, *name.split("/"))
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with archive.open(info) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)
            # Preserve the executable bit for shell scripts when present.
            perm = (info.external_attr >> 16) & 0o777
            if perm & 0o111:
                try:
                    os.chmod(target, perm)
                except OSError:
                    pass
        version = "unknown"
        if "VERSION" in files:
            try:
                version = archive.read(files["VERSION"]).decode("utf-8").strip()
            except (KeyError, UnicodeDecodeError):
                version = "unknown"
    return version or "unknown"


def _compile_check(root):
    errors = []
    for base, dirs, names in os.walk(root):
        dirs[:] = [d for d in dirs if d not in ("__pycache__", "web", "data", "uploads")]
        for name in names:
            if not name.endswith(".py"):
                continue
            path = os.path.join(base, name)
            rel = os.path.relpath(path, root).replace("\\", "/")
            try:
                with open(path, encoding="utf-8") as handle:
                    compile(handle.read(), rel, "exec")
            except (SyntaxError, UnicodeDecodeError, OSError) as exc:
                errors.append(f"{rel}: {exc}")
    if errors:
        raise UpgradeError("升级包代码校验失败，未切换版本。", 422, errors[:20])


def _backup_database(state_dir, tag):
    db_path = current_app.config.get("DATABASE") or ""
    if not db_path or not os.path.isfile(db_path):
        return None
    backup_dir = os.path.join(state_dir, "backups")
    os.makedirs(backup_dir, exist_ok=True)
    backup_path = os.path.join(backup_dir, f"pre-upgrade-{tag}.db")
    source = sqlite3.connect(db_path)
    try:
        target = sqlite3.connect(backup_path)
        try:
            source.backup(target)
        finally:
            target.close()
    finally:
        source.close()
    return backup_path


def _switch_current(releases, link, release_name):
    target = os.path.join(releases, release_name)
    tmp_link = f"{link}.next"
    try:
        if os.path.lexists(tmp_link):
            os.unlink(tmp_link)
        os.symlink(target, tmp_link)
        os.replace(tmp_link, link)
    except OSError as exc:
        # Windows dev hosts usually lack the symlink privilege; the pointer
        # file still records the release. Production containers run Linux
        # where the atomic symlink swap above always succeeds.
        if os.name != "nt":
            raise UpgradeError(f"无法切换当前版本链接：{exc}", 500)
    pointer_tmp = os.path.join(releases, ".current.tmp")
    with open(pointer_tmp, "w", encoding="utf-8") as handle:
        handle.write(release_name)
    os.replace(pointer_tmp, os.path.join(releases, ".current"))


def apply_release_zip(file_storage, force=False, username=""):
    """Validate an uploaded release zip, deploy it and request a restart."""
    if not upgrade_enabled():
        raise UpgradeError(
            "当前部署未开启在线升级。生产环境请使用 docker-compose.prod.yml 启动"
            "（已启用 APP_UPGRADE_ENABLED=1 和内置 supervisor），或使用镜像内命令手动替换。",
            503,
        )
    if file_storage is None or not (file_storage.filename or "").strip():
        raise UpgradeError("请选择升级包（.zip）。", 422)
    if not file_storage.filename.lower().endswith(".zip"):
        raise UpgradeError("升级包必须是 .zip 文件。", 422)

    cfg, releases, link, restart, state_dir = _paths()
    max_bytes = int(cfg.get("UPGRADE_PACKAGE_MAX_BYTES", 80 * 1024 * 1024))
    max_files = int(cfg.get("UPGRADE_MAX_FILES", 4000))
    max_uncompressed = int(cfg.get("UPGRADE_MAX_UNCOMPRESSED_BYTES", 400 * 1024 * 1024))
    try:
        os.makedirs(releases, exist_ok=True)
        os.makedirs(state_dir, exist_ok=True)
    except OSError as exc:
        raise UpgradeError(f"升级目录不可写：{exc}", 500)

    stamp = time.strftime("%Y%m%d%H%M%S")
    incoming_dir = os.path.join(releases, f".incoming-{uuid.uuid4().hex[:8]}")
    upload_path = os.path.join(releases, f".upload-{uuid.uuid4().hex[:8]}.zip")
    size = 0
    try:
        with open(upload_path, "wb") as handle:
            while True:
                chunk = file_storage.stream.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > max_bytes:
                    raise UpgradeError(
                        f"升级包过大（上限 {max_bytes // (1024 * 1024)}MB）。", 413
                    )
                handle.write(chunk)
        if size == 0:
            raise UpgradeError("升级包为空。", 422)

        version = _validate_and_extract(upload_path, incoming_dir, max_files, max_uncompressed)
        from_version = APP_VERSION
        if version == from_version and not force:
            raise UpgradeError(
                f"升级包版本 {version} 与当前运行版本相同；如确认要重新部署，请勾选强制覆盖。",
                409,
            )
        _compile_check(incoming_dir)

        safe_version = re.sub(r"[^0-9A-Za-z._-]+", "-", version)[:40].strip(".-") or "release"
        release_name = f"{safe_version}-{stamp}"
        final_dir = os.path.join(releases, release_name)
        counter = 1
        while os.path.exists(final_dir):
            counter += 1
            release_name = f"{safe_version}-{stamp}-{counter}"
            final_dir = os.path.join(releases, release_name)
        os.replace(incoming_dir, final_dir)

        backup_path = _backup_database(state_dir, stamp)
        _switch_current(releases, link, release_name)

        restart_payload = {
            "version": version,
            "release": release_name,
            "requested_at": now_str(),
            "by": username,
        }
        tmp_restart = restart + ".tmp"
        with open(tmp_restart, "w", encoding="utf-8") as handle:
            json.dump(restart_payload, handle, ensure_ascii=False)
        os.replace(tmp_restart, restart)

        entry = {
            "version": version,
            "from_version": from_version,
            "release": release_name,
            "applied_at": now_str(),
            "applied_by": username or "",
            "backup": backup_path or "",
        }
        _append_history(state_dir, entry)
        log_action(
            "system", "upgrade", detail=f"在线升级 {from_version} → {version}（{release_name}）"
        )
        return {
            "version": version,
            "from_version": from_version,
            "release": release_name,
            "release_dir": final_dir,
            "backup": backup_path or "",
            "restarting": True,
        }
    except UpgradeError:
        shutil.rmtree(incoming_dir, ignore_errors=True)
        raise
    except Exception as exc:  # pragma: no cover - defensive
        shutil.rmtree(incoming_dir, ignore_errors=True)
        current_app.logger.exception("upgrade failed")
        raise UpgradeError(f"升级失败：{exc}", 500)
    finally:
        try:
            os.remove(upload_path)
        except OSError:
            pass
