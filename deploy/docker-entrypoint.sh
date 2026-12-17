#!/bin/sh
# Container entrypoint: bootstrap the code volume from the image baseline and
# hand off to the supervisor, which runs gunicorn on the active release.
set -eu

APP_BASELINE="${APP_BASELINE:-/app/baseline}"
APP_RELEASES_DIR="${APP_RELEASES_DIR:-/app/data/releases}"
APP_CURRENT_LINK="${APP_CURRENT_LINK:-/app/current}"
UPGRADE_RESTART_FILE="${UPGRADE_RESTART_FILE:-/app/data/upgrade/restart.request}"

mkdir -p "$APP_RELEASES_DIR" "$(dirname "$UPGRADE_RESTART_FILE")"

pointer=""
if [ -f "$APP_RELEASES_DIR/.current" ]; then
  pointer="$(tr -d '[:space:]' < "$APP_RELEASES_DIR/.current" || true)"
fi

if [ -z "$pointer" ] || [ ! -f "$APP_RELEASES_DIR/$pointer/app/__init__.py" ]; then
  ts="$(date +%Y%m%d%H%M%S)"
  name="bootstrap-$ts"
  dest="$APP_RELEASES_DIR/$name"
  rm -rf "$dest"
  cp -a "$APP_BASELINE" "$dest"
  printf '%s' "$name" > "$APP_RELEASES_DIR/.current.tmp"
  mv "$APP_RELEASES_DIR/.current.tmp" "$APP_RELEASES_DIR/.current"
  pointer="$name"
  echo "[entrypoint] bootstrapped code release $name from image baseline"
fi

ln -sfn "$APP_RELEASES_DIR/$pointer" "$APP_CURRENT_LINK"
echo "[entrypoint] active release: $pointer"

export APP_BASELINE APP_RELEASES_DIR APP_CURRENT_LINK UPGRADE_RESTART_FILE
export APP_UPGRADE_ENABLED="${APP_UPGRADE_ENABLED:-1}"

exec python /app/deploy/supervisor.py
