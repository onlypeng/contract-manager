"""Backup/restore drill: create a real backup, restore it, verify data.

Run:  python tests/e2e/test_backup_restore.py
Uses isolated temp dirs; never touches data/app.db.
"""
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def find_bash():
    """Locate a real bash.exe, skipping any wsl.exe shim on PATH."""
    for candidate in shutil.which("bash", path=os.environ.get("PATH", "")), "/usr/bin/bash":
        if not candidate:
            continue
        real = os.path.realpath(candidate)
        if "wsl" in os.path.basename(real).lower():
            continue
        return candidate
    return "bash"


BASH = find_bash()


def posix(path):
    """Convert a Windows path to the POSIX form Git Bash tools understand."""
    path = path.replace("\\", "/")
    if len(path) >= 2 and path[1] == ":":
        drive = chr(ord(path[0].lower()))
        path = "/" + drive + path[2:]
    return path
PASS, FAIL = [], []


def check(name, cond, detail=""):
    if cond:
        PASS.append(name)
        print(f"  [PASS] {name}")
    else:
        FAIL.append((name, detail))
        print(f"  [FAIL] {name} :: {detail}")


print("=" * 70)
print("CONTRACT MANAGER — BACKUP/RESTORE DRILL")
print("=" * 70)

base = tempfile.mkdtemp(prefix="cm-backup-base-")
target = tempfile.mkdtemp(prefix="cm-backup-target-")
backups = os.path.join(base, "backups")
os.makedirs(os.path.join(base, "data"))
os.makedirs(os.path.join(base, "uploads", "1"))
with open(os.path.join(base, "uploads", "1", "sample.txt"), "w", encoding="utf-8") as f:
    f.write("fixture")

# Seed a fixture database with a marker row.
db_path = os.path.join(base, "data", "app.db")
conn = sqlite3.connect(db_path)
conn.execute("CREATE TABLE marker (id INTEGER PRIMARY KEY, note TEXT)")
conn.execute("INSERT INTO marker (note) VALUES (?)", ("restore-drill-ok",))
conn.commit()
conn.close()

# Copy scripts into the fixture base so BASE_DIR resolves there.
shutil.copy(os.path.join(ROOT, "backup.sh"), os.path.join(base, "backup.sh"))
shutil.copy(os.path.join(ROOT, "restore.sh"), os.path.join(base, "restore.sh"))

env = dict(os.environ, BACKUP_DIR=posix(backups), PYTHON=posix(sys.executable))
r = subprocess.run([BASH, posix(os.path.join(base, "backup.sh"))], env=env,
                   capture_output=True, text=True)
check("backup.sh succeeds", r.returncode == 0, r.stderr[-300:])
archives = [f for f in os.listdir(backups) if f.endswith(".tar.gz")] if os.path.isdir(backups) else []
check("backup archive created", len(archives) == 1, str(archives))
archive = os.path.join(backups, archives[0]) if archives else ""

if archive:
    # Restore into empty target.
    env2 = dict(env, TARGET_DIR=posix(target), RESTORE_UPLOADS="1")
    r = subprocess.run([BASH, posix(os.path.join(base, "restore.sh")), posix(archive)],
                       env=env2, capture_output=True, text=True)
    check("restore.sh succeeds", r.returncode == 0, r.stderr[-300:])
    restored = os.path.join(target, "data", "app.db")
    check("restored db exists", os.path.isfile(restored))
    if os.path.isfile(restored):
        c = sqlite3.connect(restored)
        integ = c.execute("PRAGMA integrity_check").fetchone()[0]
        note = c.execute("SELECT note FROM marker WHERE id=1").fetchone()
        c.close()
        check("restored db integrity ok", integ == "ok", integ)
        check("restored data matches", note == ("restore-drill-ok",), str(note))
    check("restored uploads present",
          os.path.isfile(os.path.join(target, "uploads", "1", "sample.txt")))

    # Guard: refuse to overwrite existing DB without FORCE.
    r = subprocess.run([BASH, posix(os.path.join(base, "restore.sh")), posix(archive)],
                       env=dict(env2, FORCE="0"), capture_output=True, text=True)
    check("restore refuses overwrite without FORCE", r.returncode == 5, r.stderr[-200:])

print("\n" + "=" * 70)
print(f"RESULT: {len(PASS)} passed, {len(FAIL)} failed")
print("=" * 70)
for name, detail in FAIL:
    print(f"  FAILED: {name} :: {detail}")

shutil.rmtree(base, ignore_errors=True)
shutil.rmtree(target, ignore_errors=True)
raise SystemExit(1 if FAIL else 0)
