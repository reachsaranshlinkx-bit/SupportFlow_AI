"""Health evaluation for the standalone knowledge ingestion worker."""

from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

from app.workers.health_check import (
    WorkerHealthCheckResult,
    evaluate_worker_health,
)
from app.workers.knowledge_ingestion_worker import DEFAULT_INGESTION_HEALTH_FILE


def evaluate_knowledge_ingestion_worker_health(
    path: Path = DEFAULT_INGESTION_HEALTH_FILE,
    *,
    now: datetime | None = None,
    stale_after_seconds: float = 45,
    max_consecutive_cycle_exceptions: int = 5,
) -> WorkerHealthCheckResult:
    """Evaluate operational health of the standalone knowledge ingestion worker."""
    return evaluate_worker_health(
        path=path,
        now=now,
        stale_after_seconds=stale_after_seconds,
        max_consecutive_cycle_exceptions=max_consecutive_cycle_exceptions,
    )


def main() -> None:
    """Provide a process exit code suitable for Docker healthchecks."""
    result = evaluate_knowledge_ingestion_worker_health()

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
