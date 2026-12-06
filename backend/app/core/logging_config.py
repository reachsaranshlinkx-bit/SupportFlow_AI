"""Shared logging configuration for SupportFlow processes."""

from __future__ import annotations

import json
import logging
import math
import re
import sys
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

_STANDARD_LOG_RECORD_ATTRS: frozenset[str] = frozenset(
    {
        "args",
        "asctime",
        "created",
        "exc_info",
        "exc_text",
        "filename",
        "funcName",
        "levelname",
        "levelno",
        "lineno",
        "module",
        "msecs",
        "message",
        "msg",
        "name",
        "pathname",
        "process",
        "processName",
        "relativeCreated",
        "stack_info",
        "taskName",
        "thread",
        "threadName",
    }
)

_SENSITIVE_KEY_MARKERS: tuple[str, ...] = (
    "password",
    "passwd",
    "secret",
    "token",
    "api_key",
    "apikey",
    "authorization",
    "cookie",
    "credential",
    "private_key",
    "database_url",
    "redis_url",
    "document_content",
)

_RESERVED_PAYLOAD_KEYS: frozenset[str] = frozenset(
    {
        "timestamp",
        "level",
        "logger",
        "message",
        "exception",
        "stack_info",
    }
)

_URL_CREDENTIALS_RE = re.compile(r"([a-zA-Z][a-zA-Z0-9+.-]*://)([^/\s:@]*):([^@\s/]+)@")
_HEADER_SECRET_RE = re.compile(
    r"(?i)\b(?P<header>proxy-authorization|authorization|set-cookie|cookie|x-api-key)"
    r"\s*:\s*"
    r"(?:(?!\s+[a-z][a-z0-9_-]*\s*:\s*)[^\r\n])+"
)
_AUTH_KV_SECRET_RE = re.compile(
    r"(?i)(?P<prefix>[\"']?\b(?:proxy[-_]?)?authorization\b[\"']?\s*=\s*)"
    r"(?:(?P<quote>[\"'])(?:\\.|[^\"'\\])*(?P=quote)|"
    r"[a-z][a-z0-9_-]*\s+[^\s,;}\]]+|[^\s,;}\]]+)"
)
_AUTH_SCHEME_RE = re.compile(r"(?i)\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=-]+")
_KEY_VALUE_SECRET_RE = re.compile(
    r"(?i)(?P<prefix>[\"']?\b(?:password|passwd|secret|api[-_]?key|"
    r"access[-_]?token|refresh[-_]?token|id[-_]?token|token|"
    r"private[-_]?key|client[-_]?secret|credential)\b[\"']?\s*[=:]\s*)"
    r"(?:(?P<quote>[\"'])(?:\\.|[^\"'\\])*(?P=quote)|[^\s,;}\]]+)"
)


def sanitize_log_text(text: str) -> str:
    """Redact common credential patterns from free-form log text."""
    redacted = _URL_CREDENTIALS_RE.sub(r"\1\2:[REDACTED]@", text)
    redacted = _HEADER_SECRET_RE.sub(r"\g<header>: [REDACTED]", redacted)
    redacted = _AUTH_KV_SECRET_RE.sub(r"\g<prefix>[REDACTED]", redacted)
    redacted = _AUTH_SCHEME_RE.sub(r"\1 [REDACTED]", redacted)
    redacted = _KEY_VALUE_SECRET_RE.sub(r"\g<prefix>[REDACTED]", redacted)
    return redacted


def _is_sensitive_key(key: str) -> bool:
    normalized = key.lower().replace("-", "_")
    return any(marker in normalized for marker in _SENSITIVE_KEY_MARKERS)


def _sanitize_log_value(value: Any, *, key: str | None = None) -> Any:
    if key is not None and _is_sensitive_key(key):
        return "[REDACTED]"

    if value is None or isinstance(value, (bool, int)):
        return value

    if isinstance(value, str):
        return sanitize_log_text(value)

    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)

    if isinstance(value, UUID):
        return str(value)

    if isinstance(value, datetime):
        if value.tzinfo is not None and value.utcoffset() is not None:
            return (
                value.astimezone(UTC)
                .isoformat(timespec="milliseconds")
                .replace("+00:00", "Z")
            )
        return value.isoformat()

    if isinstance(value, Mapping):
        return {str(k): _sanitize_log_value(v, key=str(k)) for k, v in value.items()}

    if isinstance(value, (list, tuple, set, frozenset)):
        return [_sanitize_log_value(item) for item in value]

    try:
        return sanitize_log_text(str(value))
    except Exception:  # noqa: BLE001
        return f"<{type(value).__name__}>"


class StructuredJsonFormatter(logging.Formatter):
    """Format log records as single-line structured JSON with safe extra fields."""

    def format(self, record: logging.LogRecord) -> str:
        timestamp = (
            datetime.fromtimestamp(record.created, tz=UTC)
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z")
        )

        payload: dict[str, Any] = {
            "timestamp": timestamp,
            "level": record.levelname,
            "logger": record.name,
            "message": sanitize_log_text(record.getMessage()),
        }

        for key, value in record.__dict__.items():
            if key in _STANDARD_LOG_RECORD_ATTRS or key in _RESERVED_PAYLOAD_KEYS:
                continue
            if key.startswith("_"):
                continue
            payload[key] = _sanitize_log_value(value, key=key)

        if record.exc_info:
            payload["exception"] = sanitize_log_text(
                self.formatException(record.exc_info)
            )

        if record.stack_info:
            payload["stack_info"] = sanitize_log_text(
                self.formatStack(record.stack_info)
            )

        return json.dumps(
            payload,
            ensure_ascii=False,
            separators=(",", ":"),
        )


def configure_logging(*, debug: bool = False) -> None:
    """Configure structured JSON logging on stdout when no root handlers exist.

    Uses ``logging.basicConfig()`` without ``force=True``:
    - When the root logger has no handlers (such as the standalone archive
      worker or a clean API process), installs a single stdout
      ``StreamHandler`` formatted with ``StructuredJsonFormatter``.
    - When the root logger already has handlers (such as pytest's ``caplog``
      or a pre-configured server runner), existing handlers are preserved
      without destruction or duplication; external handlers keep their own
      configured formatter.
    """
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(StructuredJsonFormatter())

    logging.basicConfig(
        level=logging.DEBUG if debug else logging.INFO,
        handlers=[handler],
    )


__all__ = [
    "StructuredJsonFormatter",
    "configure_logging",
    "sanitize_log_text",
]
