"""Unit tests for asynchronous Redis infrastructure, settings, and lifecycle management."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pydantic import ValidationError
from redis.exceptions import (
    ConnectionError as RedisConnectionError,
)
from redis.exceptions import (
    TimeoutError as RedisTimeoutError,
)

from app.core.config import Settings
from app.core.redis import RedisManager, get_redis_client
from app.main import create_application, lifespan

pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------------
# 1. Configuration & Settings Tests
# ---------------------------------------------------------------------------


def test_redis_settings_defaults(monkeypatch):
    """Verify default Redis and rate-limiting settings."""
    monkeypatch.delenv("REDIS_URL", raising=False)

    # Ignore .env so this test checks the actual application defaults.
    cfg = Settings(_env_file=None)
    assert cfg.REDIS_URL == "redis://127.0.0.1:6379/0"
    assert cfg.REDIS_SOCKET_TIMEOUT == 1.0
    assert cfg.REDIS_CONNECT_TIMEOUT == 1.0
    assert cfg.RATE_LIMIT_ENABLED is True
    assert cfg.RATE_LIMIT_FAIL_OPEN is True
    assert cfg.RATE_LIMIT_TRUSTED_PROXIES == ["127.0.0.1", "::1"]

    assert cfg.RATE_LIMIT_LOGIN_IP == (10, 60)
    assert cfg.RATE_LIMIT_LOGIN_ACCOUNT == (5, 900)
    assert cfg.RATE_LIMIT_REGISTER_IP == (5, 60)
    assert cfg.RATE_LIMIT_REFRESH_IP == (30, 60)
    assert cfg.RATE_LIMIT_DEFAULT_IP == (100, 60)


def test_positive_timeout_validation():
    """Verify positive timeout floats are accepted."""
    cfg = Settings(
        REDIS_SOCKET_TIMEOUT=2.5,
        REDIS_CONNECT_TIMEOUT=3.0,
    )
    assert cfg.REDIS_SOCKET_TIMEOUT == 2.5
    assert cfg.REDIS_CONNECT_TIMEOUT == 3.0


@pytest.mark.parametrize("invalid_timeout", [0.0, -1.0, -0.001])
def test_invalid_socket_timeout_rejected(invalid_timeout: float):
    """Verify zero and negative socket timeouts are rejected."""
    with pytest.raises(ValidationError) as exc_info:
        Settings(REDIS_SOCKET_TIMEOUT=invalid_timeout)
    assert "REDIS_SOCKET_TIMEOUT must be a positive float" in str(exc_info.value)


@pytest.mark.parametrize("invalid_timeout", [0.0, -2.0, -0.5])
def test_invalid_connect_timeout_rejected(invalid_timeout: float):
    """Verify zero and negative connect timeouts are rejected."""
    with pytest.raises(ValidationError) as exc_info:
        Settings(REDIS_CONNECT_TIMEOUT=invalid_timeout)
    assert "REDIS_CONNECT_TIMEOUT must be a positive float" in str(exc_info.value)


@pytest.mark.parametrize(
    "valid_url",
    [
        "redis://127.0.0.1:6379/0",
        "redis://user:pass@localhost:6379/1",
        "rediss://secure-cache.internal:6380/0",
        "unix:///var/run/redis/redis.sock?db=0",
    ],
)
def test_valid_redis_urls_accepted(valid_url: str):
    """Verify standard redis schemes are accepted."""
    cfg = Settings(REDIS_URL=valid_url)
    assert cfg.REDIS_URL == valid_url


@pytest.mark.parametrize(
    "invalid_url",
    [
        "",
        "   ",
        "http://localhost:6379/0",
        "postgresql://localhost:5432/db",
        "tcp://localhost:6379",
    ],
)
def test_invalid_redis_url_rejected(invalid_url: str):
    """Verify invalid or non-redis URLs are rejected."""
    with pytest.raises(ValidationError) as exc_info:
        Settings(REDIS_URL=invalid_url)
    assert "Invalid REDIS_URL scheme" in str(
        exc_info.value
    ) or "non-empty string" in str(exc_info.value)


def test_trusted_proxies_validation_and_parsing():
    """Verify trusted proxies parsing from comma-separated string and CIDR validation."""
    # List of valid IPs and CIDRs
    cfg = Settings(
        RATE_LIMIT_TRUSTED_PROXIES=["127.0.0.1", "10.0.0.0/8", "192.168.1.0/24", "::1"]
    )
    assert cfg.RATE_LIMIT_TRUSTED_PROXIES == [
        "127.0.0.1",
        "10.0.0.0/8",
        "192.168.1.0/24",
        "::1",
    ]

    # Comma-separated string coerced via mode="before"
    cfg2 = Settings(RATE_LIMIT_TRUSTED_PROXIES="127.0.0.1, 10.0.0.1, 172.16.0.0/16")
    assert cfg2.RATE_LIMIT_TRUSTED_PROXIES == ["127.0.0.1", "10.0.0.1", "172.16.0.0/16"]


@pytest.mark.parametrize("wildcard_cidr", ["0.0.0.0/0", "::/0"])
def test_trusted_proxies_wildcard_rejected(wildcard_cidr: str):
    """Verify broad wildcard CIDRs are rejected to prevent blind trust."""
    with pytest.raises(ValidationError) as exc_info:
        Settings(RATE_LIMIT_TRUSTED_PROXIES=[wildcard_cidr])
    assert "cannot include wildcard" in str(exc_info.value)


def test_trusted_proxies_malformed_rejected():
    """Verify malformed IP strings are rejected."""
    with pytest.raises(ValidationError) as exc_info:
        Settings(RATE_LIMIT_TRUSTED_PROXIES=["not-an-ip"])
    assert "Invalid IP address or CIDR network" in str(exc_info.value)


def test_trusted_proxies_empty_rejected():
    """Verify empty proxy list is rejected."""
    with pytest.raises(ValidationError) as exc_info:
        Settings(RATE_LIMIT_TRUSTED_PROXIES=[])
    assert "RATE_LIMIT_TRUSTED_PROXIES must not be empty" in str(exc_info.value)


def test_rate_limit_tuple_parsing():
    """Verify string or list rate limits are parsed to (limit, window) tuples."""
    cfg = Settings(RATE_LIMIT_LOGIN_IP="20, 120")
    assert cfg.RATE_LIMIT_LOGIN_IP == (20, 120)

    cfg2 = Settings(RATE_LIMIT_LOGIN_ACCOUNT=[10, 600])
    assert cfg2.RATE_LIMIT_LOGIN_ACCOUNT == (10, 600)


@pytest.mark.parametrize(
    "invalid_rate_limit",
    [
        (0, 60),
        (-5, 60),
        (10, 0),
        (10, -60),
        (10,),
        (10, 20, 30),
    ],
)
def test_invalid_rate_limit_tuples_rejected(invalid_rate_limit: tuple[int, ...]):
    """Verify zero or negative limit values and malformed tuples are rejected."""
    with pytest.raises(ValidationError):
        Settings(RATE_LIMIT_LOGIN_IP=invalid_rate_limit)


# ---------------------------------------------------------------------------
# 2. Redis Connection Manager & Lifecycle Tests
# ---------------------------------------------------------------------------


def test_redis_client_and_pool_initialization():
    """Verify on-demand initialization and singleton client/pool reuse."""
    manager = RedisManager()
    assert manager.is_initialized is False
    assert manager.client is None
    assert manager.pool is None

    client1 = manager.get_client()
    assert manager.is_initialized is True
    assert client1 is not None
    assert manager.client is client1
    assert manager.pool is not None

    # Repeated calls must return identical singleton client and pool
    client2 = manager.get_client()
    assert client1 is client2
    assert manager.init_client() is client1


def test_no_new_pool_created_repeatedly_per_request():
    """Verify that multiple client requests reuse the exact same connection pool."""
    manager = RedisManager()
    client = manager.get_client()
    pool = manager.pool

    # Simulate 50 sequential requests asking for the redis client
    for _ in range(50):
        current_client = manager.get_client()
        assert current_client is client
        assert manager.pool is pool


@pytest.mark.asyncio
async def test_ping_healthcheck_success():
    """Verify ping returns True when Redis responds with PONG."""
    manager = RedisManager()
    mock_client = MagicMock()
    mock_client.ping = AsyncMock(return_value=True)
    manager.set_client(mock_client)

    result = await manager.ping()
    assert result is True
    mock_client.ping.assert_awaited_once()


@pytest.mark.asyncio
async def test_ping_healthcheck_connection_error():
    """Verify ping catches connection errors and returns False without raising."""
    manager = RedisManager()
    mock_client = MagicMock()
    mock_client.ping = AsyncMock(side_effect=RedisConnectionError("Connection refused"))
    manager.set_client(mock_client)

    result = await manager.ping()
    assert result is False
    mock_client.ping.assert_awaited_once()


@pytest.mark.asyncio
async def test_ping_healthcheck_timeout_error():
    """Verify ping catches timeout errors and returns False without raising."""
    manager = RedisManager()
    mock_client = MagicMock()
    mock_client.ping = AsyncMock(side_effect=RedisTimeoutError("Command timed out"))
    manager.set_client(mock_client)

    result = await manager.ping()
    assert result is False
    mock_client.ping.assert_awaited_once()


@pytest.mark.asyncio
async def test_graceful_shutdown():
    """Verify graceful shutdown closes client and disconnects pool."""
    manager = RedisManager()
    mock_client = MagicMock()
    mock_client.aclose = AsyncMock()
    mock_pool = MagicMock()
    mock_pool.disconnect = AsyncMock()

    manager.set_client(mock_client, mock_pool)
    assert manager.is_initialized is True

    await manager.close()

    mock_client.aclose.assert_awaited_once()
    mock_pool.disconnect.assert_awaited_once()
    assert manager.is_initialized is False
    assert manager.client is None
    assert manager.pool is None


# ---------------------------------------------------------------------------
# 3. FastAPI Lifespan Integration Tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_lifespan_redis_startup_and_shutdown():
    """Verify application lifespan initializes Redis client and closes it on shutdown."""
    app = create_application()

    mock_client = MagicMock()
    mock_client.aclose = AsyncMock()
    mock_pool = MagicMock()
    mock_pool.disconnect = AsyncMock()
    mock_engine = MagicMock()
    mock_engine.dispose = AsyncMock()
    mock_storage = MagicMock()

    with (
        patch("app.main.create_storage_backend", return_value=mock_storage),
        patch("app.main.redis_manager.init_client", return_value=mock_client),
        patch("app.main.redis_manager.ping", new=AsyncMock(return_value=True)),
        patch("app.main.redis_manager.close", new=AsyncMock()) as mock_close,
        patch("app.main.engine", new=mock_engine),
    ):
        async with lifespan(app):
            # Assert client was stored in app.state
            assert app.state.redis is mock_client
            assert app.state.storage is mock_storage

        # Assert clean disposal on lifespan exit
        mock_close.assert_awaited_once()
        mock_engine.dispose.assert_awaited_once()


@pytest.mark.asyncio
async def test_lifespan_fail_open_when_redis_unavailable():
    """Verify application starts normally when Redis is down and RATE_LIMIT_FAIL_OPEN is True."""
    app = create_application()
    mock_client = MagicMock()
    mock_engine = MagicMock()
    mock_engine.dispose = AsyncMock()
    mock_storage = MagicMock()

    with (
        patch("app.main.create_storage_backend", return_value=mock_storage),
        patch("app.main.settings.RATE_LIMIT_ENABLED", True),
        patch("app.main.settings.RATE_LIMIT_FAIL_OPEN", True),
        patch("app.main.redis_manager.init_client", return_value=mock_client),
        patch("app.main.redis_manager.ping", new=AsyncMock(return_value=False)),
        patch("app.main.redis_manager.close", new=AsyncMock()),
        patch("app.main.engine", new=mock_engine),
    ):
        # Startup must not raise despite failed ping
        async with lifespan(app):
            assert app.state.redis is mock_client


@pytest.mark.asyncio
async def test_lifespan_fail_closed_when_redis_unavailable():
    """Verify application startup raises RuntimeError when Redis is down and RATE_LIMIT_FAIL_OPEN is False."""
    app = create_application()
    mock_client = MagicMock()
    mock_engine = MagicMock()
    mock_engine.dispose = AsyncMock()
    mock_storage = MagicMock()

    with (
        patch("app.main.create_storage_backend", return_value=mock_storage),
        patch("app.main.settings.RATE_LIMIT_ENABLED", True),
        patch("app.main.settings.RATE_LIMIT_FAIL_OPEN", False),
        patch("app.main.redis_manager.init_client", return_value=mock_client),
        patch("app.main.redis_manager.ping", new=AsyncMock(return_value=False)),
        patch("app.main.redis_manager.close", new=AsyncMock()),
        patch("app.main.engine", new=mock_engine),
    ):
        with pytest.raises(RuntimeError) as exc_info:
            async with lifespan(app):
                pass
        assert "Redis connection failed with fail-closed policy" in str(exc_info.value)


def test_get_redis_client_dependency_resolution():
    """Verify get_redis_client returns app.state.redis when request is provided."""
    mock_request = MagicMock()
    mock_app_redis = MagicMock()
    mock_request.app.state.redis = mock_app_redis

    resolved = get_redis_client(mock_request)
    assert resolved is mock_app_redis

    # Fallback to manager client when request is None
    manager_client = get_redis_client(None)
    assert manager_client is not None
