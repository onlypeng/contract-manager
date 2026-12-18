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
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile

from flask import current_app, has_app_context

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


# ---------------------------------------------------------------------------
# Network settings for online upgrades (HTTP proxy / GitHub download proxy)
# ---------------------------------------------------------------------------
def _settings_file():
    cfg, _releases, _link, _restart, state_dir = _paths()
    if state_dir:
        return os.path.join(state_dir, "settings.json")
    db_path = cfg.get("DATABASE") or ""
    if db_path:
        return os.path.join(os.path.dirname(db_path), "upgrade-settings.json")
    return ""


def _normalize_proxy_url(value, label):
    text = str(value or "").strip()
    if not text:
        return ""
    parsed = urllib.parse.urlparse(text)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise UpgradeError(
            f"{label}格式不正确，需要以 http:// 或 https:// 开头的完整地址。", 422
        )
    return text


def read_upgrade_settings():
    """Effective online-upgrade network settings.

    A value saved from the 系统升级 page wins over the environment defaults
    (UPDATE_PROXY / UPDATE_GITHUB_PROXY). Empty saved fields mean "disabled"
    even when the environment sets one.
    """
    cfg = current_app.config
    saved = None
    path = _settings_file()
    if path and os.path.isfile(path):
        try:
            with open(path, encoding="utf-8") as handle:
                data = json.load(handle)
            if isinstance(data, dict):
                saved = data
        except (OSError, ValueError):
            saved = None
    if saved is not None:
        return {
            "proxy": str(saved.get("proxy") or "").strip(),
            "github_proxy": str(saved.get("github_proxy") or "").strip(),
            "source": "saved",
        }
    env_proxy = str(cfg.get("UPDATE_PROXY") or "").strip()
    env_github = str(cfg.get("UPDATE_GITHUB_PROXY") or "").strip()
    return {
        "proxy": env_proxy,
        "github_proxy": env_github,
        "source": "env" if (env_proxy or env_github) else "default",
    }


def save_upgrade_settings(payload):
    proxy = _normalize_proxy_url((payload or {}).get("proxy"), "代理地址")
    github_proxy = _normalize_proxy_url(
        (payload or {}).get("github_proxy"), "GitHub 代理地址"
    )
    if github_proxy and not github_proxy.endswith("/"):
        github_proxy += "/"
    path = _settings_file()
    if not path:
        raise UpgradeError("无法保存升级设置：未配置数据目录。", 500)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = f"{path}.tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(
                {
                    "proxy": proxy,
                    "github_proxy": github_proxy,
                    "updated_at": now_str(),
                },
                handle,
                ensure_ascii=False,
                indent=2,
            )
        os.replace(tmp, path)
    except OSError as exc:
        raise UpgradeError(f"保存升级设置失败：{exc}", 500)
    return read_upgrade_settings()


GITHUB_PROXY_HOSTS = (
    "github.com",
    "www.github.com",
    "objects.githubusercontent.com",
    "raw.githubusercontent.com",
    "gist.githubusercontent.com",
    "codeload.github.com",
)


def _network_settings():
    """Settings safe to read even outside a Flask app context (unit tests)."""
    if not has_app_context():
        return {"proxy": "", "github_proxy": "", "source": "default"}
    try:
        return read_upgrade_settings()
    except Exception:  # pragma: no cover - defensive
        return {"proxy": "", "github_proxy": "", "source": "default"}


def _proxied_url(url):
    """Prefix GitHub download/asset URLs with the configured GitHub proxy."""
    settings = _network_settings()
    prefix = settings.get("github_proxy") or ""
    if not prefix or not url:
        return url
    try:
        host = (urllib.parse.urlparse(url).hostname or "").lower()
    except ValueError:
        return url
    if host in GITHUB_PROXY_HOSTS or host.endswith(".githubusercontent.com"):
        return prefix.rstrip("/") + "/" + url
    return url


def _open_request(request, timeout):
    """Open a URL request, honouring the configured HTTP(S) proxy if any."""
    settings = _network_settings()
    proxy = settings.get("proxy") or ""
    if proxy:
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({"http": proxy, "https": proxy})
        )
        return opener.open(request, timeout=timeout)
    return urllib.request.urlopen(request, timeout=timeout)


# ---------------------------------------------------------------------------
# Database fingerprinting (records whether an upgrade changed the database
# and whether restoring a historical version would lose data)
# ---------------------------------------------------------------------------
_fingerprint_cache = {}


