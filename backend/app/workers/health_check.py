"""Health evaluation for the standalone knowledge archive worker."""

from __future__ import annotations

import json
import math
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from app.workers.health_state import DEFAULT_HEALTH_FILE


@dataclass(frozen=True, slots=True)
class WorkerHealthCheckResult:
    """Result of evaluating the worker's operational health."""

    healthy: bool
    reason: str
    heartbeat_age_seconds: float | None = None
    consecutive_cycle_exceptions: int | None = None


def evaluate_worker_health(
    path: Path = DEFAULT_HEALTH_FILE,
    *,
    now: datetime | None = None,
    stale_after_seconds: float = 45,
    max_consecutive_cycle_exceptions: int = 5,
) -> WorkerHealthCheckResult:
    """Evaluate process liveness and repeated worker-cycle failures.

    An idle worker is healthy when its heartbeat is current.
    A missing successful cycle does not imply a failure.
    """

    if (
        isinstance(stale_after_seconds, bool)
        or not isinstance(stale_after_seconds, (int, float))
        or not math.isfinite(stale_after_seconds)
        or stale_after_seconds <= 0
    ):
        raise ValueError("stale_after_seconds must be a positive finite number.")

    if (
        isinstance(max_consecutive_cycle_exceptions, bool)
        or not isinstance(max_consecutive_cycle_exceptions, int)
        or max_consecutive_cycle_exceptions <= 0
    ):
        raise ValueError("max_consecutive_cycle_exceptions must be a positive integer.")

    reference_time = now or datetime.now(UTC)

    if reference_time.tzinfo is None or reference_time.utcoffset() is None:
        raise ValueError("Health evaluation time must be timezone-aware.")

    reference_time = reference_time.astimezone(UTC)

    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return WorkerHealthCheckResult(False, "health_file_missing")
    except (OSError, UnicodeError, json.JSONDecodeError):
        return WorkerHealthCheckResult(False, "health_file_unreadable")

    if not isinstance(state, dict):
        return WorkerHealthCheckResult(False, "health_snapshot_invalid")

    if state.get("status") != "running":
        return WorkerHealthCheckResult(False, "worker_not_running")

    heartbeat_value = state.get("heartbeat_at")

    if not isinstance(heartbeat_value, str):
        return WorkerHealthCheckResult(False, "heartbeat_timestamp_missing")

    try:
        heartbeat_at = datetime.fromisoformat(heartbeat_value)

    except ValueError:
        return WorkerHealthCheckResult(False, "heartbeat_timestamp_invalid")

    if heartbeat_at.tzinfo is None or heartbeat_at.utcoffset() is None:
        return WorkerHealthCheckResult(False, "heartbeat_timestamp_not_timezone_aware")

    heartbeat_at = heartbeat_at.astimezone(UTC)
    heartbeat_age = (reference_time - heartbeat_at).total_seconds()

    if heartbeat_age < 0:
        return WorkerHealthCheckResult(False, "heartbeat_timestamp_in_future")

    if heartbeat_age > stale_after_seconds:
        return WorkerHealthCheckResult(
            False,
            "heartbeat_stale",
            heartbeat_age_seconds=heartbeat_age,
        )

    exception_count = state.get("consecutive_cycle_exceptions")

    if (
        isinstance(exception_count, bool)
        or not isinstance(exception_count, int)
        or exception_count < 0
    ):
        return WorkerHealthCheckResult(
            False,
            "cycle_exception_count_invalid",
            heartbeat_age_seconds=heartbeat_age,
        )

    if exception_count >= max_consecutive_cycle_exceptions:
        return WorkerHealthCheckResult(
            False,
            "repeated_cycle_failures",
            heartbeat_age_seconds=heartbeat_age,
            consecutive_cycle_exceptions=exception_count,
        )

    if not isinstance(state.get("cycle_in_progress"), bool):
        return WorkerHealthCheckResult(
            False,
            "cycle_state_invalid",
            heartbeat_age_seconds=heartbeat_age,
            consecutive_cycle_exceptions=exception_count,
        )

    return WorkerHealthCheckResult(
        True,
        "worker_heartbeat_current",
        heartbeat_age_seconds=heartbeat_age,
        consecutive_cycle_exceptions=exception_count,
    )


def main() -> None:
    """Provide a process exit code suitable for Docker healthchecks."""

    result = evaluate_worker_health()

    if result.healthy:
        print(
            f"healthy: {result.reason}; "
            f"heartbeat_age_seconds={result.heartbeat_age_seconds:.2f}; "
            f"consecutive_cycle_exceptions="
            f"{result.consecutive_cycle_exceptions}"
        )
        return

    print(f"unhealthy: {result.reason}", file=sys.stderr)
    raise SystemExit(1)


if __name__ == "__main__":
    main()
