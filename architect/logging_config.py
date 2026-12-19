"""Structured, secret-redacted JSON logging for service and scheduler events."""
import json
import logging
import re
from datetime import datetime, timezone


_SECRET = re.compile(
    r"(?i)(authorization|api[_-]?key|token|secret|password)\\s*[:=]\\s*([^\\s,;]+)"
)


def _redact(value):
    return _SECRET.sub(lambda match: match.group(1) + "=[REDACTED]", str(value))


class JSONLogFormatter(logging.Formatter):
    def format(self, record):
        payload = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": _redact(record.getMessage()),
        }
        request_id = getattr(record, "request_id", None)
        if request_id:
            payload["request_id"] = str(request_id)
        if record.exc_info:
            payload["exception"] = _redact(self.formatException(record.exc_info))[:4000]
        return json.dumps(payload, sort_keys=True, separators=(",", ":"))


def configure_json_logging(level=None):
    root = logging.getLogger()
    if any(isinstance(handler.formatter, JSONLogFormatter) for handler in root.handlers):
        return
    for handler in list(root.handlers):
        root.removeHandler(handler)
    handler = logging.StreamHandler()
    handler.setFormatter(JSONLogFormatter())
    root.addHandler(handler)
    root.setLevel(level or logging.INFO)