def _database_fingerprint(db_path):
    """Logical fingerprint: schema hash + data hash + user_version + counts.

    Cached by (path, mtime_ns, size) so progress/status polling stays cheap
    while the database is unchanged.
    """
    if not db_path or not os.path.isfile(db_path):
        return None
    try:
        stat = os.stat(db_path)
        try:
            wal = os.stat(db_path + "-wal")
            wal_sig = (wal.st_mtime_ns, wal.st_size)
        except OSError:
            wal_sig = None
    except OSError:
        return None
    # The app runs SQLite in WAL mode: commits land in app.db-wal first, so its
    # signature must be part of the cache key or a fresh commit could reuse a
    # stale fingerprint.
    cache_key = (
        os.path.abspath(db_path),
        stat.st_mtime_ns, stat.st_size, wal_sig,
    )
    cached = _fingerprint_cache.get(cache_key)
    if cached:
        return dict(cached)
    try:
        conn = sqlite3.connect(db_path)
    except sqlite3.Error:
        return None
    try:
        schema_rows = conn.execute(
            "SELECT type, name, COALESCE(sql, '') FROM sqlite_master "
            "WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name"
        ).fetchall()
        schema_hash = hashlib.sha256(
            json.dumps(schema_rows, ensure_ascii=False).encode("utf-8")
        ).hexdigest()
        data_hash = hashlib.sha256()
        total_rows = 0
        tables = [row[1] for row in schema_rows if row[0] == "table"]
        for table in tables:
            escaped = table.replace('"', '""')
            data_hash.update(table.encode("utf-8"))
            try:
                cursor = conn.execute(f'SELECT * FROM "{escaped}" ORDER BY rowid')
            except sqlite3.Error:
                cursor = conn.execute(f'SELECT * FROM "{escaped}"')
            for row in cursor:
                total_rows += 1
                data_hash.update(
                    json.dumps(list(row), ensure_ascii=False, default=str).encode("utf-8")
                )
        user_version = conn.execute("PRAGMA user_version").fetchone()[0]
        fingerprint = {
            "schema_hash": schema_hash,
            "data_hash": data_hash.hexdigest(),
            "user_version": user_version,
            "tables": len(tables),
            "rows": total_rows,
        }
        if len(_fingerprint_cache) > 32:
            _fingerprint_cache.clear()
        _fingerprint_cache[cache_key] = fingerprint
        return dict(fingerprint)
    except sqlite3.Error:
        return None
    finally:
        conn.close()


def _fingerprint_diff(before, after):
    """Return (changed, schema_changed, data_changed); conservative if unknown."""
    if not before or not after:
        return False, False, False
    schema_changed = before.get("schema_hash") != after.get("schema_hash")
    data_changed = before.get("data_hash") != after.get("data_hash")
    return (schema_changed or data_changed), schema_changed, data_changed


# ---------------------------------------------------------------------------
# Background upgrade jobs with progress reporting
# ---------------------------------------------------------------------------
_jobs_lock = threading.Lock()
_jobs = {}
_latest_job_id = ""


def _progress_file(state_dir):
    return os.path.join(state_dir, "progress.json") if state_dir else ""


def _write_job_file(job):
    path = _progress_file(_paths()[4])
    if not path:
        return
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = f"{path}.tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(job, handle, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except OSError:
        pass


def _read_job_file():
    path = _progress_file(_paths()[4])
    if not path or not os.path.isfile(path):
        return None
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _create_job(kind, **fields):
    global _latest_job_id
    job = {
        "id": uuid.uuid4().hex[:12],
        "kind": kind,
        "status": "running",
        "stage": "prepare",
        "message": "准备中…",
        "percent": 2,
        "target_version": "",
        "from_version": APP_VERSION,
        "started_at": now_str(),
        "updated_at": now_str(),
        "error": "",
        "errors": [],
        "result": None,
    }
    job.update(fields)
    with _jobs_lock:
        _jobs[job["id"]] = job
        _latest_job_id = job["id"]
        _write_job_file(dict(job))
    return dict(job)


def update_job(job_id, **fields):
    with _jobs_lock:
        job = _jobs.get(job_id)
        if not job:
            return None
        job.update(fields)
        job["updated_at"] = now_str()
        snapshot = dict(job)
        _write_job_file(snapshot)
    return dict(snapshot)


def fail_job(job_id, message, errors=None, **extra):
    fields = {
        "status": "failed",
        "stage": "failed",
        "error": message,
        "errors": list(errors or []),
        "message": message,
    }
    fields.update(extra)
    return update_job(job_id, **fields)


