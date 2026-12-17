"""In-app background upgrade support (manual upload + automatic update feed).

The Docker image only ships the runtime (Python dependencies + LibreOffice and
fonts). Application code lives in immutable release directories under a
persistent volume:

    data/releases/<version>-<timestamp>/   # app/, web/dist, wsgi.py, config.py ...
    data/releases/.current                 # pointer file with the active release
    /app/current -> data/releases/<active> # symlink used as working dir

Two upgrade paths are supported:

* Manual upload of a release zip built by ``scripts/build_release.py``.
* Automatic update: read the configured release feed (GitHub Releases API by
  default, or a custom manifest JSON), download the package, verify its
  SHA-256, back up the database, apply migrations (preflighted on a DB copy,
  then applied to the live DB using the new release's own code), switch the
  release symlink and ask the supervisor to restart gunicorn.

A tiny supervisor process (``deploy/supervisor.py`` inside the image) watches
the restart request file and restarts gunicorn on the new release, so no
Docker image rebuild or LibreOffice re-download is needed.
"""
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid
import zipfile

from flask import current_app

from .utils import log_action, now_str
from .version import APP_VERSION

REQUIRED_ENTRIES = ("app/__init__.py", "wsgi.py", "config.py", "web/dist/index.html")
DEFAULT_FEED_URL = (
    "https://api.github.com/repos/onlypeng/contract-manager/releases/latest"
)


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


