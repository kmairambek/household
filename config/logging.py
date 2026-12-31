"""Allowlisted JSON logs: diagnostic metadata only, never arbitrary log messages."""

import json
import logging
import math
import re
from datetime import datetime, timezone
from uuid import UUID

FIELDS = ("request_id", "method", "path", "status", "duration_ms", "household", "member", "source")
METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS", "OTHER"}
SOURCES = {"api", "worker", "webhook", "telegram", "system"}


def safe_uuid(value):
    try:
        return str(UUID(value)) if isinstance(value, str) else None
    except (ValueError, AttributeError):
        return None


def safe_metadata(values):
    result = {key: None for key in FIELDS}
    for key in ("request_id", "household"):
        result[key] = safe_uuid(values.get(key))
    if values.get("method") in METHODS:
        result["method"] = values["method"]
    path = values.get("path")
    if isinstance(path, str) and len(path) <= 160 and re.fullmatch(r"/[a-zA-Z0-9_/{}/:-]*", path):
        result["path"] = path
    if type(values.get("status")) is int and 100 <= values["status"] <= 599:
        result["status"] = values["status"]
    if type(values.get("duration_ms")) in (int, float) and math.isfinite(values["duration_ms"]):
        result["duration_ms"] = round(max(0, values["duration_ms"]), 3)
    if type(values.get("member")) is int and values["member"] > 0:
        result["member"] = values["member"]
    if values.get("source") in SOURCES:
        result["source"] = values["source"]
    return result


class JSONFormatter(logging.Formatter):
    def format(self, record):
        # Never call getMessage()/formatException(): even a library exception's
        # message, SQL, or URL may contain a token, a prompt, or record values.
        event = getattr(record, "safe_event", None)
        if not isinstance(event, str) or not re.fullmatch(r"[a-z][a-z0-9_.]{0,63}", event):
            event = "external_log"
        logger = record.name if re.fullmatch(r"[A-Za-z0-9_.]{1,100}", record.name) else "external"
        return json.dumps(
            {
                "ts": datetime.fromtimestamp(record.created, timezone.utc).isoformat(),
                "level": record.levelname,
                "logger": logger,
                "event": event,
                **safe_metadata(getattr(record, "safe_fields", {})),
            },
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        )


LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"json": {"()": "config.logging.JSONFormatter"}},
    "handlers": {
        "console": {"class": "logging.StreamHandler", "stream": "ext://sys.stdout", "formatter": "json"}
    },
    "root": {"handlers": ["console"], "level": "INFO"},
    "loggers": {
        "django": {"handlers": ["console"], "level": "WARNING", "propagate": False},
        "django.server": {"handlers": ["console"], "level": "WARNING", "propagate": False},
        "django_bolt": {"handlers": ["console"], "level": "WARNING", "propagate": False},
        "httpx": {"handlers": ["console"], "level": "WARNING", "propagate": False},
        "httpcore": {"handlers": ["console"], "level": "WARNING", "propagate": False},
        "household": {"handlers": ["console"], "level": "INFO", "propagate": False},
    },
}
