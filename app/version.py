"""Application version read from the VERSION file at the code root."""
import os

CODE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read_version():
    try:
        with open(os.path.join(CODE_ROOT, "VERSION"), encoding="utf-8") as handle:
            value = handle.read().strip()
            return value or "0.0.0"
    except OSError:
        return "0.0.0"


APP_VERSION = read_version()
