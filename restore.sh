#!/usr/bin/env bash
# Restore a backup produced by backup.sh.
#
# Usage:
#   ./restore.sh backups/contract_20261215_020000.tar.gz
#   TARGET_DIR=/srv/cm RESTORE_UPLOADS=1 ./restore.sh <archive>
#
# Safety:
#   - Verifies the archive's SQLite integrity before touching any live file.
#   - Refuses to overwrite an existing database unless FORCE=1.
#   - When overwriting, keeps the current database as data/app.pre-restore.db.
set -euo pipefail

ARCHIVE="${1:-}"
if [ -z "$ARCHIVE" ] || [ ! -f "$ARCHIVE" ]; then
  echo "Usage: $0 <backup.tar.gz>" >&2
  exit 2
fi

BASE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TARGET_DIR="${TARGET_DIR:-$BASE_DIR}"
RESTORE_UPLOADS="${RESTORE_UPLOADS:-0}"
FORCE="${FORCE:-0}"
PYTHON="${PYTHON:-python3}"
if ! command -v "$PYTHON" >/dev/null 2>&1; then PYTHON="python"; fi

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

# Only extract the pieces we need, never arbitrary paths from the archive.
tar -xzf "$ARCHIVE" -C "$WORK" data/app.online-backup.db
if [ "$RESTORE_UPLOADS" = "1" ]; then
  tar -xzf "$ARCHIVE" -C "$WORK" uploads
fi

SNAPSHOT="$WORK/data/app.online-backup.db"
if [ ! -f "$SNAPSHOT" ]; then
  echo "Archive does not contain a database snapshot." >&2
  exit 3
fi

# Integrity check before any live file is touched.
"$PYTHON" - "$SNAPSHOT" <<'PY'
import sqlite3, sys
path = sys.argv[1]
conn = sqlite3.connect(path)
result = conn.execute("PRAGMA integrity_check").fetchone()[0]
conn.close()
if result != "ok":
    print("Database integrity check failed:", result)
    raise SystemExit(4)
print("Integrity check: ok")
PY

mkdir -p "$TARGET_DIR/data"
TARGET_DB="$TARGET_DIR/data/app.db"
if [ -e "$TARGET_DB" ] && [ "$FORCE" != "1" ]; then
  echo "Refusing to overwrite $TARGET_DB (set FORCE=1 to allow)." >&2
  exit 5
fi
if [ -e "$TARGET_DB" ]; then
  cp -p "$TARGET_DB" "$TARGET_DIR/data/app.pre-restore.db"
  echo "Existing database saved to data/app.pre-restore.db"
fi

cp "$SNAPSHOT" "$TARGET_DB"
if [ "$RESTORE_UPLOADS" = "1" ]; then
  cp -a "$WORK/uploads/." "$TARGET_DIR/uploads/"
fi

echo "Restore complete: $TARGET_DB"