def mark_restart_ready():
    """Allow the supervisor to restart after the HTTP response was flushed.

    HTTP-triggered upgrades defer the restart with ``ready: false`` so the
    worker is not killed while it is still sending the success response.
    """
    _cfg, _releases, _link, restart, _state = _paths()
    if not restart or not os.path.isfile(restart):
        return
    try:
        with open(restart, encoding="utf-8") as handle:
            payload = json.load(handle)
        if not isinstance(payload, dict) or payload.get("ready") is True:
            return
        payload["ready"] = True
        payload["ready_at"] = now_str()
        tmp = f"{restart}.tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False)
        os.replace(tmp, restart)
    except (OSError, ValueError):
        # Best effort: legacy supervisors treat a file without "ready" as
        # immediately actionable, so a failed rewrite still restarts.
        pass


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
    cfg, releases, link, restart, _state_dir = _paths()
    enabled = upgrade_enabled()
    active_dir = _active_release_dir(releases, link) if releases else ""
    feed = (cfg.get("UPDATE_FEED_URL") or DEFAULT_FEED_URL).strip()
    return {
        "enabled": enabled,
        "version": APP_VERSION,
        "release_dir": active_dir,
        "releases_dir": releases,
        "restart_file": restart,
        "runtime": {
            "max_package_mb": int(cfg.get("UPGRADE_PACKAGE_MAX_BYTES", 0) / (1024 * 1024)),
        },
        "update": {
            "feed_url": feed,
            "github_token_set": bool((cfg.get("UPDATE_GITHUB_TOKEN") or "").strip()),
            "auto_upgrade": bool(cfg.get("UPDATE_AUTO_UPGRADE")),
            "auto_check_interval_min": int(cfg.get("UPDATE_AUTO_CHECK_INTERVAL_MIN", 60)),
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


def _copy_database(source_path, dest_path):
    source = sqlite3.connect(source_path)
    try:
        target = sqlite3.connect(dest_path)
        try:
            source.backup(target)
        finally:
            target.close()
    finally:
        source.close()


def _backup_database(state_dir, tag):
    db_path = current_app.config.get("DATABASE") or ""
    if not db_path or not os.path.isfile(db_path):
        return None
    backup_dir = os.path.join(state_dir, "backups")
    os.makedirs(backup_dir, exist_ok=True)
    backup_path = os.path.join(backup_dir, f"pre-upgrade-{tag}.db")
    _copy_database(db_path, backup_path)
    return backup_path


def _restore_database(backup_path, db_path):
    if backup_path and os.path.isfile(backup_path):
        _copy_database(backup_path, db_path)


def _run_migration(release_dir, db_path, upload_dir, timeout=180):
    """Apply the database schema/data migrations of ``release_dir``.

    Runs in a subprocess using the new release's own code, so future releases
    that add tables/columns/data migrations are applied automatically during
    an upgrade without importing new code into the running process.
    """
    script = (
        "import sys\n"
        "from flask import Flask\n"
        "from config import Config\n"
        "app = Flask('cm-migration')\n"
        "app.config.from_object(Config)\n"
        "app.config['DATABASE'] = sys.argv[1]\n"
        "app.config['UPLOAD_FOLDER'] = sys.argv[2]\n"
        "from app.db import init_db\n"
        "init_db(app)\n"
    )
    env = os.environ.copy()
    env["PYTHONPATH"] = release_dir
    env["SCHEDULER_ENABLED"] = "0"
    try:
        proc = subprocess.run(
            [sys.executable, "-c", script, db_path, upload_dir],
            cwd=release_dir, env=env, capture_output=True, text=True, timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError("数据库迁移超时")
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        raise RuntimeError(detail[-1200:] or f"迁移进程退出码 {proc.returncode}")


def _preflight_migration(release_dir, db_path, upload_dir):
    """Run the new release's migrations against a copy of the live database."""
    if not db_path or not os.path.isfile(db_path):
        return
    temp_dir = tempfile.mkdtemp(prefix="cm-migrate-check-")
    try:
        copy_path = os.path.join(temp_dir, "app.db")
        copy_upload = os.path.join(temp_dir, "uploads")
        os.makedirs(copy_upload, exist_ok=True)
        _copy_database(db_path, copy_path)
        try:
            _run_migration(release_dir, copy_path, copy_upload)
        except Exception as exc:
            raise UpgradeError(
                "数据库迁移预检失败，未切换版本。", 422, [str(exc)[:1000]]
            )
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


def _switch_current(releases, link, release_name):
    previous = _read_pointer(releases)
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
    return previous


def _restore_current(releases, link, release_name):
    if not release_name:
        return
    target = os.path.join(releases, release_name)
    if not os.path.isdir(target):
        return
    tmp_link = f"{link}.next"
    try:
        if os.path.lexists(tmp_link):
            os.unlink(tmp_link)
        os.symlink(target, tmp_link)
        os.replace(tmp_link, link)
    except OSError:
        pass
    pointer_tmp = os.path.join(releases, ".current.tmp")
    with open(pointer_tmp, "w", encoding="utf-8") as handle:
        handle.write(release_name)
    os.replace(pointer_tmp, os.path.join(releases, ".current"))


def _apply_package_file(path, force=False, username="", expected_version=None,
                        source="upload", source_url="", sha256="",
                        defer_restart=False):
    cfg, releases, link, restart, state_dir = _paths()
    max_files = int(cfg.get("UPGRADE_MAX_FILES", 4000))
    max_uncompressed = int(cfg.get("UPGRADE_MAX_UNCOMPRESSED_BYTES", 400 * 1024 * 1024))
    try:
        os.makedirs(releases, exist_ok=True)
        os.makedirs(state_dir, exist_ok=True)
    except OSError as exc:
        raise UpgradeError(f"升级目录不可写：{exc}", 500)

    stamp = time.strftime("%Y%m%d%H%M%S")
    incoming_dir = os.path.join(releases, f".incoming-{uuid.uuid4().hex[:8]}")
    final_dir = ""
    activated = False
    try:
        version = _validate_and_extract(path, incoming_dir, max_files, max_uncompressed)
        from_version = APP_VERSION
        if expected_version and version.lstrip("vV") != str(expected_version).lstrip("vV"):
            raise UpgradeError(
                f"升级包版本 {version} 与发布信息中的版本 {expected_version} 不一致，已拒绝。",
                422,
            )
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
        incoming_dir = ""

        db_path = cfg.get("DATABASE") or ""
        upload_dir = cfg.get("UPLOAD_FOLDER") or ""
        has_db = bool(db_path and os.path.isfile(db_path))
        backup_path = _backup_database(state_dir, stamp)
        if has_db:
            # 1) dry-run migrations on a DB copy before touching the live data
            _preflight_migration(final_dir, db_path, upload_dir)

        previous = _switch_current(releases, link, release_name)
        activated = True
        db_migrated = False
        if has_db:
            # 2) apply the new release's migrations to the live DB now so the
            #    data/schema is in sync before gunicorn restarts.
            try:
                _run_migration(final_dir, db_path, upload_dir)
                db_migrated = True
            except Exception as exc:
                try:
                    _restore_database(backup_path, db_path)
                    _restore_current(releases, link, previous)
                except Exception:
                    current_app.logger.exception("upgrade rollback failed")
                raise UpgradeError(
                    "数据库迁移失败，已回滚到原版本并恢复数据库备份。",
                    500, [str(exc)[:1000]],
                )

        restart_payload = {
            "version": version,
            "release": release_name,
            "requested_at": now_str(),
            "by": username,
            # HTTP upgrades flip this to true only after the response closes.
            "ready": not defer_restart,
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
            "source": source,
            "sha256": sha256 or "",
            "db_migrated": db_migrated,
        }
        _append_history(state_dir, entry)
        log_action(
            "system", "upgrade",
            detail=(
                f"在线升级 {from_version} → {version}（{release_name}，"
                f"{'自动' if source == 'auto' else '手动'}，"
                f"{'已迁移数据库' if db_migrated else '无数据库变更'}）"
            ),
        )
        return {
            "version": version,
            "from_version": from_version,
            "release": release_name,
            "release_dir": final_dir,
            "backup": backup_path or "",
            "db_migrated": db_migrated,
            "source": source,
            "sha256": sha256 or "",
            "restarting": True,
        }
    except UpgradeError:
        if incoming_dir:
            shutil.rmtree(incoming_dir, ignore_errors=True)
        if final_dir and not activated:
            shutil.rmtree(final_dir, ignore_errors=True)
        raise
    except Exception as exc:  # pragma: no cover - defensive
        if incoming_dir:
            shutil.rmtree(incoming_dir, ignore_errors=True)
        if final_dir and not activated:
            shutil.rmtree(final_dir, ignore_errors=True)
        current_app.logger.exception("upgrade failed")
        raise UpgradeError(f"升级失败：{exc}", 500)


def apply_release_zip(file_storage, force=False, username="", source="upload",
                      defer_restart=False):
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

    cfg, releases, _link, _restart, _state = _paths()
    max_bytes = int(cfg.get("UPGRADE_PACKAGE_MAX_BYTES", 80 * 1024 * 1024))
    try:
        os.makedirs(releases, exist_ok=True)
    except OSError as exc:
        raise UpgradeError(f"升级目录不可写：{exc}", 500)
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
        return _apply_package_file(
            upload_path, force=force, username=username, source=source,
            defer_restart=defer_restart,
        )
    finally:
        try:
            os.remove(upload_path)
        except OSError:
            pass


# ---------------------------------------------------------------------------
# Automatic update detection / download / verification / installation
# ---------------------------------------------------------------------------
def parse_version(value):
    numbers = re.findall(r"\d+", str(value or ""))
    return tuple(int(part) for part in numbers) if numbers else (0,)


def is_newer_version(latest, current):
    latest_parts = parse_version(latest)
    current_parts = parse_version(current)
    width = max(len(latest_parts), len(current_parts))
    latest_parts = latest_parts + (0,) * (width - len(latest_parts))
    current_parts = current_parts + (0,) * (width - len(current_parts))
    return latest_parts > current_parts


def _request_headers(token):
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": f"contract-manager-updater/{APP_VERSION}",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _fetch_bytes(url, token="", timeout=15, max_bytes=1024 * 1024):
    request = urllib.request.Request(url, headers=_request_headers(token))
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read(max_bytes + 1)
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403, 404):
            raise UpgradeError(
                f"无法读取版本发布信息（HTTP {exc.code}）。若仓库为私有，请在 .env 中配置"
                "具有 Releases 只读权限的 UPDATE_GITHUB_TOKEN。",
                502,
            )
        raise UpgradeError(f"读取版本发布信息失败（HTTP {exc.code}）。", 502)
    except urllib.error.URLError as exc:
        raise UpgradeError(f"无法连接更新源：{exc.reason}", 502)


def fetch_latest_release():
    """Read the configured release feed and return normalized metadata."""
    cfg = current_app.config
    feed_url = (cfg.get("UPDATE_FEED_URL") or DEFAULT_FEED_URL).strip()
    token = (cfg.get("UPDATE_GITHUB_TOKEN") or "").strip()
    timeout = int(cfg.get("UPDATE_CHECK_TIMEOUT", 15))
    raw = _fetch_bytes(feed_url, token=token, timeout=timeout, max_bytes=2 * 1024 * 1024)
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise UpgradeError("更新源返回的不是有效 JSON。", 502)
    if not isinstance(payload, dict):
        raise UpgradeError("更新源返回的版本信息格式不正确。", 502)

    version = str(payload.get("version") or payload.get("tag_name") or "").strip()
    version = version.lstrip("vV")
    # NOTE: GitHub's Release API payload has a top-level "url" pointing to the
    # API resource itself, never the asset. Only "download_url" is a package
    # link (custom manifest feeds); when "assets" is present the asset's
    # browser_download_url always wins.
    download_url = str(payload.get("download_url") or "").strip()
    sha256 = str(payload.get("sha256") or payload.get("checksum") or "").strip().lower()
    notes = str(payload.get("notes") or payload.get("body") or "").strip()
    published_at = str(payload.get("published_at") or payload.get("released_at") or "").strip()
    size = payload.get("size")
    assets = payload.get("assets")
    if isinstance(assets, list):
        # GitHub Releases API payload: pick the release zip + checksum asset.
        zip_assets = [
            asset for asset in assets
            if isinstance(asset, dict)
            and str(asset.get("name") or "").lower().endswith(".zip")
        ]
        preferred = [
            asset for asset in zip_assets
            if "contract-manager-release" in str(asset.get("name") or "").lower()
        ]
        asset = (preferred or zip_assets or [None])[0]
        if asset is None:
            raise UpgradeError(
                "最新发布中未找到升级包（contract-manager-release-*.zip）。", 502
            )
        asset_url = str(asset.get("browser_download_url") or "").strip()
        if asset_url:
            download_url = asset_url
        size = size or asset.get("size")
        digest = str(asset.get("digest") or "").strip().lower()
        if digest.startswith("sha256:"):
            sha256 = digest.split(":", 1)[1].strip()
        if not sha256:
            asset_name = str(asset.get("name") or "")
            checksum_assets = [
                item for item in assets
                if isinstance(item, dict)
                and str(item.get("name") or "") in (
                    f"{asset_name}.sha256", f"{asset_name}.sha256sum"
                )
            ]
            if checksum_assets:
                data = _fetch_bytes(
                    checksum_assets[0].get("browser_download_url") or "",
                    token=token, timeout=timeout, max_bytes=4096,
                ).decode("utf-8", "ignore")
                match = re.search(r"([0-9a-fA-F]{64})", data)
                if match:
                    sha256 = match.group(1).lower()
    elif not sha256:
        checksum_url = str(payload.get("checksum_url") or "").strip()
        if checksum_url:
            data = _fetch_bytes(
                checksum_url, token=token, timeout=timeout, max_bytes=4096
            ).decode("utf-8", "ignore")
            match = re.search(r"([0-9a-fA-F]{64})", data)
            if match:
                sha256 = match.group(1).lower()

    if not download_url and not isinstance(assets, list):
        # Custom manifest feeds may use "url" as the package link; GitHub
        # Release payloads always list assets so their API "url" is ignored.
        download_url = str(payload.get("url") or "").strip()

    if not version:
        raise UpgradeError("版本信息缺少版本号。", 502)
    if not download_url:
        raise UpgradeError("版本信息缺少升级包下载地址。", 502)
    if not re.fullmatch(r"[0-9a-f]{64}", sha256 or ""):
        raise UpgradeError(
            "最新发布未提供有效的 SHA-256 校验值，无法自动校验升级包。"
            "请确认发布附件包含 contract-manager-release-<版本>.zip.sha256。",
            422,
        )
    return {
        "version": version,
        "download_url": download_url,
        "sha256": sha256,
        "size": size if isinstance(size, int) else None,
        "notes": notes,
        "published_at": published_at,
        "feed_url": feed_url,
    }


def check_for_update():
    latest = fetch_latest_release()
    update_available = is_newer_version(latest["version"], APP_VERSION)
    return {
        "current_version": APP_VERSION,
        "latest_version": latest["version"],
        "update_available": update_available,
        "notes": latest.get("notes") or "",
        "published_at": latest.get("published_at") or "",
        "size": latest.get("size"),
        "sha256": latest.get("sha256"),
        "feed_url": latest.get("feed_url"),
        "auto_upgrade_supported": upgrade_enabled(),
        "checked_at": now_str(),
    }


def _download_package(url, dest_path, token="", timeout=60, max_bytes=80 * 1024 * 1024):
    request = urllib.request.Request(url, headers=_request_headers(token))
    digest = hashlib.sha256()
    total = 0
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response, open(dest_path, "wb") as handle:
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise UpgradeError(
                        f"升级包过大（上限 {max_bytes // (1024 * 1024)}MB）。", 413
                    )
                digest.update(chunk)
                handle.write(chunk)
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403, 404):
            raise UpgradeError(
                f"下载升级包失败（HTTP {exc.code}）。若仓库为私有，请配置 UPDATE_GITHUB_TOKEN。",
                502,
            )
        raise UpgradeError(f"下载升级包失败（HTTP {exc.code}）。", 502)
    except urllib.error.URLError as exc:
        raise UpgradeError(f"下载升级包失败：{exc.reason}", 502)
    if total == 0:
        raise UpgradeError("下载的升级包为空。", 502)
    return total, digest.hexdigest()


def apply_latest_release(username="", force=False, defer_restart=False):
    """Check feed → download zip → verify SHA-256 → deploy + migrate + restart."""
    if not upgrade_enabled():
        raise UpgradeError(
            "当前部署未开启在线升级。请使用 docker-compose.prod.yml 启动后再试。", 503
        )
    cfg, releases, _link, _restart, _state = _paths()
    latest = fetch_latest_release()
    if not is_newer_version(latest["version"], APP_VERSION) and not force:
        raise UpgradeError(f"当前已是最新版本 {APP_VERSION}。", 409)
    max_bytes = int(cfg.get("UPGRADE_PACKAGE_MAX_BYTES", 80 * 1024 * 1024))
    token = (cfg.get("UPDATE_GITHUB_TOKEN") or "").strip()
    timeout = int(cfg.get("UPDATE_DOWNLOAD_TIMEOUT", 120))
    download_path = os.path.join(releases, f".download-{uuid.uuid4().hex[:8]}.zip")
    try:
        total, sha256 = _download_package(
            latest["download_url"], download_path, token=token,
            timeout=timeout, max_bytes=max_bytes,
        )
        if sha256 != latest["sha256"]:
            raise UpgradeError(
                "升级包 SHA-256 校验失败，已中止升级并删除下载的文件。",
                422, [f"期望 {latest['sha256']}", f"实际 {sha256}"],
            )
        result = _apply_package_file(
            download_path, force=force, username=username,
            expected_version=latest["version"], source="auto",
            source_url=latest["download_url"], sha256=sha256,
            defer_restart=defer_restart,
        )
        result["downloaded_bytes"] = total
        if not defer_restart:
            mark_restart_ready()
        return result
    finally:
        try:
            os.remove(download_path)
        except OSError:
            pass


def init_upgrade_job(app, scheduler):
    """Optionally check the update feed periodically in the background."""
    if not app.config.get("UPDATE_AUTO_UPGRADE"):
        return
    if not (
        app.config.get("APP_UPGRADE_ENABLED")
        and app.config.get("APP_RELEASES_DIR")
        and app.config.get("APP_CURRENT_LINK")
        and app.config.get("UPGRADE_RESTART_FILE")
    ):
        return
    interval = max(5, int(app.config.get("UPDATE_AUTO_CHECK_INTERVAL_MIN", 60)))

    def upgrade_job():
        with app.app_context():
            try:
                result = apply_latest_release(username="auto-upgrade")
                app.logger.info(
                    "Auto upgrade deployed: %s -> %s",
                    result.get("from_version"), result.get("version"),
                )
            except UpgradeError as exc:
                if exc.status != 409:
                    app.logger.warning("Auto upgrade failed: %s", exc.message)
            except Exception:
                app.logger.exception("Auto upgrade job failed")

    scheduler.add_job(
        upgrade_job,
        trigger="interval",
        minutes=interval,
        id="auto_upgrade_check",
        replace_existing=True,
    )
