"""Fail-safe observability metrics and structured logging helpers for upload recovery.

Uses Python standard library primitives with bounded-cardinality labels and strict
secret/PII redaction so monitoring never breaks upload or recovery transactions.
"""

from __future__ import annotations

import logging
import re
import threading
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger("supportflow.knowledge_upload.observability")

ALLOWED_LABEL_KEYS = frozenset(
    {
        "action",
        "component",
        "error_class",
        "outcome",
        "role",
        "status",
    }
)

_URL_SECRET_RE = re.compile(
    r"(?:postgresql(?:\+\w+)?|postgres|redis|rediss)://[^\s'\"`]+",
    re.IGNORECASE,
)
_BEARER_RE = re.compile(r"Bearer\s+[A-Za-z0-9\-._~+/]+=*", re.IGNORECASE)
_KV_SECRET_RE = re.compile(
    r"(?i)(password|passwd|secret|access_token|refresh_token|api_key)\s*[:=]\s*\S+"
)
_RAW_STORAGE_KEY_RE = re.compile(r"\b([a-z0-9][a-z0-9_-]{0,63})/([a-f0-9]{32})\b")


def redact_storage_key(storage_key: str) -> str:
    """Return a redacted operational representation of a storage key."""

    if "/" in storage_key:
        namespace, obj = storage_key.split("/", 1)
    else:
        namespace, obj = "", storage_key

    if len(obj) > 10:
        masked = f"{obj[:6]}...{obj[-4:]}"
    elif len(obj) > 4:
        masked = f"{obj[:2]}...{obj[-2:]}"
    else:
        masked = "***"
    return f"{namespace}/{masked}" if namespace else masked


def sanitize_log_text(value: str) -> str:
    """Redact credentials, connection URLs, and raw storage keys from log strings."""

    cleaned = _URL_SECRET_RE.sub("[REDACTED_URL]", value)
    cleaned = _BEARER_RE.sub("Bearer [REDACTED]", cleaned)
    cleaned = _KV_SECRET_RE.sub(lambda m: f"{m.group(1)}=[REDACTED]", cleaned)
    cleaned = _RAW_STORAGE_KEY_RE.sub(
        lambda m: redact_storage_key(f"{m.group(1)}/{m.group(2)}"),
        cleaned,
    )
    return cleaned


def build_structured_log_extra(
    *,
    event_name: str,
    operation_id: str | None = None,
    status_transition: str | None = None,
    attempt_count: int | None = None,
    retry_reason: str | None = None,
    worker_outcome: str | None = None,
    error_classification: str | None = None,
    execution_duration_ms: float | None = None,
    redacted_storage_key: str | None = None,
) -> dict[str, Any]:
    """Build bounded, redacted structured logging fields for upload/recovery events."""

    extra: dict[str, Any] = {"event_name": event_name}
    if operation_id is not None:
        extra["operation_id"] = operation_id
    if status_transition is not None:
        extra["status_transition"] = status_transition
    if attempt_count is not None:
        extra["attempt_count"] = attempt_count
    if retry_reason is not None:
        extra["retry_reason"] = sanitize_log_text(retry_reason)[:128]
    if worker_outcome is not None:
        extra["worker_outcome"] = worker_outcome
    if error_classification is not None:
        extra["error_classification"] = sanitize_log_text(error_classification)[:128]
    if execution_duration_ms is not None:
        extra["execution_duration_ms"] = round(max(0.0, execution_duration_ms), 2)
    if redacted_storage_key is not None:
        extra["redacted_storage_key"] = redact_storage_key(redacted_storage_key)
    return extra


def log_structured_event(
    target_logger: logging.Logger,
    level: int,
    message: str,
    *,
    event_name: str,
    operation_id: str | None = None,
    status_transition: str | None = None,
    attempt_count: int | None = None,
    retry_reason: str | None = None,
    worker_outcome: str | None = None,
    error_classification: str | None = None,
    execution_duration_ms: float | None = None,
    redacted_storage_key: str | None = None,
) -> None:
    """Emit a fail-safe structured log record without leaking sensitive values."""

    try:
        extra = build_structured_log_extra(
            event_name=event_name,
            operation_id=operation_id,
            status_transition=status_transition,
            attempt_count=attempt_count,
            retry_reason=retry_reason,
            worker_outcome=worker_outcome,
            error_classification=error_classification,
            execution_duration_ms=execution_duration_ms,
            redacted_storage_key=redacted_storage_key,
        )
        target_logger.log(level, sanitize_log_text(message), extra=extra)
    except Exception:  # noqa: BLE001, S110
        pass


def _validate_labels(labels: dict[str, str] | None) -> tuple[tuple[str, str], ...]:
    if not labels:
        return ()
    filtered: list[tuple[str, str]] = []
    for key in sorted(labels):
        if key not in ALLOWED_LABEL_KEYS:
            raise ValueError(
                f"Metric label {key!r} is not in ALLOWED_LABEL_KEYS; "
                "high-cardinality labels are prohibited."
            )
        filtered.append((key, str(labels[key])[:64]))
    return tuple(filtered)


