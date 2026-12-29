"""SupportFlow Asynchronous Redis Connection Manager.

Provides lifecycle management for Redis connection pooling, connection reuse,
non-blocking ping healthcheck diagnostics, and graceful shutdown.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import redis.asyncio as aioredis
from fastapi import Request
from redis.asyncio.connection import ConnectionPool
from redis.exceptions import (
    ConnectionError as RedisConnectionError,
)
from redis.exceptions import (
    RedisError,
)
from redis.exceptions import (
    TimeoutError as RedisTimeoutError,
)

from app.core.config import Settings
from app.core.config import settings as default_settings

logger = logging.getLogger("supportflow.redis")


class RedisManager:
    """Manages asynchronous Redis client and connection pool lifecycle."""

    def __init__(self, settings_obj: Settings | None = None) -> None:
        self._settings = settings_obj or default_settings
        self._pool: ConnectionPool | None = None
        self._client: aioredis.Redis | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._injected: bool = False

    @property
    def is_initialized(self) -> bool:
        """Return True if the Redis client has been initialized."""
        return self._client is not None

    @property
    def client(self) -> aioredis.Redis | None:
        """Return the current Redis client, or None if not initialized."""
        return self._client

    @property
    def pool(self) -> ConnectionPool | None:
        """Return the current ConnectionPool, or None if not initialized."""
        return self._pool

    def _pool_has_dead_loop(self) -> bool:
        """Check whether any allocated connection in the pool is attached to a closed event loop."""
        if self._pool is None:
            return False
        for c in list(self._pool._available_connections) + list(self._pool._in_use_connections):
            w = getattr(c, "_writer", None)
            l = getattr(w, "_loop", None)
            if l is not None and l.is_closed():
                return True
        return False

    def get_client(self) -> aioredis.Redis:
        """Return the shared asynchronous Redis client, initializing on demand if necessary."""
        if not self._injected and self._client is not None:
            try:
                current_loop = asyncio.get_running_loop()
            except RuntimeError:
                current_loop = None

            if (
                current_loop is not None
                and self._loop is not None
                and (self._loop is not current_loop or self._loop.is_closed())
            ) or self._pool_has_dead_loop():
                if self._pool is not None:
                    self._pool.reset()
                self._client = None
                self._pool = None

        if self._client is None:
            self.init_client()
        assert self._client is not None
        return self._client

    def init_client(self) -> aioredis.Redis:
        """Initialize the shared connection pool and Redis client.

        Reuses the existing client if already initialized on the active event loop.
        """
        try:
            current_loop = asyncio.get_running_loop()
        except RuntimeError:
            current_loop = None

        if not self._injected and self._client is not None:
            if current_loop is None and not self._pool_has_dead_loop():
                return self._client
            if (
                self._loop is not None
                and self._loop is current_loop
                and not self._loop.is_closed()
                and not self._pool_has_dead_loop()
            ):
                return self._client
            if self._pool is not None:
                self._pool.reset()
            self._client = None
            self._pool = None

        self._loop = current_loop
        self._injected = False
        self._pool = ConnectionPool.from_url(
            self._settings.REDIS_URL,
            socket_timeout=self._settings.REDIS_SOCKET_TIMEOUT,
            socket_connect_timeout=self._settings.REDIS_CONNECT_TIMEOUT,
            decode_responses=True,
        )
        self._client = aioredis.Redis(connection_pool=self._pool)
        logger.info("Initialized shared Redis connection pool for %s", self._settings.REDIS_URL)
        return self._client

    def set_client(self, client: aioredis.Redis | Any, pool: ConnectionPool | Any | None = None) -> None:
        """Explicitly inject a client (primarily for testing with mocks)."""
        self._client = client
        self._pool = pool
        self._injected = True

    async def ping(self) -> bool:
        """Execute a PING command to verify Redis connectivity.

        Returns True if Redis responded with PONG, False otherwise.
        Never raises exceptions; connection/timeout errors are logged at warning level.
        """
        client = self.get_client()
        try:
            res = await client.ping()
            return bool(res)
        except (RedisConnectionError, RedisTimeoutError, RedisError, OSError) as exc:
            logger.warning("Redis ping healthcheck failed: %s: %s", type(exc).__name__, exc)
            return False

    async def close(self) -> None:
        """Gracefully close the Redis client and disconnect the connection pool."""
        client = self._client
        pool = self._pool
        self._client = None
        self._pool = None
        self._loop = None
        self._injected = False

        if client is not None:
            try:
                await client.aclose()
            except Exception as exc:
                logger.warning("Error closing Redis client: %s", exc)

        if pool is not None:
            try:
                await pool.disconnect()
            except Exception as exc:
                logger.warning("Error disconnecting Redis connection pool: %s", exc)

        logger.info("Redis connection manager disposed successfully.")


# Shared global Redis manager singleton
redis_manager = RedisManager()


def get_redis_client(request: Request | None = None) -> aioredis.Redis:
    """FastAPI dependency to retrieve the shared asynchronous Redis client."""
    if request is not None and hasattr(request.app.state, "redis") and request.app.state.redis is not None:
        return request.app.state.redis
    return redis_manager.get_client()