def latest_job():
    with _jobs_lock:
        if _latest_job_id and _latest_job_id in _jobs:
            return dict(_jobs[_latest_job_id])
    data = _read_job_file()
    if isinstance(data, dict) and data.get("status") == "running":
        # The in-memory job is gone, so this worker was restarted. If the job
        # had already switched the release (stage=restart) and the running
        # version matches the target, treat it as completed; otherwise it was
        # interrupted before finishing.
        target = str(data.get("target_version") or "")
        if data.get("stage") == "restart" and target and APP_VERSION == target:
            data["status"] = "success"
            data["stage"] = "done"
            data["percent"] = 100
            data["message"] = f"新版本 {target} 已部署，正在刷新页面…"
        else:
            data["status"] = "failed"
            data["stage"] = "failed"
            data["error"] = data.get("error") or "任务已中断（服务可能已重启），请刷新页面查看当前版本。"
            data["message"] = data["error"]
    return data


def _running_job():
    with _jobs_lock:
        for job in _jobs.values():
            if job.get("status") == "running":
                return dict(job)
    return None


def _job_progress_cb(job_id, base=0.0, span=100.0):
    """Map a 0-100 progress callback into the job's base..base+span range."""
    def report(stage, percent, message, **extra):
        try:
            pct = base + (max(0.0, min(100.0, float(percent))) / 100.0) * span
        except (TypeError, ValueError):
            pct = base
        fields = {
            "stage": stage,
            "message": message,
            "percent": int(round(max(0, min(100, pct)))),
        }
        fields.update(extra)
        try:
            update_job(job_id, **fields)
        except Exception:  # pragma: no cover - progress must never break upgrade
            pass
    return report


def _absolute_progress_cb(job_id):
    def report(stage, percent, message, **extra):
        try:
            pct = int(round(max(0, min(100, float(percent)))))
        except (TypeError, ValueError):
            pct = 0
        fields = {"stage": stage, "message": message, "percent": pct}
        fields.update(extra)
        try:
            update_job(job_id, **fields)
        except Exception:  # pragma: no cover
            pass
    return report


def _launch_job(target, job_id, *args):
    app = current_app._get_current_object()

    def runner():
        with app.app_context():
            try:
                target(job_id, *args)
            except UpgradeError as exc:
                fail_job(job_id, exc.message, exc.errors)
            except Exception as exc:  # pragma: no cover - defensive
                app.logger.exception("upgrade background job failed")
                fail_job(job_id, f"任务执行失败：{exc}")

    threading.Thread(target=runner, name="cm-upgrade", daemon=True).start()


def _active_release_name(releases, link):
    pointer = _read_pointer(releases)
    if pointer:
        return pointer
    active_dir = _active_release_dir(releases, link) if (releases or link) else ""
    return os.path.basename(active_dir.rstrip("/\\")) if active_dir else ""


def _release_version(release_dir):
    try:
        with open(os.path.join(release_dir, "VERSION"), encoding="utf-8") as handle:
            value = handle.read().strip()
        if value:
            return value
    except OSError:
        pass
    name = os.path.basename(release_dir.rstrip("/\\"))
    match = re.match(r"^(v?\d+(?:\.\d+)*)", name)
    return match.group(1) if match else name


def _resolve_previous_release(releases, entry, history_chron, active_name):
    """Release directory of the version that ``entry`` upgraded from."""
    if not releases:
        return ""
    candidates = []
    from_release = str(entry.get("from_release") or "").strip()
    if from_release:
        candidates.append(from_release)
    from_version = str(entry.get("from_version") or "").strip()
    for item in history_chron:
        if item is entry:
            break
        if str(item.get("version") or "") == from_version and item.get("release"):
            candidates.append(item["release"])
    if from_version:
        try:
            names = sorted(os.listdir(releases), reverse=True)
        except OSError:
            names = []
        for name in names:
            path = os.path.join(releases, name)
            if (
                name.startswith(".")
                or not os.path.isdir(path)
                or name == active_name
            ):
                continue
            if _release_version(path) == from_version:
                candidates.append(name)
    for name in candidates:
        if name and name != active_name and os.path.isdir(os.path.join(releases, name)):
            return name
    return ""


def _find_restore_backup(chron, target_release, target_version, fallback_backup=""):
    """Return (backup_path, leaving_entry) for a backup matching the target.

    The backup is the pre-upgrade backup of the action that left the target
    release (``from_release == target_release``), i.e. the database as it was
    while the target version was active. Legacy history entries without
    ``from_release`` fall back to matching ``from_version``.
    """
    for entry in reversed(chron):
        if str(entry.get("from_release") or "") == target_release:
            backup = entry.get("backup") or ""
            if backup and os.path.isfile(backup):
                return backup, entry
    for entry in reversed(chron):
        if not entry.get("from_release") and str(entry.get("from_version") or "") == target_version:
            backup = entry.get("backup") or ""
            if backup and os.path.isfile(backup):
                return backup, entry
    if fallback_backup and os.path.isfile(fallback_backup):
        return fallback_backup, None
    return "", None


