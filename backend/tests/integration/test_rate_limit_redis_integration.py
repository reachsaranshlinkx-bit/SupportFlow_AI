"""Comprehensive integration tests for Redis sliding window rate limiting engine.

Validates atomic Lua execution, high concurrency across independent clients,
key TTL expiration, namespace isolation, account lockout, and zero PII leakage
against the real Redis 7 service.
"""

from __future__ import annotations

import asyncio
import logging
import os
import uuid
from datetime import UTC, datetime

import pytest
import redis.asyncio as aioredis
from redis.asyncio.connection import ConnectionPool
from redis.exceptions import RedisError

from app.core.config import Settings
from app.core.rate_limit import (
    RateLimiter,
    RateLimitPolicy,
    RateLimitResult,
    hash_account_identifier,
)

pytestmark = pytest.mark.integration

REDIS_TEST_URL = os.getenv(
    "REDIS_TEST_URL",
    "redis://127.0.0.1:6379/0",
)


@pytest.fixture
def test_namespace() -> str:
    """Generate a unique namespace per test to guarantee test isolation."""
    return f"test_{uuid.uuid4().hex[:12]}"


@pytest.fixture
def test_settings() -> Settings:
    """Settings configured with dedicated test secret key and Redis URL."""
    return Settings(
        REDIS_URL=REDIS_TEST_URL,
        JWT_SECRET_KEY="test_jwt_secret_key_for_rate_limit_integration_32b!",
        RATE_LIMIT_ENABLED=True,
        RATE_LIMIT_FAIL_OPEN=True,
    )


@pytest.fixture
async def redis_client() -> aioredis.Redis:
    """Provide an isolated async Redis client with automatic cleanup of created test keys."""
    client = aioredis.from_url(REDIS_TEST_URL, decode_responses=True)
    created_keys: set[str] = set()

    # Track keys for targeted cleanup
    original_eval = client.eval

    async def tracking_eval(script, numkeys, *keys_and_args):
        if numkeys > 0:
            created_keys.add(str(keys_and_args[0]))
        return await original_eval(script, numkeys, *keys_and_args)

    client.eval = tracking_eval  # type: ignore[assignment]

    try:
        yield client
    finally:
        # Targeted cleanup: delete ONLY keys created by this test, never FLUSHDB
        try:
            if created_keys:
                await client.delete(*created_keys)
        except RedisError as exc:
            logging.getLogger("supportflow.test").warning(
                "Redis test key cleanup failed: %s", type(exc).__name__
            )
        finally:
            await client.aclose()


# ---------------------------------------------------------------------------
# 1. Real Sliding Window Decisions & Headers
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_real_sliding_window_decisions_and_remaining(
    redis_client: aioredis.Redis,
    test_namespace: str,
    test_settings: Settings,
) -> None:
    """Verify that requests decrement remaining budget and return exact headers on real Redis."""
    policy = RateLimitPolicy(limit=5, window=60)
    limiter = RateLimiter(
        policy=policy,
        namespace=test_namespace,
        settings_obj=test_settings,
    )
    test_ip = "192.0.2.10"

    # Requests 1 to 5 must all be allowed with decreasing remaining counts
    for i in range(5):
        res = await limiter.check_ip(test_ip, redis_client=redis_client)
        assert res.allowed is True
        assert res.limit == 5
        assert res.remaining == 4 - i
        assert res.retry_after == 0
        assert res.reset > int(datetime.now(UTC).timestamp())

    # Request 6 must be blocked (HTTP 429 semantics)
    blocked_res = await limiter.check_ip(test_ip, redis_client=redis_client)
    assert blocked_res.allowed is False
    assert blocked_res.limit == 5
    assert blocked_res.remaining == 0
    assert blocked_res.retry_after >= 1
    assert blocked_res.retry_after <= 61


# ---------------------------------------------------------------------------
# 2. Redis Key Expiration (TTL & PEXPIRE)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_redis_key_expiration_and_ttl(
    redis_client: aioredis.Redis,
    test_namespace: str,
    test_settings: Settings,
) -> None:
    """Verify that sliding window keys in Redis have active TTL matching the window duration."""
    policy = RateLimitPolicy(limit=3, window=30)
    limiter = RateLimiter(
        policy=policy,
        namespace=test_namespace,
        settings_obj=test_settings,
    )
    test_ip = "192.0.2.20"

    await limiter.check_ip(test_ip, redis_client=redis_client)
    key = limiter.get_ip_key(test_ip)

    # Check key exists and has TTL <= window seconds + 1 and > 0
    ttl = await redis_client.ttl(key)
    assert 0 < ttl <= 31

    # Key type must be sorted set (zset)
    key_type = await redis_client.type(key)
    assert key_type == "zset"

    # Member count must be exactly 1
    card = await redis_client.zcard(key)
    assert card == 1


