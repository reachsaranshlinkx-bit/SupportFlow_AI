"""Tests for archive worker health evaluation."""

import json
from datetime import UTC, datetime, timedelta

import pytest

from app.workers.health_check import evaluate_worker_health


@pytest.fixture
def reference_time() -> datetime:
    return datetime(2026, 12, 5, 12, 0, tzinfo=UTC)


def write_health_snapshot(path, now, **overrides):
    state = {
        "status": "running",
        "started_at": now.isoformat(),
        "heartbeat_at": now.isoformat(),
        "cycle_in_progress": False,
        "cycle_started_at": None,
        "last_cycle_completed_at": None,
        "last_successful_cycle_at": None,
        "last_cycle_exception_at": None,
        "consecutive_cycle_exceptions": 0,
    }
    state.update(overrides)
    path.write_text(json.dumps(state), encoding="utf-8")


@pytest.mark.unit
def test_current_heartbeat_is_healthy(
    tmp_path,
    reference_time,
) -> None:
    path = tmp_path / "worker-health.json"
    write_health_snapshot(path, reference_time)

    result = evaluate_worker_health(path, now=reference_time)

    assert result.healthy is True
    assert result.reason == "worker_heartbeat_current"
    assert result.heartbeat_age_seconds == 0


@pytest.mark.unit
def test_stale_heartbeat_is_unhealthy(
    tmp_path,
    reference_time,
) -> None:
    path = tmp_path / "worker-health.json"
    write_health_snapshot(
        path,
        reference_time,
        heartbeat_at=(reference_time - timedelta(seconds=60)).isoformat(),
    )

    result = evaluate_worker_health(path, now=reference_time)

    assert result.healthy is False
    assert result.reason == "heartbeat_stale"
    assert result.heartbeat_age_seconds == 60


@pytest.mark.unit
def test_missing_health_file_is_unhealthy(
    tmp_path,
    reference_time,
) -> None:
    result = evaluate_worker_health(
        tmp_path / "missing.json",
        now=reference_time,
    )

    assert result.healthy is False
    assert result.reason == "health_file_missing"


@pytest.mark.unit
def test_malformed_json_is_unhealthy(
    tmp_path,
    reference_time,
) -> None:
    path = tmp_path / "worker-health.json"
    path.write_text("{invalid-json", encoding="utf-8")

    result = evaluate_worker_health(path, now=reference_time)

    assert result.healthy is False
    assert result.reason == "health_file_unreadable"


@pytest.mark.unit
def test_stopping_worker_is_unhealthy(
    tmp_path,
    reference_time,
) -> None:
    path = tmp_path / "worker-health.json"
    write_health_snapshot(
        path,
        reference_time,
        status="stopping",
    )

    result = evaluate_worker_health(path, now=reference_time)

    assert result.healthy is False
    assert result.reason == "worker_not_running"


@pytest.mark.unit
def test_repeated_cycle_failures_are_unhealthy(
    tmp_path,
    reference_time,
) -> None:
    path = tmp_path / "worker-health.json"
    write_health_snapshot(
        path,
        reference_time,
        consecutive_cycle_exceptions=5,
    )

    result = evaluate_worker_health(path, now=reference_time)

    assert result.healthy is False
    assert result.reason == "repeated_cycle_failures"
    assert result.consecutive_cycle_exceptions == 5


@pytest.mark.unit
def test_healthy_idle_worker_does_not_require_successful_cycle(
    tmp_path,
    reference_time,
) -> None:
    path = tmp_path / "worker-health.json"
    write_health_snapshot(path, reference_time)

    result = evaluate_worker_health(path, now=reference_time)

    assert result.healthy is True


@pytest.mark.unit
def test_long_running_cycle_with_current_heartbeat_is_healthy(
    tmp_path,
    reference_time,
) -> None:
    path = tmp_path / "worker-health.json"
    write_health_snapshot(
        path,
        reference_time,
        cycle_in_progress=True,
        cycle_started_at=(reference_time - timedelta(minutes=5)).isoformat(),
    )

    result = evaluate_worker_health(path, now=reference_time)

    assert result.healthy is True


@pytest.mark.unit
def test_future_heartbeat_is_unhealthy(
    tmp_path,
    reference_time,
) -> None:
    path = tmp_path / "worker-health.json"
    write_health_snapshot(
        path,
        reference_time,
        heartbeat_at=(reference_time + timedelta(minutes=1)).isoformat(),
    )

    result = evaluate_worker_health(path, now=reference_time)

    assert result.healthy is False
    assert result.reason == "heartbeat_timestamp_in_future"


@pytest.mark.unit
@pytest.mark.parametrize(
    "exceptions",
    [True, -1, "5"],
)
def test_invalid_exception_count_is_unhealthy(
    tmp_path,
    reference_time,
    exceptions,
) -> None:
    path = tmp_path / "worker-health.json"
    write_health_snapshot(
        path,
        reference_time,
        consecutive_cycle_exceptions=exceptions,
    )

    result = evaluate_worker_health(path, now=reference_time)

    assert result.healthy is False
    assert result.reason == "cycle_exception_count_invalid"


@pytest.mark.unit
def test_zulu_heartbeat_timestamp_is_healthy(
    tmp_path,
    reference_time,
) -> None:
    path = tmp_path / "worker-health.json"

    write_health_snapshot(
        path,
        reference_time,
        heartbeat_at=reference_time.strftime("%Y-%m-%dT%H:%M:%SZ"),
    )

    result = evaluate_worker_health(path, now=reference_time)

    assert result.healthy is True
    assert result.reason == "worker_heartbeat_current"
    assert result.heartbeat_age_seconds == 0
