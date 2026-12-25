"""Shared helpers for v2 permission E2E scripts (standalone, no pytest)."""
import json
import os
import sys
import tempfile


def start(prefix):
    tmp = tempfile.mkdtemp(prefix=prefix)
    os.environ["DATABASE_PATH"] = os.path.join(tmp, "test.db")
    os.environ["UPLOAD_FOLDER"] = os.path.join(tmp, "uploads")
    os.environ["SCHEDULER_ENABLED"] = "0"
    os.environ["SEED_AUTO"] = "1"
    os.environ["ADMIN_PASSWORD"] = "Admin@123"
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    if root not in sys.path:
        sys.path.insert(0, root)
    from app import create_app

    app = create_app()
    app.config["TESTING"] = True
    return app, app.test_client()


class Suite:
    def __init__(self, title):
        self.title = title
        self.passed = []
        self.failed = []
        print("=" * 70)
        print(title)
        print("=" * 70)

    @staticmethod
    def jr(resp):
        try:
            return json.loads(resp.data)
        except Exception:
            return {"_raw": resp.data[:300].decode("utf-8", "replace")}

    def data(self, resp):
        return self.jr(resp).get("data") or {}

    def check(self, name, cond, detail=""):
        if cond:
            self.passed.append(name)
            print(f"  [PASS] {name}")
        else:
            self.failed.append((name, detail))
            print(f"  [FAIL] {name} :: {detail}")

    def login(self, client, username, password="Pass@123"):
        r = client.post("/api/auth/login", json={"username": username, "password": password})
        token = (self.jr(r).get("data") or {}).get("token")
        return {"Authorization": "Bearer " + token} if token else None

    def finish(self):
        print("=" * 70)
        print(f"RESULT: {len(self.passed)} passed, {len(self.failed)} failed")
        if self.failed:
            for item in self.failed:
                print("  FAILED:", item)
            sys.exit(1)
