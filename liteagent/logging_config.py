"""Structured JSON logging with rotating file output and Bearer token redaction."""

from __future__ import annotations

import json
import logging
import re
import sys
from datetime import UTC, datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

_BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9._\-~+/]+=*", re.IGNORECASE)
_STANDARD_ATTRS = frozenset(
    {
        "name",
        "msg",
        "args",
        "levelname",
        "levelno",
        "pathname",
        "filename",
        "module",
        "exc_info",
        "exc_text",
        "stack_info",
        "lineno",
        "funcName",
        "created",
        "msecs",
        "relativeCreated",
        "thread",
        "threadName",
        "processName",
        "process",
        "message",
        "asctime",
        "taskName",
    }
)


class TokenRedactingFilter(logging.Filter):
    """Mask any Bearer token or configured API secret before emitting logs."""

    def __init__(self, secret_tokens: list[str] | None = None) -> None:
        super().__init__()
        self._secrets = [s for s in (secret_tokens or []) if s]

    def _redact(self, value: Any) -> Any:
        if not isinstance(value, str):
            return value
        masked = _BEARER_RE.sub(r"\1[REDACTED]", value)
        for secret in self._secrets:
            if secret in masked:
                masked = masked.replace(secret, "[REDACTED]")
        return masked

    def filter(self, record: logging.LogRecord) -> bool:
        """Redact secrets from log message, args, and extra attributes."""
        if isinstance(record.msg, str):
            record.msg = self._redact(record.msg)
        if record.args:
            if isinstance(record.args, tuple):
                record.args = tuple(self._redact(arg) for arg in record.args)
            elif isinstance(record.args, dict):
                record.args = {k: self._redact(v) for k, v in record.args.items()}
        for key, val in list(record.__dict__.items()):
            if key not in _STANDARD_ATTRS:
                setattr(record, key, self._redact(val))
        return True


class JsonFormatter(logging.Formatter):
    """Format log records as single-line JSON objects."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for key, val in record.__dict__.items():
            if key not in _STANDARD_ATTRS:
                payload[key] = val
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def configure_logging(
    *,
    log_path: Path = Path("data/liteagent.log"),
    level: int = logging.INFO,
    api_token: str | None = None,
) -> logging.Logger:
    """Configure structured JSON logging to stdout and a 5 MB x 3 rotating file."""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    formatter = JsonFormatter()
    token_filter = TokenRedactingFilter([api_token] if api_token else [])

    root = logging.getLogger("liteagent")
    root.setLevel(level)
    root.handlers.clear()
    root.propagate = False

    stream_handler = logging.StreamHandler(sys.stdout)
    stream_handler.setFormatter(formatter)
    stream_handler.addFilter(token_filter)

    file_handler = RotatingFileHandler(
        log_path,
        maxBytes=5 * 1024 * 1024,
        backupCount=3,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)
    file_handler.addFilter(token_filter)

    root.addHandler(stream_handler)
    root.addHandler(file_handler)
    return root
