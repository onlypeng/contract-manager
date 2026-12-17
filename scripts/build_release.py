#!/usr/bin/env python3
"""Build an in-app upgrade package (zip) without rebuilding the Docker image.

Usage:
    python scripts/build_release.py

Output:
    dist/contract-manager-release-<VERSION>.zip

The package contains only application code and the built SPA:
    app/, web/dist/, wsgi.py, config.py, VERSION, approval_chains.json,
    requirements.txt

Upload it on the 系统升级 page. The deployed image keeps Python dependencies,
fonts and LibreOffice; only the code volume changes and gunicorn restarts on
the new release automatically.
"""
import os
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT_FILES = (
    "wsgi.py",
    "config.py",
    "VERSION",
    "approval_chains.json",
    "requirements.txt",
)


def iter_payload():
    for name in ROOT_FILES:
        path = os.path.join(ROOT, name)
        if os.path.isfile(path):
            yield path, name
    app_dir = os.path.join(ROOT, "app")
    for current, dirs, files in os.walk(app_dir):
        dirs[:] = sorted(d for d in dirs if d != "__pycache__")
        for filename in sorted(files):
            if filename.endswith((".pyc", ".pyo")):
                continue
            path = os.path.join(current, filename)
            yield path, os.path.relpath(path, ROOT).replace("\\", "/")
    dist_dir = os.path.join(ROOT, "web", "dist")
    if not os.path.isfile(os.path.join(dist_dir, "index.html")):
        sys.exit(
            "web/dist/index.html not found. Build the frontend first: "
            "cd web && npm run build"
        )
    for current, dirs, files in os.walk(dist_dir):
        dirs[:] = sorted(dirs)
        for filename in sorted(files):
            path = os.path.join(current, filename)
            yield path, os.path.relpath(path, ROOT).replace("\\", "/")


def main():
    version_file = os.path.join(ROOT, "VERSION")
    version = (
        open(version_file, encoding="utf-8").read().strip()
        if os.path.isfile(version_file) else "0.0.0"
    )
    out_dir = os.path.join(ROOT, "dist")
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, f"contract-manager-release-{version}.zip")
    count = 0
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as archive:
        for path, arc_name in iter_payload():
            archive.write(path, arc_name)
            count += 1
    size_mb = os.path.getsize(out_path) / (1024 * 1024)
    print(f"built {out_path}")
    print(f"version: {version}, files: {count}, size: {size_mb:.2f} MB")


if __name__ == "__main__":
    main()
