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
