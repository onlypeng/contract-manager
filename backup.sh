#!/usr/bin/env bash
# Daily backup of the SQLite database (via online backup API) and uploads.
# Usage: ./backup.sh
# Cron:  0 2 * * * /path/to/contract-manager/backup.sh >> /var/log/contract-backup.log 2>&1
set -euo pipefail

BASE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKUP_DIR="${BACKUP_DIR:-$BASE_DIR/backups}"
RETENTION_DAYS="${RETENTION_DAYS:-30}"
PYTHON="${PYTHON:-python3}"

if ! command -v "$PYTHON" >/dev/null 2>&1; then
  PYTHON="python"
fi

mkdir -p "$BACKUP_DIR"
STAMP="$(date +%Y%m%d_%H%M%S)"
ARCHIVE="$BACKUP_DIR/contract_${STAMP}.tar.gz"
DB_TMP="$BASE_DIR/data/app.online-backup.db"

# Consistent snapshot even while the app is serving requests.
"$PYTHON" - "$BASE_DIR" "$DB_TMP" <<'PY'
import os
import sqlite3
import sys

base, target = sys.argv[1], sys.argv[2]
source = os.path.join(base, "data", "app.db")
if not os.path.exists(source):
    print("No database found; skipping db snapshot.")
    sys.exit(0)
src = sqlite3.connect(source)
dst = sqlite3.connect(target)
with dst:
    src.backup(dst)
dst.close()
src.close()
PY

tar -czf "$ARCHIVE" -C "$BASE_DIR" data/app.online-backup.db uploads
rm -f "$DB_TMP"

# Keep only recent backups.
find "$BACKUP_DIR" -maxdepth 1 -name "contract_*.tar.gz" -mtime "+$RETENTION_DAYS" -delete

echo "Backup created: $ARCHIVE"