def _build_restore_plan(releases, target_release, fallback_backup="",
                        history_chron=None, current_fp=None):
    """Assess what restoring ``target_release`` would do to the database.

    Restoring switches the program back to the target release and, when a
    database backup matching that version exists, restores that backup too.
    ``data_loss`` is True when the current database differs from the backup
    (i.e. restoring the backup would discard data changed since).
    """
    cfg = current_app.config
    if not releases or not target_release:
        return None
    target_dir = os.path.join(releases, target_release)
    if not os.path.isdir(target_dir):
        return None
    target_version = _release_version(target_dir)
    chron = history_chron if history_chron is not None else list(reversed(read_history(50)))
    backup, leaving_entry = _find_restore_backup(
        chron, target_release, target_version, fallback_backup
    )
    db_path = cfg.get("DATABASE") or ""
    if current_fp is None:
        current_fp = _database_fingerprint(db_path) if db_path and os.path.isfile(db_path) else None
    backup_fp = _database_fingerprint(backup) if backup else None
    restore_db = bool(backup and db_path and os.path.isfile(db_path))
    db_changed_since = False
    data_loss = False
    if restore_db and backup_fp and current_fp:
        schema_changed = current_fp.get("schema_hash") != backup_fp.get("schema_hash")
        data_changed = current_fp.get("data_hash") != backup_fp.get("data_hash")
        db_changed_since = schema_changed or data_changed
        if not db_changed_since:
            data_loss = False
        else:
            # The upgrade that left the target version may itself have
            # migrated the database. If the current database matches the
            # state right after that upgrade, no business data was added or
            # edited since — rolling back only reverts the migration.
            post_fp = (leaving_entry or {}).get("db_fingerprint") if isinstance(leaving_entry, dict) else None
            if isinstance(post_fp, dict) and post_fp.get("data_hash") and post_fp.get("schema_hash"):
                same_as_post = (
                    post_fp.get("schema_hash") == current_fp.get("schema_hash")
                    and post_fp.get("data_hash") == current_fp.get("data_hash")
                )
                data_loss = not same_as_post
            else:
                data_loss = True
    elif current_fp:
        # No backup to compare: fall back to the recorded db_changed flags of
        # actions applied after the target release was left.
        idx = -1
        for i, item in enumerate(chron):
            if item.get("release") == target_release:
                idx = i
        later = chron[idx + 1:] if idx >= 0 else chron
        db_changed_since = any(
            bool(item.get("db_changed", item.get("db_migrated"))) for item in later
        )
    if restore_db and data_loss:
        message = "将同时恢复该版本对应的数据库备份；备份之后新增或修改的数据会丢失。"
    elif restore_db and db_changed_since:
        message = "将同时恢复该版本对应的数据库备份；备份后的变更来自升级迁移，未检测到新增或修改的业务数据，不会丢失业务数据。"
    elif restore_db:
        message = "将同时恢复该版本对应的数据库备份；数据库自备份后没有变化，不会丢失数据。"
    elif db_changed_since:
        message = "该版本之后数据库已变化且未找到匹配的数据库备份：仅还原程序版本，数据库保持不变，新版本写入的数据可能无法被旧版本识别。"
    else:
        message = "将仅还原程序版本，数据库无需变更，不会丢失数据。"
    return {
        "release": target_release,
        "version": target_version,
        "backup": backup or "",
        "restore_db": restore_db,
        "db_changed_since": bool(db_changed_since),
        "data_loss": bool(data_loss),
        "message": message,
    }


def _enrich_history(releases, link, cfg):
    hist = read_history()
    chron = list(reversed(hist))
    active_name = _active_release_name(releases, link) if (releases or link) else ""
    db_path = cfg.get("DATABASE") or ""
    current_fp = _database_fingerprint(db_path) if db_path and os.path.isfile(db_path) else None
    enabled = upgrade_enabled()
    rows = []
    for entry in hist:
        item = dict(entry)
        release_name = str(entry.get("release") or "")
        release_dir = os.path.join(releases, release_name) if releases and release_name else ""
        is_current = bool(release_name and release_name == active_name)
        release_exists = bool(release_dir and os.path.isdir(release_dir))
        item["is_current"] = is_current
        item["release_exists"] = release_exists
        item["db_change_known"] = "db_changed" in entry
        if "db_changed" in entry:
            item["db_changed"] = bool(entry.get("db_changed"))
        else:
            # Legacy entries only recorded whether the migration ran.
            item["db_changed"] = bool(entry.get("db_migrated"))
        item["db_schema_changed"] = bool(entry.get("db_schema_changed", False))
        item["db_data_changed"] = bool(entry.get("db_data_changed", False))
        restore_info = None
        if release_exists:
            if not is_current:
                target = release_name
                fallback_backup = ""
            else:
                target = _resolve_previous_release(releases, entry, chron, active_name)
                fallback_backup = str(entry.get("backup") or "")
            if target and target != active_name and os.path.isdir(os.path.join(releases, target)):
                restore_info = _build_restore_plan(
                    releases, target, fallback_backup=fallback_backup,
                    history_chron=chron, current_fp=current_fp,
                )
                if restore_info is not None:
                    restore_info["available"] = bool(enabled)
        item["restore"] = restore_info
        rows.append(item)
    return rows


