"""Shared pytest setup: isolate the database so unit tests never touch real data."""
import os
import tempfile

TMP = tempfile.mkdtemp(prefix="cm-unit-")
os.environ.setdefault("DATABASE_PATH", os.path.join(TMP, "test.db"))
os.environ.setdefault("UPLOAD_FOLDER", os.path.join(TMP, "uploads"))
os.environ.setdefault("SCHEDULER_ENABLED", "0")
os.environ.setdefault("SEED_AUTO", "0")