# ---------------------------------------------------------------------------
# 3. High-Concurrency & Atomic Lua Execution
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_atomic_concurrency_across_independent_redis_clients(
    test_namespace: str,
    test_settings: Settings,
) -> None:
    """Verify atomic Lua execution under high concurrency using independent connection pools.

    Spawns 25 concurrent requests across independent Redis client connections against
    a strict limit of 10. The atomic Lua script must permit EXACTLY 10 requests and reject
    EXACTLY 15 requests, with zero race conditions or over-limit leaks.
    """
    limit = 10
    total_requests = 25
    policy = RateLimitPolicy(limit=limit, window=60)
    test_ip = "198.51.100.99"

    # Create 25 independent clients/pools to simulate distinct application processes
    pools = [
        ConnectionPool.from_url(REDIS_TEST_URL, decode_responses=True)
        for _ in range(total_requests)
    ]
    clients = [aioredis.Redis(connection_pool=pool) for pool in pools]
    limiters = [
        RateLimiter(policy=policy, namespace=test_namespace, settings_obj=test_settings)
        for _ in range(total_requests)
    ]

    try:
        # Execute all 25 requests simultaneously
        async def _make_request(idx: int) -> RateLimitResult:
            return await limiters[idx].check_ip(test_ip, redis_client=clients[idx])

        results: list[RateLimitResult] = await asyncio.gather(
            *[_make_request(i) for i in range(total_requests)]
        )

        allowed_count = sum(1 for r in results if r.allowed)
        blocked_count = sum(1 for r in results if not r.allowed)

        # STRICT ATOMIC INVARIANCE: Exactly 'limit' requests succeed, remainder blocked
        assert allowed_count == limit, (
            f"Expected exactly {limit} allowed requests, got {allowed_count}"
        )
        assert blocked_count == total_requests - limit

        # Verify sorted set cardinality in Redis matches limit
        shared_key = limiters[0].get_ip_key(test_ip)
        card = await clients[0].zcard(shared_key)
        assert card == limit

    finally:
        # Cleanup test key and close all connection pools
        try:
            if clients:
                shared_key = limiters[0].get_ip_key(test_ip)
                await clients[0].delete(shared_key)
        except RedisError as exc:
            logging.getLogger("supportflow.test").warning(
                "Redis test key cleanup failed: %s", type(exc).__name__
            )
        finally:
            for c in clients:
                await c.aclose()
            for p in pools:
                await p.disconnect()


# ---------------------------------------------------------------------------
# 4. Multi-Worker Shared Rate Limit Namespace
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_two_workers_sharing_same_redis_rate_limit_namespace(
    test_namespace: str,
    test_settings: Settings,
) -> None:
    """Verify that multiple independent workers coordinate rate limits via shared Redis namespace."""
    policy = RateLimitPolicy(limit=4, window=60)

    # Worker A and Worker B with independent pools pointing to the same namespace
    pool_a = ConnectionPool.from_url(REDIS_TEST_URL, decode_responses=True)
    pool_b = ConnectionPool.from_url(REDIS_TEST_URL, decode_responses=True)
    client_a = aioredis.Redis(connection_pool=pool_a)
    client_b = aioredis.Redis(connection_pool=pool_b)

    worker_a = RateLimiter(
        policy=policy, namespace=test_namespace, settings_obj=test_settings
    )
    worker_b = RateLimiter(
        policy=policy, namespace=test_namespace, settings_obj=test_settings
    )
    client_ip = "192.0.2.55"

    try:
        # Interleaved requests from Worker A and Worker B
        res_a1 = await worker_a.check_ip(client_ip, redis_client=client_a)
        assert res_a1.allowed is True
        assert res_a1.remaining == 3

        res_b1 = await worker_b.check_ip(client_ip, redis_client=client_b)
        assert res_b1.allowed is True
        assert res_b1.remaining == 2

        res_a2 = await worker_a.check_ip(client_ip, redis_client=client_a)
        assert res_a2.allowed is True
        assert res_a2.remaining == 1

        res_b2 = await worker_b.check_ip(client_ip, redis_client=client_b)
        assert res_b2.allowed is True
        assert res_b2.remaining == 0

        # 5th request from Worker A must be blocked
        res_a3 = await worker_a.check_ip(client_ip, redis_client=client_a)
        assert res_a3.allowed is False
        assert res_a3.remaining == 0
        assert res_a3.retry_after >= 1

        # 6th request from Worker B must also be blocked
        res_b3 = await worker_b.check_ip(client_ip, redis_client=client_b)
        assert res_b3.allowed is False
        assert res_b3.remaining == 0
        assert res_b3.retry_after >= 1

    finally:
        try:
            key = worker_a.get_ip_key(client_ip)
            await client_a.delete(key)
        except RedisError as exc:
            logging.getLogger("supportflow.test").warning(
                "Redis test key cleanup failed: %s", type(exc).__name__
            )
        finally:
            await client_a.aclose()
            await client_b.aclose()
            await pool_a.disconnect()
            await pool_b.disconnect()


# ---------------------------------------------------------------------------
# 5. Account Identifier HMAC Key Consistency & Non-Reversibility
# ---------------------------------------------------------------------------