def status_payload():
    cfg, releases, link, restart, _state_dir = _paths()
    enabled = upgrade_enabled()
    active_dir = _active_release_dir(releases, link) if releases else ""
    active_release = _active_release_name(releases, link) if (releases or link) else ""
    feed = (cfg.get("UPDATE_FEED_URL") or DEFAULT_FEED_URL).strip()
    network = read_upgrade_settings()
    return {
        "enabled": enabled,
        "version": APP_VERSION,
        "release_dir": active_dir,
        "active_release": active_release,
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
            "proxy": network["proxy"],
            "github_proxy": network["github_proxy"],
            "settings_source": network["source"],
        },
        "history": _enrich_history(releases, link, cfg) if releases else read_history(),
        "progress": latest_job(),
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
                        defer_restart=False, progress=None):
    cfg, releases, link, restart, state_dir = _paths()

    def report(stage, percent, message, **extra):
        if not progress:
            return
        try:
            progress(stage, percent, message, **extra)
        except Exception:  # pragma: no cover - progress is best effort
            pass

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
        report("extract", 6, "正在校验并解压升级包…")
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
        report("validate", 26, "升级包校验通过", target_version=version, from_version=from_version)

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
        db_before_fp = _database_fingerprint(db_path) if has_db else None
        report("backup", 40, "正在备份数据库…")
        backup_path = _backup_database(state_dir, stamp)
        if has_db:
            # 1) dry-run migrations on a DB copy before touching the live data
            report("preflight", 54, "正在预检数据库迁移…")
            _preflight_migration(final_dir, db_path, upload_dir)

        report("switch", 68, "正在切换程序版本…")
        previous = _switch_current(releases, link, release_name)
        activated = True
        db_migrated = False
        db_after_fp = None
        if has_db:
            # 2) apply the new release's migrations to the live DB now so the
            #    data/schema is in sync before gunicorn restarts.
            report("migrate", 82, "正在执行数据库迁移…")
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
            db_after_fp = _database_fingerprint(db_path)
        if db_before_fp is not None and db_after_fp is not None:
            db_changed, db_schema_changed, db_data_changed = _fingerprint_diff(
                db_before_fp, db_after_fp
            )
        else:
            # Unknown fingerprint: be conservative and treat a run migration as
            # a change (legacy behaviour of db_migrated).
            db_changed = bool(db_migrated)
            db_schema_changed = db_changed
            db_data_changed = db_changed

        report("restart", 94, "正在重启服务并加载新版本…", target_version=version)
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

        log_action(
            "system", "upgrade",
            detail=(
                f"在线升级 {from_version} → {version}（{release_name}，"
                f"{'自动' if source == 'auto' else '手动'}，"
                f"{'数据库已变更' if db_changed else '数据库无变化'}）"
            ),
        )
        # Snapshot the post-action database AFTER the audit log write, so the
        # recorded fingerprint matches the state the next process will see
        # (otherwise the upgrade's own audit row would look like later data).
        final_fp = _database_fingerprint(db_path) if has_db else None
        entry = {
            "version": version,
            "from_version": from_version,
            "release": release_name,
            "from_release": previous or "",
            "applied_at": now_str(),
            "applied_by": username or "",
            "backup": backup_path or "",
            "source": source,
            "sha256": sha256 or "",
            "db_migrated": db_migrated,
            "db_changed": db_changed,
            "db_schema_changed": db_schema_changed,
            "db_data_changed": db_data_changed,
            "db_fingerprint": final_fp or db_after_fp or {},
        }
        _append_history(state_dir, entry)
        return {
            "version": version,
            "from_version": from_version,
            "release": release_name,
            "from_release": previous or "",
            "release_dir": final_dir,
            "backup": backup_path or "",
            "db_migrated": db_migrated,
            "db_changed": db_changed,
            "db_schema_changed": db_schema_changed,
            "db_data_changed": db_data_changed,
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


def _stage_upload(file_storage):
    """Stream an uploaded upgrade zip into the releases dir; return its path."""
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
        return upload_path, size
    except Exception:
        try:
            os.remove(upload_path)
        except OSError:
            pass
        raise


def apply_release_zip(file_storage, force=False, username="", source="upload",
                      defer_restart=False):
    """Validate an uploaded release zip, deploy it and request a restart."""
    if not upgrade_enabled():
        raise UpgradeError(
            "当前部署未开启在线升级。生产环境请使用 docker-compose.prod.yml 启动"
            "（已启用 APP_UPGRADE_ENABLED=1 和内置 supervisor），或使用镜像内命令手动替换。",
            503,
        )
    upload_path, _size = _stage_upload(file_storage)
    try:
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
    request = urllib.request.Request(_proxied_url(url), headers=_request_headers(token))
    try:
        with _open_request(request, timeout=timeout) as response:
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


def _download_package(url, dest_path, token="", timeout=60, max_bytes=80 * 1024 * 1024,
                      progress=None, expected_size=None):
    request = urllib.request.Request(_proxied_url(url), headers=_request_headers(token))
    digest = hashlib.sha256()
    total = 0
    try:
        with _open_request(request, timeout) as response, open(dest_path, "wb") as handle:
            expected = expected_size or 0
            if not expected:
                try:
                    headers = getattr(response, "headers", None)
                    length = headers.get("Content-Length") if headers is not None else None
                    expected = int(length) if length else 0
                except (TypeError, ValueError, AttributeError):
                    expected = 0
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
                if progress:
                    try:
                        progress(total, expected)
                    except Exception:  # pragma: no cover - progress is best effort
                        pass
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


def apply_latest_release(username="", force=False, defer_restart=False, progress=None):
    """Check feed → download zip → verify SHA-256 → deploy + migrate + restart."""
    if not upgrade_enabled():
        raise UpgradeError(
            "当前部署未开启在线升级。请使用 docker-compose.prod.yml 启动后再试。", 503
        )
    cfg, releases, _link, _restart, _state = _paths()

    def report(stage, percent, message, **extra):
        if not progress:
            return
        try:
            progress(stage, percent, message, **extra)
        except Exception:  # pragma: no cover
            pass

    report("check", 4, "正在获取最新版本信息…")
    latest = fetch_latest_release()
    if not is_newer_version(latest["version"], APP_VERSION) and not force:
        raise UpgradeError(f"当前已是最新版本 {APP_VERSION}。", 409)
    report(
        "check", 6, f"发现新版本 {latest['version']}，准备下载…",
        target_version=latest["version"],
    )
    max_bytes = int(cfg.get("UPGRADE_PACKAGE_MAX_BYTES", 80 * 1024 * 1024))
    token = (cfg.get("UPDATE_GITHUB_TOKEN") or "").strip()
    timeout = int(cfg.get("UPDATE_DOWNLOAD_TIMEOUT", 120))
    download_path = os.path.join(releases, f".download-{uuid.uuid4().hex[:8]}.zip")
    expected_size = latest.get("size")

    def on_download(done, expected_total):
        total = expected_total or expected_size or 0
        if total:
            frac = max(0.0, min(1.0, done / float(total)))
            report(
                "download", 7 + frac * 35,
                f"正在下载升级包… {done / 1048576:.2f} / {total / 1048576:.2f} MB",
            )
        else:
            report("download", 12, f"正在下载升级包… 已下载 {done / 1048576:.2f} MB")

    try:
        total, sha256 = _download_package(
            latest["download_url"], download_path, token=token,
            timeout=timeout, max_bytes=max_bytes,
            progress=on_download if progress else None,
            expected_size=expected_size,
        )
        report("verify", 44, "正在校验升级包 SHA-256…")
        if sha256 != latest["sha256"]:
            raise UpgradeError(
                "升级包 SHA-256 校验失败，已中止升级并删除下载的文件。",
                422, [f"期望 {latest['sha256']}", f"实际 {sha256}"],
            )

        def package_progress(stage, percent, message, **extra):
            try:
                mapped = 45 + max(0.0, min(100.0, float(percent))) * 0.55
            except (TypeError, ValueError):
                mapped = 45
            report(stage, mapped, message, **extra)

        result = _apply_package_file(
            download_path, force=force, username=username,
            expected_version=latest["version"], source="auto",
            source_url=latest["download_url"], sha256=sha256,
            defer_restart=defer_restart,
            progress=package_progress if progress else None,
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


# ---------------------------------------------------------------------------
# Asynchronous upgrade / restore job launchers
# ---------------------------------------------------------------------------
def _ensure_no_running_job():
    running = _running_job()
    if running:
        raise UpgradeError(
            "已有升级或还原任务正在进行，请等待完成后再试。",
            409,
            [f"当前任务：{running.get('message') or running.get('kind') or ''}"],
        )


def start_upload_upgrade(file_storage, force=False, username=""):
    """Stage an uploaded package and deploy it in a background thread."""
    if not upgrade_enabled():
        raise UpgradeError(
            "当前部署未开启在线升级。生产环境请使用 docker-compose.prod.yml 启动"
            "（已启用 APP_UPGRADE_ENABLED=1 和内置 supervisor），或使用镜像内命令手动替换。",
            503,
        )
    _ensure_no_running_job()
    upload_path, _size = _stage_upload(file_storage)
    try:
        job = _create_job(
            "upload", stage="prepare", percent=18, message="升级包已上传，准备部署…"
        )
        _launch_job(_run_upload_job, job["id"], upload_path, force, username)
        return job
    except Exception:
        try:
            os.remove(upload_path)
        except OSError:
            pass
        raise


def _run_upload_job(job_id, upload_path, force, username):
    try:
        cb = _job_progress_cb(job_id, 18, 82)
        result = _apply_package_file(
            upload_path, force=force, username=username, source="upload",
            defer_restart=False, progress=cb,
        )
        update_job(
            job_id, status="success", stage="done", percent=100,
            message=f"新版本 {result.get('version')} 已部署，正在刷新页面…",
            target_version=result.get("version", ""), result=result,
        )
    except UpgradeError as exc:
        fail_job(job_id, exc.message, exc.errors)
    except Exception as exc:  # pragma: no cover - defensive
        current_app.logger.exception("upload upgrade job failed")
        fail_job(job_id, f"升级失败：{exc}")
    finally:
        try:
            os.remove(upload_path)
        except OSError:
            pass


def start_auto_upgrade(username="", force=False):
    """Download, verify and deploy the latest release in a background thread."""
    if not upgrade_enabled():
        raise UpgradeError(
            "当前部署未开启在线升级。请使用 docker-compose.prod.yml 启动后再试。", 503
        )
    _ensure_no_running_job()
    job = _create_job(
        "auto", stage="check", percent=3, message="正在检查最新版本…"
    )
    _launch_job(_run_auto_job, job["id"], username, force)
    return job


def _run_auto_job(job_id, username, force):
    try:
        result = apply_latest_release(
            username=username, force=force, defer_restart=False,
            progress=_absolute_progress_cb(job_id),
        )
        update_job(
            job_id, status="success", stage="done", percent=100,
            message=f"新版本 {result.get('version')} 已部署，正在刷新页面…",
            target_version=result.get("version", ""), result=result,
        )
    except UpgradeError as exc:
        fail_job(job_id, exc.message, exc.errors)
    except Exception as exc:  # pragma: no cover - defensive
        current_app.logger.exception("auto upgrade job failed")
        fail_job(job_id, f"升级失败：{exc}")


def start_restore_upgrade(release_name, username=""):
    """Switch back to a historical release in a background thread."""
    if not upgrade_enabled():
        raise UpgradeError(
            "当前部署未开启在线升级/还原。请使用 docker-compose.prod.yml 启动后再试。", 503
        )
    _ensure_no_running_job()
    cfg, releases, link, _restart, _state = _paths()
    target = str(release_name or "").strip()
    if not target or "/" in target or "\\" in target or target in (".", ".."):
        raise UpgradeError("请选择要还原的历史版本。", 422)
    target_dir = os.path.join(releases, target) if releases else ""
    if not target_dir or not os.path.isdir(target_dir) or not os.path.isfile(
        os.path.join(target_dir, "app", "__init__.py")
    ):
        raise UpgradeError("该历史版本的发布目录不存在，无法还原。", 404)
    active_name = _active_release_name(releases, link)
    if target == active_name:
        raise UpgradeError("该版本已是当前运行版本。", 409)
    plan = _build_restore_plan(releases, target)
    if plan is None:
        raise UpgradeError("无法生成该版本的还原计划。", 422)
    job = _create_job(
        "restore", stage="prepare", percent=4, target_version=plan["version"],
        message=f"准备还原到版本 {plan['version']}…",
    )
    _launch_job(_run_restore_job, job["id"], target, username)
    return job


def _run_restore_job(job_id, target_release, username):
    cfg, releases, link, restart, state_dir = _paths()
    db_path = cfg.get("DATABASE") or ""
    pre_restore_backup = ""
    switched_previous = None
    try:
        update_job(job_id, stage="validate", percent=10, message="正在校验目标版本…")
        active_name = _active_release_name(releases, link)
        if target_release == active_name:
            raise UpgradeError("该版本已是当前运行版本。", 409)
        target_dir = os.path.join(releases, target_release) if releases else ""
        if not target_dir or not os.path.isdir(target_dir) or not os.path.isfile(
            os.path.join(target_dir, "app", "__init__.py")
        ):
            raise UpgradeError("该历史版本的发布目录不存在，无法还原。", 404)
        plan = _build_restore_plan(releases, target_release)
        if plan is None:
            raise UpgradeError("无法生成该版本的还原计划。", 422)
        has_db = bool(db_path and os.path.isfile(db_path))
        update_job(job_id, stage="backup", percent=28, message="正在备份当前数据库…")
        stamp = time.strftime("%Y%m%d%H%M%S")
        pre_restore_backup = _backup_database(state_dir, f"restore-{stamp}") or ""
        before_fp = _database_fingerprint(db_path) if has_db else None
        update_job(
            job_id, stage="switch", percent=62,
            message=f"正在切换程序版本到 {plan['version']}…",
        )
        switched_previous = _switch_current(releases, link, target_release)
        data_restored = False
        if plan.get("restore_db") and plan.get("backup") and has_db:
            update_job(
                job_id, stage="restore_db", percent=74,
                message="正在恢复该版本对应的数据库备份…",
            )
            _restore_database(plan["backup"], db_path)
            data_restored = True
        after_fp = _database_fingerprint(db_path) if has_db else None
        db_changed, db_schema_changed, db_data_changed = _fingerprint_diff(before_fp, after_fp)
        update_job(
            job_id, stage="restart", percent=92,
            message=f"正在重启服务并加载版本 {plan['version']}…",
            target_version=plan["version"],
        )
        restart_payload = {
            "version": plan["version"],
            "release": target_release,
            "requested_at": now_str(),
            "by": username,
            "ready": True,
        }
        tmp_restart = restart + ".tmp"
        with open(tmp_restart, "w", encoding="utf-8") as handle:
            json.dump(restart_payload, handle, ensure_ascii=False)
        os.replace(tmp_restart, restart)
        log_action(
            "system", "restore",
            detail=(
                f"还原版本 {APP_VERSION} → {plan['version']}（{target_release}，"
                f"{'已恢复数据库备份' if data_restored else '数据库保持不变'}，"
                f"{'可能丢失数据' if plan.get('data_loss') else '不丢失数据'}）"
            ),
        )
        final_fp = _database_fingerprint(db_path) if has_db else None
        entry = {
            "version": plan["version"],
            "from_version": APP_VERSION,
            "release": target_release,
            "from_release": switched_previous or active_name or "",
            "applied_at": now_str(),
            "applied_by": username or "",
            "backup": pre_restore_backup or "",
            "source": "restore",
            "restored": True,
            "data_restored": data_restored,
            "data_loss": bool(plan.get("data_loss")),
            "db_migrated": False,
            "db_changed": bool(db_changed),
            "db_schema_changed": bool(db_schema_changed),
            "db_data_changed": bool(db_data_changed),
            "db_fingerprint": final_fp or after_fp or {},
        }
        _append_history(state_dir, entry)
        result = {
            "version": plan["version"],
            "from_version": APP_VERSION,
            "release": target_release,
            "release_dir": target_dir,
            "backup": pre_restore_backup or "",
            "restore_backup": plan.get("backup") or "",
            "data_restored": data_restored,
            "data_loss": bool(plan.get("data_loss")),
            "db_changed": bool(db_changed),
            "restored": True,
            "restarting": True,
        }
        update_job(
            job_id, status="success", stage="done", percent=100,
            message=f"已还原到版本 {plan['version']}，正在刷新页面…",
            target_version=plan["version"], result=result,
        )
    except UpgradeError as exc:
        if switched_previous is not None:
            try:
                if pre_restore_backup:
                    _restore_database(pre_restore_backup, db_path)
                _restore_current(releases, link, switched_previous)
            except Exception:  # pragma: no cover
                current_app.logger.exception("restore rollback failed")
        fail_job(job_id, exc.message, exc.errors)
    except Exception as exc:  # pragma: no cover - defensive
        current_app.logger.exception("restore job failed")
        if switched_previous is not None:
            try:
                if pre_restore_backup:
                    _restore_database(pre_restore_backup, db_path)
                _restore_current(releases, link, switched_previous)
            except Exception:
                current_app.logger.exception("restore rollback failed")
        fail_job(job_id, f"还原失败：{exc}")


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
