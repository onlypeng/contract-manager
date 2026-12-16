"""Structured logging setup.

Two output formats:

* ``text`` (default) — human-readable lines for local development.
* ``json`` — one JSON object per record with timestamp/level/logger/message,
  suitable for log aggregation (json-file Docker driver, ELK, Loki, ...).

Configure with ``LOG_FORMAT=json`` and ``LOG_LEVEL=INFO`` environment variables.
Request IDs are not included because the app is behind arbitrary proxies; the
audit trail in ``operation_log`` remains the authoritative business log.
"""
import json
import logging
import re
import sys
from datetime import datetime, timezone

_TOKEN_IN_URL = re.compile(r"([?&]token=)[^&\s\"'<>]+")


def redact_tokens(text):
    """Mask any accidental ``?token=`` values before they reach log storage."""
    if not isinstance(text, str):
        return text
    return _TOKEN_IN_URL.sub(r"\1***", text)


class RedactTokenFilter(logging.Filter):
    def filter(self, record):
        try:
            message = record.getMessage()
            cleaned = redact_tokens(message)
            if cleaned != message:
                record.msg = cleaned
                record.args = ()
            for key in ("path", "message"):
                value = getattr(record, key, None)
                if isinstance(value, str):
                    setattr(record, key, redact_tokens(value))
        except Exception:
            pass
        return True


class JsonFormatter(logging.Formatter):
    def format(self, record):
        payload = {
            "ts": datetime.fromtimestamp(record.created, timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        for key in ("method", "path", "status", "user_id", "contract_id"):
            value = getattr(record, key, None)
            if value is not None:
                payload[key] = value
        return json.dumps(payload, ensure_ascii=False)


def configure_logging(app):
    """Attach a JSON or text formatter to the root handler once."""
    fmt = (app.config.get("LOG_FORMAT") or "text").lower()
    level = (app.config.get("LOG_LEVEL") or "INFO").upper()
    root = logging.getLogger()
    level_value = getattr(logging, level, logging.INFO)
    root.setLevel(level_value)
    app.logger.setLevel(level_value)

    if fmt == "json":
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(JsonFormatter())
        handler.addFilter(RedactTokenFilter())
        # Replace Flask's default handler to avoid duplicate plain lines.
        root.handlers = [handler]
    else:
        for handler in root.handlers:
            handler.setFormatter(logging.Formatter(
                "%(asctime)s %(levelname)s in %(name)s: %(message)s"
            ))
            if not any(isinstance(f, RedactTokenFilter) for f in handler.filters):
                handler.addFilter(RedactTokenFilter())
    return root