@dataclass(frozen=True, slots=True)
class DurationSummary:
    """Bounded summary statistics for duration observations."""

    count: int
    total_seconds: float
    min_seconds: float
    max_seconds: float
    last_seconds: float


class UploadRecoveryMetricsRegistry:
    """Thread-safe in-process metrics registry with bounded label cardinality."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counters: dict[tuple[str, tuple[tuple[str, str], ...]], int] = (
            defaultdict(int)
        )
        self._gauges: dict[tuple[str, tuple[tuple[str, str], ...]], float] = {}
        self._durations: dict[tuple[str, tuple[tuple[str, str], ...]], list[float]] = (
            defaultdict(list)
        )

    def reset(self) -> None:
        with self._lock:
            self._counters.clear()
            self._gauges.clear()
            self._durations.clear()

    def inc(
        self,
        name: str,
        value: int = 1,
        *,
        labels: dict[str, str] | None = None,
    ) -> None:
        key = (name, _validate_labels(labels))
        with self._lock:
            self._counters[key] += value

    def set_gauge(
        self,
        name: str,
        value: float,
        *,
        labels: dict[str, str] | None = None,
    ) -> None:
        key = (name, _validate_labels(labels))
        with self._lock:
            self._gauges[key] = float(value)

    def observe(
        self,
        name: str,
        value_seconds: float,
        *,
        labels: dict[str, str] | None = None,
    ) -> None:
        key = (name, _validate_labels(labels))
        clamped = max(0.0, float(value_seconds))
        with self._lock:
            bucket = self._durations[key]
            bucket.append(clamped)
            if len(bucket) > 1000:
                del bucket[:-1000]

    def get_counter(
        self,
        name: str,
        *,
        labels: dict[str, str] | None = None,
    ) -> int:
        key = (name, _validate_labels(labels))
        with self._lock:
            return self._counters.get(key, 0)

    def get_gauge(
        self,
        name: str,
        *,
        labels: dict[str, str] | None = None,
    ) -> float | None:
        key = (name, _validate_labels(labels))
        with self._lock:
            return self._gauges.get(key)

    def get_duration_summary(
        self,
        name: str,
        *,
        labels: dict[str, str] | None = None,
    ) -> DurationSummary | None:
        key = (name, _validate_labels(labels))
        with self._lock:
            samples = self._durations.get(key)
            if not samples:
                return None
            return DurationSummary(
                count=len(samples),
                total_seconds=sum(samples),
                min_seconds=min(samples),
                max_seconds=max(samples),
                last_seconds=samples[-1],
            )

    def snapshot(self) -> dict[str, Any]:
        """Return a JSON-serializable snapshot of all recorded metrics."""

        with self._lock:
            counters = [
                {
                    "name": name,
                    "labels": dict(label_tuple),
                    "value": val,
                }
                for (name, label_tuple), val in sorted(self._counters.items())
            ]
            gauges = [
                {
                    "name": name,
                    "labels": dict(label_tuple),
                    "value": val,
                }
                for (name, label_tuple), val in sorted(self._gauges.items())
            ]
            durations = [
                {
                    "name": name,
                    "labels": dict(label_tuple),
                    "count": len(samples),
                    "total_seconds": round(sum(samples), 6),
                    "min_seconds": round(min(samples), 6),
                    "max_seconds": round(max(samples), 6),
                    "last_seconds": round(samples[-1], 6),
                }
                for (name, label_tuple), samples in sorted(self._durations.items())
                if samples
            ]
            return {
                "counters": counters,
                "gauges": gauges,
                "durations": durations,
            }


metrics_registry = UploadRecoveryMetricsRegistry()


def record_counter_safe(
    name: str,
    value: int = 1,
    *,
    labels: dict[str, str] | None = None,
) -> None:
    """Increment a counter without ever raising into caller transactions."""

    try:
        metrics_registry.inc(name, value, labels=labels)
    except Exception:  # noqa: BLE001
        logger.debug("Metrics counter increment skipped: %s", name)


def record_gauge_safe(
    name: str,
    value: float,
    *,
    labels: dict[str, str] | None = None,
) -> None:
    """Set a gauge without ever raising into caller transactions."""

    try:
        metrics_registry.set_gauge(name, value, labels=labels)
    except Exception:  # noqa: BLE001
        logger.debug("Metrics gauge update skipped: %s", name)


def record_duration_safe(
    name: str,
    value_seconds: float,
    *,
    labels: dict[str, str] | None = None,
) -> None:
    """Observe a duration without ever raising into caller transactions."""

    try:
        metrics_registry.observe(name, value_seconds, labels=labels)
    except Exception:  # noqa: BLE001
        logger.debug("Metrics duration observation skipped: %s", name)
