#!/usr/bin/env python3
"""Build the runtime Docker image named ``contract-manager_<version>``.

Usage:
    python scripts/build_image.py            # build locally
    python scripts/build_image.py --save     # also save contract-manager_<version>.tar

The image contains only the runtime (Python deps, fonts, LibreOffice); app
code upgrades can be shipped separately as a release zip (scripts/build_release.py).
"""
import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read_version():
    path = os.path.join(ROOT, "VERSION")
    if not os.path.isfile(path):
        return "0.0.0"
    with open(path, encoding="utf-8") as handle:
        return handle.read().strip() or "0.0.0"


def main():
    if shutil.which("docker") is None:
        sys.exit("docker command not found; install Docker or build on a host with Docker.")
    version = read_version()
    image_name = f"contract-manager_{version}"
    tag_name = f"contract-manager:{version}"
    cmd = [
        "docker", "build",
        "--build-arg", f"APP_VERSION={version}",
        "-t", image_name,
        "-t", tag_name,
        ROOT,
    ]
    print("building image:", image_name, "(alias", tag_name + ")")
    subprocess.run(cmd, check=True)
    print(f"built image: {image_name} (also tagged {tag_name})")
    if "--save" in sys.argv:
        tar_path = os.path.join(ROOT, "dist", f"{image_name}.tar")
        os.makedirs(os.path.dirname(tar_path), exist_ok=True)
        print("saving image tar:", tar_path)
        subprocess.run(["docker", "save", "-o", tar_path, image_name], check=True)
        print("saved:", tar_path)


if __name__ == "__main__":
    main()
