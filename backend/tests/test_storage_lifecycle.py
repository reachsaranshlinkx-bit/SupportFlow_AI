"""Focused lifecycle tests for storage backend integration.

Verifies that:
1. ``app.state.storage`` is populated during lifespan startup.
2. Storage is initialised before Redis.
3. A storage initialisation failure aborts startup unconditionally, regardless
   of ``RATE_LIMIT_FAIL_OPEN``.
4. Redis is never initialised when storage fails.
5. All pre-existing Redis fail-open/fail-closed and engine disposal behaviours
   are unaffected by the storage change.

All tests are strictly offline: no database connections, no real filesystem
storage directories, no real Redis connections.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.main import create_application, lifespan
from app.services.storage.exceptions import StorageOperationError

pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_mock_storage() -> MagicMock:
    """Return a minimal mock StorageBackend."""
    return MagicMock(name="MockStorageBackend")


def _make_mock_engine() -> MagicMock:
    mock = MagicMock()
    mock.dispose = AsyncMock()
    return mock


def _make_mock_redis_client() -> MagicMock:
    mock = MagicMock()
    mock.aclose = AsyncMock()
    return mock


# ---------------------------------------------------------------------------
# 1. app.state.storage is populated during lifespan startup
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_storage_assigned_to_app_state_on_startup() -> None:
    """app.state.storage must be assigned the backend returned by the factory."""
    app = create_application()
    mock_storage = _make_mock_storage()
    mock_client = _make_mock_redis_client()
    mock_engine = _make_mock_engine()

    with (
        patch("app.main.create_storage_backend", return_value=mock_storage),
        patch("app.main.redis_manager.init_client", return_value=mock_client),
        patch("app.main.redis_manager.ping", new=AsyncMock(return_value=True)),
        patch("app.main.redis_manager.close", new=AsyncMock()),
        patch("app.main.engine", new=mock_engine),
    ):
        async with lifespan(app):
            assert app.state.storage is mock_storage


@pytest.mark.asyncio
async def test_storage_is_the_instance_from_factory() -> None:
    """The factory is called exactly once and its return value is stored."""
    app = create_application()
    mock_storage = _make_mock_storage()
    mock_client = _make_mock_redis_client()
    mock_engine = _make_mock_engine()
    mock_factory = MagicMock(return_value=mock_storage)

    with (
        patch("app.main.create_storage_backend", mock_factory),
        patch("app.main.redis_manager.init_client", return_value=mock_client),
        patch("app.main.redis_manager.ping", new=AsyncMock(return_value=True)),
        patch("app.main.redis_manager.close", new=AsyncMock()),
        patch("app.main.engine", new=mock_engine),
    ):
        async with lifespan(app):
            assert app.state.storage is mock_storage

    mock_factory.assert_called_once()


# ---------------------------------------------------------------------------
# 2. Storage initialised before Redis
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_storage_initialised_before_redis() -> None:
    """The storage factory must be called before Redis init_client."""
    app = create_application()
    mock_storage = _make_mock_storage()
    mock_client = _make_mock_redis_client()
    mock_engine = _make_mock_engine()

    call_order: list[str] = []

    def storage_factory(settings):
        call_order.append("storage")
        return mock_storage

    def redis_init():
        call_order.append("redis")
        return mock_client

    with (
        patch("app.main.create_storage_backend", side_effect=storage_factory),
        patch("app.main.redis_manager.init_client", side_effect=redis_init),
        patch("app.main.redis_manager.ping", new=AsyncMock(return_value=True)),
        patch("app.main.redis_manager.close", new=AsyncMock()),
        patch("app.main.engine", new=mock_engine),
    ):
        async with lifespan(app):
            pass

    assert call_order == ["storage", "redis"], (
        f"Expected storage before redis, got: {call_order}"
    )


# ---------------------------------------------------------------------------
# 3. Storage failure aborts startup — RATE_LIMIT_FAIL_OPEN=True (fail-open)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_storage_failure_aborts_startup_fail_open() -> None:
    """StorageOperationError from the factory must propagate even when RATE_LIMIT_FAIL_OPEN is True."""
    app = create_application()
    mock_engine = _make_mock_engine()
    redis_init_called = False

    def track_redis_init():
        nonlocal redis_init_called
        redis_init_called = True
        return MagicMock()

    with (
        patch(
            "app.main.create_storage_backend",
            side_effect=StorageOperationError("cannot create storage root"),
        ),
        patch("app.main.settings.RATE_LIMIT_FAIL_OPEN", True),
        patch("app.main.redis_manager.init_client", side_effect=track_redis_init),
        patch("app.main.redis_manager.close", new=AsyncMock()),
        patch("app.main.engine", new=mock_engine),
        pytest.raises(StorageOperationError, match="cannot create storage root"),
    ):
        async with lifespan(app):
            pass  # pragma: no cover

    # Redis must NOT have been touched when storage failed
    assert not redis_init_called, (
        "Redis init_client must not be called when storage fails"
    )


@pytest.mark.asyncio
async def test_storage_failure_aborts_startup_fail_closed() -> None:
    """StorageOperationError from the factory must propagate when RATE_LIMIT_FAIL_OPEN is False."""
    app = create_application()
    mock_engine = _make_mock_engine()
    redis_init_called = False

    def track_redis_init():
        nonlocal redis_init_called
        redis_init_called = True
        return MagicMock()

    with (
        patch(
            "app.main.create_storage_backend",
            side_effect=StorageOperationError("disk full"),
        ),
        patch("app.main.settings.RATE_LIMIT_FAIL_OPEN", False),
        patch("app.main.settings.RATE_LIMIT_ENABLED", True),
        patch("app.main.redis_manager.init_client", side_effect=track_redis_init),
        patch("app.main.redis_manager.close", new=AsyncMock()),
        patch("app.main.engine", new=mock_engine),
        pytest.raises(StorageOperationError, match="disk full"),
    ):
        async with lifespan(app):
            pass  # pragma: no cover

    assert not redis_init_called, (
        "Redis init_client must not be called when storage fails"
    )


@pytest.mark.asyncio
async def test_storage_value_error_aborts_startup() -> None:
    """ValueError from the factory (unsupported backend) must propagate."""
    app = create_application()
    mock_engine = _make_mock_engine()

    with (
        patch(
            "app.main.create_storage_backend",
            side_effect=ValueError("Unsupported document storage backend: 'cloud'"),
        ),
        patch("app.main.settings.RATE_LIMIT_FAIL_OPEN", True),
        patch("app.main.redis_manager.init_client", return_value=MagicMock()),
        patch("app.main.redis_manager.close", new=AsyncMock()),
        patch("app.main.engine", new=mock_engine),
        pytest.raises(ValueError, match="Unsupported document storage backend"),
    ):
        async with lifespan(app):
            pass  # pragma: no cover


# ---------------------------------------------------------------------------
# 4. Existing shutdown behaviour is unaffected
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_engine_disposal_still_runs_after_storage_integration() -> None:
    """engine.dispose() must still be called on clean lifespan exit."""
    app = create_application()
    mock_storage = _make_mock_storage()
    mock_client = _make_mock_redis_client()
    mock_engine = _make_mock_engine()

    with (
        patch("app.main.create_storage_backend", return_value=mock_storage),
        patch("app.main.redis_manager.init_client", return_value=mock_client),
        patch("app.main.redis_manager.ping", new=AsyncMock(return_value=True)),
        patch("app.main.redis_manager.close", new=AsyncMock()),
        patch("app.main.engine", new=mock_engine),
    ):
        async with lifespan(app):
            pass

    mock_engine.dispose.assert_awaited_once()


@pytest.mark.asyncio
async def test_redis_fail_open_unaffected_by_storage_integration() -> None:
    """RATE_LIMIT_FAIL_OPEN=True behaviour must be unchanged with storage integrated."""
    app = create_application()
    mock_storage = _make_mock_storage()
    mock_client = _make_mock_redis_client()
    mock_engine = _make_mock_engine()

    with (
        patch("app.main.create_storage_backend", return_value=mock_storage),
        patch("app.main.settings.RATE_LIMIT_ENABLED", True),
        patch("app.main.settings.RATE_LIMIT_FAIL_OPEN", True),
        patch("app.main.redis_manager.init_client", return_value=mock_client),
        patch("app.main.redis_manager.ping", new=AsyncMock(return_value=False)),
        patch("app.main.redis_manager.close", new=AsyncMock()),
        patch("app.main.engine", new=mock_engine),
    ):
        # Must not raise even though ping returns False
        async with lifespan(app):
            assert app.state.redis is mock_client
            assert app.state.storage is mock_storage


@pytest.mark.asyncio
async def test_redis_fail_closed_unaffected_by_storage_integration() -> None:
    """RATE_LIMIT_FAIL_OPEN=False behaviour must raise RuntimeError when ping fails."""
    app = create_application()
    mock_storage = _make_mock_storage()
    mock_client = _make_mock_redis_client()
    mock_engine = _make_mock_engine()

    with (
        patch("app.main.create_storage_backend", return_value=mock_storage),
        patch("app.main.settings.RATE_LIMIT_ENABLED", True),
        patch("app.main.settings.RATE_LIMIT_FAIL_OPEN", False),
        patch("app.main.redis_manager.init_client", return_value=mock_client),
        patch("app.main.redis_manager.ping", new=AsyncMock(return_value=False)),
        patch("app.main.redis_manager.close", new=AsyncMock()),
        patch("app.main.engine", new=mock_engine),
        pytest.raises(
            RuntimeError, match="Redis connection failed with fail-closed policy"
        ),
    ):
        async with lifespan(app):
            pass  # pragma: no cover
