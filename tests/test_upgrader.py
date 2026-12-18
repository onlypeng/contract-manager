"""Unit tests for the GitHub release feed parsing in app.upgrader."""
import hashlib
import json

import pytest
from flask import Flask

from app import upgrader

DIGEST = "a" * 64


def _app():
    app = Flask("cm-upgrader-test")
    app.config["UPDATE_FEED_URL"] = "https://api.github.com/releases/latest"
    app.config["UPDATE_GITHUB_TOKEN"] = ""
    app.config["UPDATE_CHECK_TIMEOUT"] = 5
    return app


def _github_payload():
    return {
        "tag_name": "v2.5.3",
        "name": "v2.5.3",
        "url": "https://api.github.com/repos/onlypeng/contract-manager/releases/1",
        "assets": [
            {
                "name": "contract-manager-release-2.5.3.zip",
                "browser_download_url": "https://github.com/x/releases/download/v2.5.3/contract-manager-release-2.5.3.zip",
                "size": 12345,
                "digest": f"sha256:{DIGEST}",
            },
            {
                "name": "contract-manager-release-2.5.3.zip.sha256",
                "browser_download_url": "https://github.com/x/releases/download/v2.5.3/contract-manager-release-2.5.3.zip.sha256",
            },
        ],
    }


def test_github_feed_uses_asset_download_url_not_api_url(monkeypatch):
    payload = _github_payload()
    monkeypatch.setattr(
        upgrader, "_fetch_bytes",
        lambda url, **kw: json.dumps(payload).encode("utf-8"),
    )
    with _app().app_context():
        latest = upgrader.fetch_latest_release()
    assert latest["version"] == "2.5.3"
    assert latest["download_url"].startswith("https://github.com/")
    assert latest["download_url"].endswith("contract-manager-release-2.5.3.zip")
    assert latest["sha256"] == DIGEST
    assert latest["size"] == 12345


def test_github_feed_reads_checksum_asset_when_digest_missing(monkeypatch):
    payload = _github_payload()
    payload["assets"][0].pop("digest")
    asset_json = json.dumps(payload).encode("utf-8")
    checksum = f"{DIGEST}  contract-manager-release-2.5.3.zip\n".encode("utf-8")

    def fake_fetch(url, **kw):
        if url.endswith(".sha256"):
            return checksum
        return asset_json

    monkeypatch.setattr(upgrader, "_fetch_bytes", fake_fetch)
    with _app().app_context():
        latest = upgrader.fetch_latest_release()
    assert latest["sha256"] == DIGEST
    assert latest["download_url"].endswith(".zip")


def test_custom_manifest_feed_supported(monkeypatch):
    manifest = {
        "version": "2.5.3",
        "download_url": "https://example.com/release.zip",
        "sha256": DIGEST,
        "notes": "fix",
    }
    monkeypatch.setattr(
        upgrader, "_fetch_bytes",
        lambda url, **kw: json.dumps(manifest).encode("utf-8"),
    )
    with _app().app_context():
        latest = upgrader.fetch_latest_release()
    assert latest["download_url"] == "https://example.com/release.zip"
    assert latest["sha256"] == DIGEST


def test_mark_restart_ready_is_idempotent(tmp_path):
    app = _app()
    restart = tmp_path / "restart.request"
    restart.write_text(
        json.dumps({"version": "2.5.4", "ready": False}), encoding="utf-8"
    )
    app.config["UPGRADE_RESTART_FILE"] = str(restart)
    with app.app_context():
        upgrader.mark_restart_ready()
        upgrader.mark_restart_ready()
    payload = json.loads(restart.read_text(encoding="utf-8"))
    assert payload["ready"] is True
    assert payload["version"] == "2.5.4"


def test_download_package_records_actual_sha256(tmp_path, monkeypatch):
    body = b"PK\x03\x04fake-zip-bytes"
    expected = hashlib.sha256(body).hexdigest()

    class FakeResponse:
        def __init__(self):
            self._chunks = [body[:4], body[4:], b""]

        def read(self, _size=-1):
            return self._chunks.pop(0)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(upgrader.urllib.request, "urlopen", lambda *a, **k: FakeResponse())
    dest = tmp_path / "pkg.zip"
    total, digest = upgrader._download_package("https://example.com/release.zip", str(dest))
    assert total == len(body)
    assert digest == expected
    assert dest.read_bytes() == body


# ---------------------------------------------------------------------------
# Proxy settings, database change fingerprinting and restore assessment
# ---------------------------------------------------------------------------
import sqlite3  # noqa: E402


def _configured_app(tmp_path):
    releases = tmp_path / "releases"
    releases.mkdir(exist_ok=True)
    app = _app()
    app.config.update(
        APP_UPGRADE_ENABLED=True,
        APP_RELEASES_DIR=str(releases),
        APP_CURRENT_LINK=str(tmp_path / "current"),
        UPGRADE_RESTART_FILE=str(tmp_path / "upgrade" / "restart.request"),
        DATABASE=str(tmp_path / "app.db"),
        UPDATE_PROXY="",
        UPDATE_GITHUB_PROXY="",
    )
    return app