def test_account_identifier_hmac_consistency_and_isolation(
    test_settings: Settings,
) -> None:
    """Verify HMAC hashing is deterministic, non-reversible, and case-normalized."""
    secret = test_settings.JWT_SECRET_KEY

    # Case insensitivity and whitespace stripping
    hash1 = hash_account_identifier("Operator@SupportFlow.io", secret_key=secret)
    hash2 = hash_account_identifier("operator@supportflow.io", secret_key=secret)
    hash3 = hash_account_identifier("  operator@supportflow.io  ", secret_key=secret)
    assert hash1 == hash2 == hash3
    assert len(hash1) == 64  # HMAC-SHA256 hex digest

    # Different account yields distinct hash
    hash_other = hash_account_identifier("victim@company.com", secret_key=secret)
    assert hash1 != hash_other

    # Key format in RateLimiter never leaks the plain email
    limiter = RateLimiter(
        policy=RateLimitPolicy(limit=5, window=900),
        namespace="auth.login.account",
        settings_obj=test_settings,
    )
    account_key = limiter.get_account_key("Operator@SupportFlow.io")
    assert "Operator" not in account_key
    assert "supportflow.io" not in account_key
    assert account_key.startswith("rl:auth.login.account:account:")
    assert account_key.endswith(hash1)


# ---------------------------------------------------------------------------
# 6. Namespace Isolation Between Distinct Policies
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_namespace_isolation_between_distinct_policies(
    redis_client: aioredis.Redis,
    test_settings: Settings,
) -> None:
    """Verify that requests on namespace A do not consume rate tokens on namespace B."""
    ns_ip = f"ns_ip_{uuid.uuid4().hex[:8]}"
    ns_account = f"ns_acct_{uuid.uuid4().hex[:8]}"

    limiter_ip = RateLimiter(
        policy=RateLimitPolicy(limit=2, window=60),
        namespace=ns_ip,
        settings_obj=test_settings,
    )
    limiter_account = RateLimiter(
        policy=RateLimitPolicy(limit=2, window=60),
        namespace=ns_account,
        settings_obj=test_settings,
    )

    test_ident = "common_identifier"

    try:
        # Exhaust limiter_ip budget
        r1 = await limiter_ip.check(test_ident, redis_client=redis_client)
        assert r1.allowed is True
        assert r1.remaining == 1

        r2 = await limiter_ip.check(test_ident, redis_client=redis_client)
        assert r2.allowed is True
        assert r2.remaining == 0

        r3 = await limiter_ip.check(test_ident, redis_client=redis_client)
        assert r3.allowed is False

        # limiter_account must still have full budget remaining
        r_acct = await limiter_account.check(test_ident, redis_client=redis_client)
        assert r_acct.allowed is True
        assert r_acct.remaining == 1

    finally:
        try:
            await redis_client.delete(limiter_ip.get_key(test_ident))
            await redis_client.delete(limiter_account.get_key(test_ident))
        except RedisError as exc:
            logging.getLogger("supportflow.test").warning(
                "Redis test key cleanup failed: %s", type(exc).__name__
            )


# ---------------------------------------------------------------------------
# 7. Account Lockout & Counter Reset (clear_account)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_account_failure_accumulation_and_clear_on_success(
    redis_client: aioredis.Redis,
    test_namespace: str,
    test_settings: Settings,
) -> None:
    """Verify that failed attempts accumulate toward lockout and clear_account resets the budget."""
    policy = RateLimitPolicy(limit=3, window=900)
    limiter = RateLimiter(
        policy=policy,
        namespace=test_namespace,
        settings_obj=test_settings,
    )
    email = "agent@company.com"

    try:
        # 1. Non-consuming check initially permits attempts
        pre_check = await limiter.check_account(
            email, consume=False, redis_client=redis_client
        )
        assert pre_check.allowed is True
        assert pre_check.remaining == 3

        # 2. Record 2 failed attempts
        f1 = await limiter.record_account_failure(email, redis_client=redis_client)
        assert f1.allowed is True
        assert f1.remaining == 2

        f2 = await limiter.record_account_failure(email, redis_client=redis_client)
        assert f2.allowed is True
        assert f2.remaining == 1

        # 3. Third failed attempt exhausts the remaining budget
        f3 = await limiter.record_account_failure(email, redis_client=redis_client)
        assert f3.allowed is True
        assert f3.remaining == 0

        # 4. Subsequent check or 4th attempt triggers lockout
        locked_check = await limiter.check_account(
            email, consume=False, redis_client=redis_client
        )
        assert locked_check.allowed is False
        assert locked_check.remaining == 0
        assert locked_check.retry_after >= 1

        f4 = await limiter.record_account_failure(email, redis_client=redis_client)
        assert f4.allowed is False
        assert f4.remaining == 0

        # 5. Successful login resets failure counter
        await limiter.clear_account(email, redis_client=redis_client)

        # 6. Budget is immediately fully restored
        restored = await limiter.check_account(
            email, consume=False, redis_client=redis_client
        )
        assert restored.allowed is True
        assert restored.remaining == 3

    finally:
        try:
            key = limiter.get_account_key(email)
            await redis_client.delete(key)
        except RedisError as exc:
            logging.getLogger("supportflow.test").warning(
                "Redis test key cleanup failed: %s", type(exc).__name__
            )
