"""Unit tests for archive worker health reporting."""

import json
from datetime import UTC, datetime, timedelta

import pytest

from app.workers.health_state import WorkerHealthReporter


@pytest.mark.unit
def test_start_creates_initial_health_snapshot(tmp_path) -> None:
    now = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
    path = tmp_path / "worker-health.json"

    reporter = WorkerHealthReporter(path=path, clock=lambda: now)
    reporter.start()

    state = json.loads(path.read_text(encoding="utf-8"))

    assert state["status"] == "running"
    assert state["started_at"] == now.isoformat()
    assert state["heartbeat_at"] == now.isoformat()
    assert state["cycle_in_progress"] is False
    assert state["consecutive_cycle_exceptions"] == 0


@pytest.mark.unit
def test_heartbeat_updates_timestamp(tmp_path) -> None:
    current_time = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
    path = tmp_path / "worker-health.json"

    reporter = WorkerHealthReporter(
        path=path,
        clock=lambda: current_time,
    )
    reporter.start()

    current_time += timedelta(seconds=10)
    reporter.heartbeat()

    state = json.loads(path.read_text(encoding="utf-8"))

    assert state["heartbeat_at"] == current_time.isoformat()


@pytest.mark.unit
def test_cycle_completion_updates_progress_state(tmp_path) -> None:
    current_time = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
    path = tmp_path / "worker-health.json"

    reporter = WorkerHealthReporter(
        path=path,
        clock=lambda: current_time,
    )
    reporter.start()
    reporter.cycle_started()

    current_time += timedelta(seconds=5)
    reporter.cycle_completed()

    state = json.loads(path.read_text(encoding="utf-8"))

    assert state["cycle_in_progress"] is False
    assert state["cycle_started_at"] is None
    assert state["last_cycle_completed_at"] == current_time.isoformat()


@pytest.mark.unit
def test_cycle_failure_increments_exception_count(tmp_path) -> None:
    current_time = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
    path = tmp_path / "worker-health.json"

    reporter = WorkerHealthReporter(
        path=path,
        clock=lambda: current_time,
    )
    reporter.start()

    reporter.cycle_started()
    reporter.cycle_failed()

    current_time += timedelta(seconds=5)
    reporter.cycle_started()
    reporter.cycle_failed()

    state = json.loads(path.read_text(encoding="utf-8"))

    assert state["cycle_in_progress"] is False
    assert state["consecutive_cycle_exceptions"] == 2
    assert state["last_cycle_exception_at"] == current_time.isoformat()
    assert state["last_successful_cycle_at"] is None


@pytest.mark.unit
def test_successful_cycle_resets_consecutive_exceptions(tmp_path) -> None:
    now = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
    path = tmp_path / "worker-health.json"

    reporter = WorkerHealthReporter(path=path, clock=lambda: now)
    reporter.start()

    reporter.cycle_failed()
    reporter.cycle_completed()

    state = json.loads(path.read_text(encoding="utf-8"))

    assert state["consecutive_cycle_exceptions"] == 0
    assert state["last_successful_cycle_at"] == now.isoformat()


@pytest.mark.unit
def test_stop_marks_worker_as_stopping(tmp_path) -> None:
    now = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
    path = tmp_path / "worker-health.json"

    reporter = WorkerHealthReporter(path=path, clock=lambda: now)
    reporter.start()
    reporter.stop()

    state = json.loads(path.read_text(encoding="utf-8"))

    assert state["status"] == "stopping"


@pytest.mark.unit
def test_reporter_requires_start_before_heartbeat(tmp_path) -> None:
    reporter = WorkerHealthReporter(path=tmp_path / "worker-health.json")

    with pytest.raises(RuntimeError, match="not been started"):
        reporter.heartbeat()


@pytest.mark.unit
def test_reporter_rejects_naive_timestamps(tmp_path) -> None:
    reporter = WorkerHealthReporter(
        path=tmp_path / "worker-health.json",
        clock=lambda: datetime(2026, 12, 5, 12, 0),
    )

    with pytest.raises(ValueError, match="timezone-aware"):
        reporter.start()