def test_upgrade_settings_roundtrip_and_github_proxy(tmp_path):
    app = _configured_app(tmp_path)
    with app.app_context():
        saved = upgrader.save_upgrade_settings({
            "proxy": "http://127.0.0.1:7890",
            "github_proxy": "https://ghproxy.net",
        })
        assert saved["proxy"] == "http://127.0.0.1:7890"
        assert saved["github_proxy"] == "https://ghproxy.net/"
        assert upgrader.read_upgrade_settings()["source"] == "saved"
        assert upgrader._proxied_url(
            "https://github.com/x/releases/download/v1/pkg.zip"
        ) == "https://ghproxy.net/https://github.com/x/releases/download/v1/pkg.zip"
        assert upgrader._proxied_url("https://example.com/pkg.zip") == "https://example.com/pkg.zip"
        empty = upgrader.save_upgrade_settings({"proxy": "", "github_proxy": ""})
        assert empty["proxy"] == "" and empty["github_proxy"] == ""


def test_upgrade_settings_reject_invalid_proxy(tmp_path):
    app = _configured_app(tmp_path)
    with app.app_context():
        with pytest.raises(upgrader.UpgradeError):
            upgrader.save_upgrade_settings({"proxy": "127.0.0.1:7890"})
        with pytest.raises(upgrader.UpgradeError):
            upgrader.save_upgrade_settings({"github_proxy": "ftp://example.com/"})


def test_database_fingerprint_detects_schema_and_data_changes(tmp_path):
    db = tmp_path / "fp.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, name TEXT)")
    conn.execute("INSERT INTO t (name) VALUES ('a')")
    conn.commit()
    conn.close()
    fp1 = upgrader._database_fingerprint(str(db))
    assert fp1["tables"] == 1 and fp1["rows"] == 1
    fp_same = upgrader._database_fingerprint(str(db))
    assert fp_same["data_hash"] == fp1["data_hash"]

    conn = sqlite3.connect(db)
    conn.execute("INSERT INTO t (name) VALUES ('b')")
    conn.commit()
    conn.close()
    fp2 = upgrader._database_fingerprint(str(db))
    changed, schema, data = upgrader._fingerprint_diff(fp1, fp2)
    assert changed and not schema and data

    conn = sqlite3.connect(db)
    conn.execute("ALTER TABLE t ADD COLUMN note TEXT")
    conn.commit()
    conn.close()
    fp3 = upgrader._database_fingerprint(str(db))
    changed, schema, data = upgrader._fingerprint_diff(fp2, fp3)
    assert changed and schema


def _create_simple_db(path, rows):
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, name TEXT)")
    conn.executemany("INSERT INTO t (name) VALUES (?)", [(row,) for row in rows])
    conn.commit()
    conn.close()


def test_restore_plan_judges_data_loss(tmp_path):
    app = _configured_app(tmp_path)
    releases = tmp_path / "releases"
    for name, version in (("old-1", "2.9.0"), ("new-1", "2.9.1")):
        target = releases / name
        (target / "app").mkdir(parents=True, exist_ok=True)
        (target / "app" / "__init__.py").write_text("", encoding="utf-8")
        (target / "VERSION").write_text(version, encoding="utf-8")
    (releases / ".current").write_text("new-1", encoding="utf-8")

    backup = tmp_path / "backup-old.db"
    _create_simple_db(backup, ["a"])
    db_path = tmp_path / "app.db"
    _create_simple_db(db_path, ["a", "b"])
    app.config["DATABASE"] = str(db_path)

    with app.app_context():
        # The upgrade recorded the post-upgrade database state (a + b).
        fp_after_upgrade = upgrader._database_fingerprint(str(db_path))
        history = [{
            "version": "2.9.1", "from_version": "2.9.0", "release": "new-1",
            "from_release": "old-1", "backup": str(backup), "db_changed": True,
            "db_fingerprint": fp_after_upgrade,
        }]
        state_dir = tmp_path / "upgrade"
        state_dir.mkdir(exist_ok=True)
        (state_dir / "history.json").write_text(json.dumps(history), encoding="utf-8")
        plan = upgrader._build_restore_plan(str(releases), "old-1")
        assert plan["restore_db"] is True
        assert plan["db_changed_since"] is True
        # Current database matches the post-upgrade state: only the migration
        # is reverted, no business data was added since -> not a data loss.
        assert plan["data_loss"] is False

        # A business row added after the upgrade would be discarded.
        conn = sqlite3.connect(db_path)
        conn.execute("INSERT INTO t (name) VALUES ('c')")
        conn.commit()
        conn.close()
        plan2 = upgrader._build_restore_plan(str(releases), "old-1")
        assert plan2["data_loss"] is True
        assert "丢失" in plan2["message"]
