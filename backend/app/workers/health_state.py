"""Operational health state for the standalone archive worker."""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

DEFAULT_HEALTH_FILE = Path("/tmp/supportflow-archive-worker-health.json")


class WorkerHealthReporter:
    """Maintain an atomic, machine-readable worker health snapshot."""

    def __init__(
        self,
        *,
        path: Path = DEFAULT_HEALTH_FILE,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._path = path
        self._clock = clock or (lambda: datetime.now(UTC))
        self._state: dict[str, Any] | None = None

    def _now(self) -> datetime:
        value = self._clock()

        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Worker health timestamps must be timezone-aware.")

        return value.astimezone(UTC)

    def start(self) -> None:
        """Mark the worker as running and initialize its health snapshot."""
        now = self._now().isoformat()

        self._state = {
            "status": "running",
            "started_at": now,
            "heartbeat_at": now,
            "cycle_in_progress": False,
            "cycle_started_at": None,
            "last_cycle_completed_at": None,
            "last_successful_cycle_at": None,
            "last_cycle_exception_at": None,
            "consecutive_cycle_exceptions": 0,
        }

        self._write()

    def heartbeat(self) -> None:
        """Update process liveness independently of processing progress."""
        state = self._require_started()
        state["heartbeat_at"] = self._now().isoformat()
        self._write()

    def cycle_started(self) -> None:
        """Record the beginning of a processing cycle."""
        state = self._require_started()
        now = self._now().isoformat()

        state["cycle_in_progress"] = True
        state["cycle_started_at"] = now

        self._write()

    def cycle_completed(self) -> None:
        """Record a cycle that completed without an unhandled exception."""
        state = self._require_started()
        now = self._now().isoformat()

        state["cycle_in_progress"] = False
        state["cycle_started_at"] = None
        state["last_cycle_completed_at"] = now
        state["last_successful_cycle_at"] = now
        state["consecutive_cycle_exceptions"] = 0

        self._write()

    def cycle_failed(self) -> None:
        """Record a cycle that raised an unhandled exception."""
        state = self._require_started()
        now = self._now().isoformat()

        state["cycle_in_progress"] = False
        state["cycle_started_at"] = None
        state["last_cycle_completed_at"] = now
        state["last_cycle_exception_at"] = now
        state["consecutive_cycle_exceptions"] += 1

        self._write()

    def stop(self) -> None:
        """Mark the worker as gracefully stopping."""
        state = self._require_started()
        state["status"] = "stopping"
        state["heartbeat_at"] = self._now().isoformat()
        self._write()

    def _require_started(self) -> dict[str, Any]:
        if self._state is None:
            raise RuntimeError("Worker health reporter has not been started.")

        return self._state

    def _write(self) -> None:
        """Atomically replace the health snapshot to avoid partial reads."""
        state = self._require_started()

        self._path.parent.mkdir(parents=True, exist_ok=True)

        temporary_path = self._path.with_name(f"{self._path.name}.{os.getpid()}.tmp")

        try:
            temporary_path.write_text(
                json.dumps(state, indent=2, sort_keys=True),
                encoding="utf-8",
            )
            os.replace(temporary_path, self._path)
        finally:
            temporary_path.unlink(missing_ok=True)
