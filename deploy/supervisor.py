#!/usr/bin/env python3
"""Tiny process supervisor for background upgrades.

Runs gunicorn from ``APP_CURRENT_LINK`` (a symlink to the active release dir
under the persistent data volume). When an in-app upgrade switches the symlink
or writes ``UPGRADE_RESTART_FILE``, the gunicorn worker is stopped gracefully
and started again on the new release — Python dependencies, fonts and
LibreOffice stay in the image and are never re-downloaded.
"""
import json
import os
import signal
import subprocess
import time

CURRENT_LINK = os.environ.get("APP_CURRENT_LINK", "/app/current")
RESTART_FILE = os.environ.get(
    "UPGRADE_RESTART_FILE", "/app/data/upgrade/restart.request"
)
GUNICORN_CMD = os.environ.get(
    "GUNICORN_CMD", "gunicorn -w 1 -b 0.0.0.0:8000 --timeout 120 wsgi:app"
)

_running = True
_child = None


def log(message):
    print(f"[supervisor] {message}", flush=True)


def _handle_signal(signum, _frame):
    global _running
    _running = False


signal.signal(signal.SIGTERM, _handle_signal)
signal.signal(signal.SIGINT, _handle_signal)


def _mtime(path):
    try:
        return os.path.getmtime(path)
    except OSError:
        return 0


def _target():
    try:
        return os.path.realpath(CURRENT_LINK)
    except OSError:
        return ""


def _restart_ready():
    """HTTP upgrades mark the request ready after the response is flushed."""
    try:
        with open(RESTART_FILE, encoding="utf-8") as handle:
            payload = json.load(handle)
        if isinstance(payload, dict):
            return bool(payload.get("ready", True))
    except (OSError, ValueError):
        pass
    return True  # legacy restart files are actionable immediately


def _start():
    env = os.environ.copy()
    env["PYTHONPATH"] = CURRENT_LINK + os.pathsep + env.get("PYTHONPATH", "")
    command = GUNICORN_CMD.split()
    log("starting: " + " ".join(command) + " (cwd=" + CURRENT_LINK + ")")
    return subprocess.Popen(command, cwd=CURRENT_LINK, env=env)


def _stop(proc, timeout=25):
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        log("gunicorn did not stop in time; killing")
        proc.kill()
        proc.wait()


def main():
    global _child
    last_target = _target()
    last_restart = _mtime(RESTART_FILE)
    _child = _start()
    while _running:
        time.sleep(0.8)
        if not _running:
            break
        if _child.poll() is not None:
            log(f"gunicorn exited with code {_child.returncode}; restarting")
            time.sleep(0.8)
            if not _running:
                break
            _child = _start()
            last_target = _target()
            last_restart = _mtime(RESTART_FILE)
            continue
        target = _target()
        restart_mtime = _mtime(RESTART_FILE)
        if (target != last_target or restart_mtime > last_restart) and _restart_ready():
            log(f"upgrade detected ({last_target} -> {target}); restarting")
            # Small grace period for the WSGI server to finish the response.
            time.sleep(1.2)
            _stop(_child)
            if not _running:
                break
            _child = _start()
            last_target = _target()
            last_restart = _mtime(RESTART_FILE)
    _stop(_child)


if __name__ == "__main__":
    main()
