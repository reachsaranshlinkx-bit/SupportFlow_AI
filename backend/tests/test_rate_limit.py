"""Unit tests for sliding-window rate limiting, trusted proxy resolution, and HTTP 429 responses."""

from __future__ import annotations

import asyncio
import math
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI, HTTPException, Request, status
from fastapi.testclient import TestClient
from redis.exceptions import ConnectionError as RedisConnectionError, RedisError

from app.core.config import Settings
from app.core.rate_limit import (
    RateLimiter,
    RateLimitExceededException,
    RateLimitPolicy,
    RateLimitResult,
    TrustedProxyResolver,
    UNKNOWN_CLIENT_IDENTIFIER,
    hash_account_identifier,
)

pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------------
# High-Fidelity In-Memory Mock of Redis Sliding Window Lua Execution
# ---------------------------------------------------------------------------


class MockRedisClient:
    """Deterministic in-memory mock of Redis client executing the sliding window Lua script."""

    def __init__(self, initial_time: float = 1700000000.0) -> None:
        self.current_time = initial_time
        # zsets: key -> list of (score_ms, member_id)
        self.zsets: dict[str, list[tuple[int, str]]] = {}
        self.should_fail: bool = False
        self.failure_exception: Exception = RedisConnectionError("Simulated Redis connection failure")
        self.eval_call_count: int = 0
        self.delete_calls: list[str] = []

    def set_time(self, t: float) -> None:
        self.current_time = t

    def advance_time(self, seconds: float) -> None:
        self.current_time += seconds

    async def eval(
        self,
        script: str,
        numkeys: int,
        key: str,
        window_str: str,
        limit_str: str,
        member: str,
        consume_str: str,
    ) -> list[int]:
        self.eval_call_count += 1
        if self.should_fail:
            raise self.failure_exception

        window = int(window_str)
        limit = int(limit_str)
        consume = int(consume_str)

        now_sec = int(self.current_time)
        now_usec = int((self.current_time - now_sec) * 1000000)
        now_ms = (now_sec * 1000) + (now_usec // 1000)
        window_ms = window * 1000

        # 1. Purge expired entries older than (now_ms - window_ms)
        clear_before = now_ms - window_ms
        entries = self.zsets.get(key, [])
        entries = [e for e in entries if e[0] > clear_before]
        if key in self.zsets:
            if entries:
                self.zsets[key] = entries
            else:
                del self.zsets[key]

        current_count = len(entries)
        oldest_score = entries[0][0] if current_count > 0 else None

        # 2. Check if limit exceeded
        if current_count >= limit:
            retry_after = 1
            reset_sec = now_sec + window
            if oldest_score is not None:
                oldest_sec = oldest_score / 1000
                reset_sec = int(math.ceil(oldest_sec + window))
                retry_after = reset_sec - now_sec
                if retry_after < 1:
                    retry_after = 1
            return [0, limit, 0, retry_after, reset_sec]
        else:
            if consume == 1:
                entries.append((now_ms, member))
                self.zsets[key] = entries
                current_count += 1
                if oldest_score is None:
                    oldest_score = now_ms

            remaining = limit - current_count
            if remaining < 0:
                remaining = 0

            reset_sec = now_sec + window
            if oldest_score is not None:
                reset_sec = int(math.ceil((oldest_score / 1000) + window))

            return [1, limit, remaining, 0, reset_sec]

    async def delete(self, *keys: str) -> int:
        if self.should_fail:
            raise self.failure_exception
        count = 0
        for k in keys:
            self.delete_calls.append(k)
            if k in self.zsets:
                del self.zsets[k]
                count += 1
        return count


def _build_mock_request(
    peer_ip: str | None = "127.0.0.1",
    forwarded_for: str | None = None,
) -> Request:
    """Helper to construct a mock Starlette/FastAPI Request with headers and client peer."""
    scope: dict[str, Any] = {
        "type": "http",
        "method": "POST",
        "path": "/api/v1/test",
        "headers": [],
    }
    if peer_ip is not None:
        scope["client"] = (peer_ip, 54321)
    else:
        scope["client"] = None

    if forwarded_for is not None:
        scope["headers"].append((b"x-forwarded-for", forwarded_for.encode("utf-8")))

    return Request(scope)


# ---------------------------------------------------------------------------
# 1. TrustedProxyResolver Tests
# ---------------------------------------------------------------------------


def test_trusted_proxy_resolver_direct_untrusted_ignores_forwarded():
    """Verify that an untrusted direct peer cannot spoof client IP via X-Forwarded-For."""
    resolver = TrustedProxyResolver(trusted_proxies=["127.0.0.1/32", "::1/128"])
    req = _build_mock_request(peer_ip="203.0.113.55", forwarded_for="1.1.1.1, 8.8.8.8")

    resolved_ip = resolver.resolve(req)
    # Forwarded header MUST be ignored because 203.0.113.55 is not a trusted proxy
    assert resolved_ip == "203.0.113.55"


def test_trusted_proxy_resolver_trusted_peer_extracts_client():
    """Verify that a trusted proxy peer correctly yields the client IP from X-Forwarded-For."""
    resolver = TrustedProxyResolver(trusted_proxies=["127.0.0.1/32", "::1/128"])
    req = _build_mock_request(peer_ip="127.0.0.1", forwarded_for="198.51.100.25")

    resolved_ip = resolver.resolve(req)
    assert resolved_ip == "198.51.100.25"


def test_trusted_proxy_resolver_multi_hop_chain_traversal():
    """Verify right-to-left traversal across multiple intermediate trusted proxy hops."""
    resolver = TrustedProxyResolver(
        trusted_proxies=["127.0.0.1/32", "10.0.0.0/8", "172.16.0.0/12"]
    )
    # Chain: authentic_client (198.51.100.7) -> proxy1 (172.16.0.5) -> proxy2 (10.0.0.2) -> peer (10.0.0.1)
    req = _build_mock_request(
        peer_ip="10.0.0.1",
        forwarded_for="198.51.100.7, 172.16.0.5, 10.0.0.2",
    )

    resolved_ip = resolver.resolve(req)
    assert resolved_ip == "198.51.100.7"


def test_trusted_proxy_resolver_all_hops_trusted_returns_leftmost():
    """Verify that if all hops in the chain are trusted proxies, the leftmost proxy is returned."""
    resolver = TrustedProxyResolver(trusted_proxies=["10.0.0.0/8"])
    req = _build_mock_request(peer_ip="10.0.0.1", forwarded_for="10.0.0.3, 10.0.0.2")

    resolved_ip = resolver.resolve(req)
    assert resolved_ip == "10.0.0.3"


def test_trusted_proxy_resolver_malformed_ip_falls_back_to_peer():
    """Verify that malformed IP strings in X-Forwarded-For safely fall back to peer IP."""
    resolver = TrustedProxyResolver(trusted_proxies=["127.0.0.1/32", "10.0.0.0/8"])
    req1 = _build_mock_request(peer_ip="127.0.0.1", forwarded_for="invalid-ip-format")
    assert resolver.resolve(req1) == "127.0.0.1"

    req2 = _build_mock_request(peer_ip="127.0.0.1", forwarded_for="203.0.113.1, <script>evil</script>, 10.0.0.1")
    assert resolver.resolve(req2) == "127.0.0.1"


def test_trusted_proxy_resolver_ipv4_mapped_ipv6_normalized():
    """Verify IPv4-mapped IPv6 addresses (e.g. ::ffff:192.0.2.1) are normalized to IPv4."""
    resolver = TrustedProxyResolver(trusted_proxies=["127.0.0.1/32"])
    req = _build_mock_request(peer_ip="127.0.0.1", forwarded_for="::ffff:198.51.100.1")

    assert resolver.resolve(req) == "198.51.100.1"


def test_trusted_proxy_resolver_ipv6_handling():
    """Verify pure IPv6 addresses are handled correctly."""
    resolver = TrustedProxyResolver(trusted_proxies=["::1/128"])
    req = _build_mock_request(peer_ip="::1", forwarded_for="2001:db8::cafe:1")

    assert resolver.resolve(req) == "2001:db8::cafe:1"


def test_trusted_proxy_resolver_missing_client():
    """Verify safe fallback to UNKNOWN_CLIENT_IDENTIFIER when request.client is None."""
    resolver = TrustedProxyResolver(trusted_proxies=["127.0.0.1/32"])
    req = _build_mock_request(peer_ip=None, forwarded_for="198.51.100.1")

    # Forwarded headers MUST NOT be trusted when direct peer is unavailable
    resolved = resolver.resolve(req)
    assert resolved == UNKNOWN_CLIENT_IDENTIFIER
    assert resolved != "127.0.0.1"

    # Fallback is deterministic
    assert resolver.resolve(req) == UNKNOWN_CLIENT_IDENTIFIER


@pytest.mark.asyncio
async def test_missing_client_does_not_bypass_rate_limiting():
    """Verify that requests with missing client information share the unknown budget and are throttled."""
    mock_redis = MockRedisClient()
    policy = RateLimitPolicy(limit=2, window=60)
    limiter = RateLimiter(policy=policy, namespace="missing_client_test")

    req = _build_mock_request(peer_ip=None, forwarded_for="1.2.3.4")

    # Request 1 & 2 succeed
    r1 = await limiter(req, redis_client=mock_redis)
    assert r1.allowed is True
    assert r1.remaining == 1

    r2 = await limiter(req, redis_client=mock_redis)
    assert r2.allowed is True
    assert r2.remaining == 0

    # Request 3 is throttled with HTTP 429
    with pytest.raises(RateLimitExceededException) as exc_info:
        await limiter(req, redis_client=mock_redis)
    assert exc_info.value.status_code == status.HTTP_429_TOO_MANY_REQUESTS


@pytest.mark.parametrize("wildcard", ["0.0.0.0/0", "::/0"])
def test_trusted_proxy_resolver_wildcard_rejected(wildcard: str):
    """Verify wildcard CIDRs are rejected during resolver initialization."""
    with pytest.raises(ValueError) as exc_info:
        TrustedProxyResolver(trusted_proxies=[wildcard])
    assert "Trusted proxy CIDR cannot be a wildcard" in str(exc_info.value)


# ---------------------------------------------------------------------------
# 2. RateLimitPolicy and RateLimitResult Validation Tests
# ---------------------------------------------------------------------------


def test_rate_limit_policy_valid():
    """Verify creation of valid RateLimitPolicy."""
    policy = RateLimitPolicy(limit=10, window=60)
    assert policy.limit == 10
    assert policy.window == 60


@pytest.mark.parametrize("invalid_limit", [0, -1, -100])
def test_rate_limit_policy_invalid_limit_rejected(invalid_limit: int):
    """Verify non-positive limits raise ValueError."""
    with pytest.raises(ValueError) as exc_info:
        RateLimitPolicy(limit=invalid_limit, window=60)
    assert "must be a positive integer" in str(exc_info.value)


@pytest.mark.parametrize("invalid_window", [0, -5, -60])
def test_rate_limit_policy_invalid_window_rejected(invalid_window: int):
    """Verify non-positive windows raise ValueError."""
    with pytest.raises(ValueError) as exc_info:
        RateLimitPolicy(limit=10, window=invalid_window)
    assert "must be a positive integer" in str(exc_info.value)


@pytest.mark.parametrize("bool_val", [True, False])
def test_rate_limit_policy_boolean_limit_rejected(bool_val: bool):
    """Verify Python booleans are strictly rejected as limits."""
    with pytest.raises(ValueError) as exc_info:
        RateLimitPolicy(limit=bool_val, window=60)
    assert "not boolean" in str(exc_info.value)


@pytest.mark.parametrize("bool_val", [True, False])
def test_rate_limit_policy_boolean_window_rejected(bool_val: bool):
    """Verify Python booleans are strictly rejected as windows."""
    with pytest.raises(ValueError) as exc_info:
        RateLimitPolicy(limit=10, window=bool_val)
    assert "not boolean" in str(exc_info.value)
    assert "must be a positive integer" in str(exc_info.value)


# ---------------------------------------------------------------------------
# 3. Sliding Window Decisions, Expiration, and Retry-After Tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sliding_window_allows_requests_under_limit():
    """Verify requests under the limit are allowed with strictly decrementing remaining count."""
    mock_redis = MockRedisClient(initial_time=1700000000.0)
    policy = RateLimitPolicy(limit=3, window=60)
    limiter = RateLimiter(policy=policy, namespace="test_allow")

    # Request 1
    r1 = await limiter.check_ip("192.168.1.10", redis_client=mock_redis)
    assert r1.allowed is True
    assert r1.limit == 3
    assert r1.remaining == 2
    assert r1.retry_after == 0

    # Request 2
    r2 = await limiter.check_ip("192.168.1.10", redis_client=mock_redis)
    assert r2.allowed is True
    assert r2.remaining == 1

    # Request 3 (last permitted)
    r3 = await limiter.check_ip("192.168.1.10", redis_client=mock_redis)
    assert r3.allowed is True
    assert r3.remaining == 0


@pytest.mark.asyncio
async def test_sliding_window_blocks_when_limit_reached():
    """Verify requests exceeding the limit are blocked with retry-after calculation."""
    mock_redis = MockRedisClient(initial_time=1700000000.0)
    policy = RateLimitPolicy(limit=2, window=60)
    limiter = RateLimiter(policy=policy, namespace="test_block")

    await limiter.check_ip("192.168.1.10", redis_client=mock_redis)
    await limiter.check_ip("192.168.1.10", redis_client=mock_redis)

    # 3rd request should be blocked
    mock_redis.advance_time(10.0)  # t = 1700000010.0
    r3 = await limiter.check_ip("192.168.1.10", redis_client=mock_redis)
    assert r3.allowed is False
    assert r3.limit == 2
    assert r3.remaining == 0
    # Oldest request was at 1700000000.0 with 60s window -> expires at 1700000060.0
    # Current time is 1700000010.0 -> retry_after should be 50s
    assert r3.retry_after == 50
    assert r3.reset == 1700000060


@pytest.mark.asyncio
async def test_sliding_window_expiration_and_recovery():
    """Verify that after the sliding window elapses, the budget resets deterministically."""
    mock_redis = MockRedisClient(initial_time=1700000000.0)
    policy = RateLimitPolicy(limit=2, window=60)
    limiter = RateLimiter(policy=policy, namespace="test_expiry")

    await limiter.check_ip("192.168.1.10", redis_client=mock_redis)
    await limiter.check_ip("192.168.1.10", redis_client=mock_redis)

    # Over limit
    r_blocked = await limiter.check_ip("192.168.1.10", redis_client=mock_redis)
    assert r_blocked.allowed is False

    # Advance time past window (61 seconds)
    mock_redis.advance_time(61.0)

    # Both old requests are now outside the window
    r_recovered = await limiter.check_ip("192.168.1.10", redis_client=mock_redis)
    assert r_recovered.allowed is True
    assert r_recovered.remaining == 1


@pytest.mark.asyncio
async def test_sliding_window_partial_recovery():
    """Verify that individual requests roll off the sliding window incrementally."""
    mock_redis = MockRedisClient(initial_time=1700000000.0)
    policy = RateLimitPolicy(limit=2, window=60)
    limiter = RateLimiter(policy=policy, namespace="test_partial")

    # Request 1 at t=0
    await limiter.check_ip("10.0.0.1", redis_client=mock_redis)

    # Request 2 at t=30
    mock_redis.advance_time(30.0)
    await limiter.check_ip("10.0.0.1", redis_client=mock_redis)

    # At t=35, limit is reached
    mock_redis.advance_time(5.0)
    r_blocked = await limiter.check_ip("10.0.0.1", redis_client=mock_redis)
    assert r_blocked.allowed is False

    # At t=65 (65s after Request 1), Request 1 has expired, but Request 2 (age 35s) remains
    mock_redis.advance_time(30.0)  # total t = 65
    r_partial = await limiter.check_ip("10.0.0.1", redis_client=mock_redis)
    assert r_partial.allowed is True
    # Exactly 1 spot was freed, and consumed by r_partial -> remaining is 0
    assert r_partial.remaining == 0

    # Next immediate request at t=65 should be blocked
    r_blocked_again = await limiter.check_ip("10.0.0.1", redis_client=mock_redis)
    assert r_blocked_again.allowed is False


# ---------------------------------------------------------------------------
# 4. Namespace & HMAC Account Identity Tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_independent_limiter_namespaces():
    """Verify that different namespaces do not collide or share budgets."""
    mock_redis = MockRedisClient()
    policy = RateLimitPolicy(limit=1, window=60)

    limiter_login = RateLimiter(policy=policy, namespace="login")
    limiter_register = RateLimiter(policy=policy, namespace="register")

    # Consume token on login
    r_login1 = await limiter_login.check_ip("10.0.0.1", redis_client=mock_redis)
    assert r_login1.allowed is True

    # Login is now exhausted
    r_login2 = await limiter_login.check_ip("10.0.0.1", redis_client=mock_redis)
    assert r_login2.allowed is False

    # Register with same IP is completely unaffected
    r_reg1 = await limiter_register.check_ip("10.0.0.1", redis_client=mock_redis)
    assert r_reg1.allowed is True


def test_hmac_account_identity_protection():
    """Verify keyed HMAC generation masks PII and handles normalization."""
    raw_email = "User.Name+Test@Example.COM"
    secret = "test-secret-key-at-least-32-chars-long"

    h1 = hash_account_identifier(raw_email, secret_key=secret)
    h2 = hash_account_identifier("  user.name+test@example.com  ", secret_key=secret)

    # Normalized identically
    assert h1 == h2
    assert len(h1) == 64  # SHA-256 hex digest length
    # Plaintext PII must NOT be present in digest
    assert "user" not in h1
    assert "example" not in h1

    # Different secret generates different hash
    h3 = hash_account_identifier(raw_email, secret_key="different-secret-key-32-chars-long")
    assert h1 != h3


# ---------------------------------------------------------------------------
# 5. Account-Based Login Safety Tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_check_account_consume_false_does_not_increment():
    """Verify check_account with consume=False checks limit without recording an attempt."""
    mock_redis = MockRedisClient()
    policy = RateLimitPolicy(limit=3, window=900)
    limiter = RateLimiter(policy=policy, namespace="login_account")

    # Call check_account 10 times in peek mode
    for _ in range(10):
        res = await limiter.check_account("victim@example.com", redis_client=mock_redis)
        assert res.allowed is True
        assert res.remaining == 3

    # Zero events were actually recorded
    assert len(mock_redis.zsets) == 0


@pytest.mark.asyncio
async def test_record_account_failure_and_subsequent_lockout():
    """Verify that recording failures exhausts the account limit and locks out subsequent attempts."""
    mock_redis = MockRedisClient()
    policy = RateLimitPolicy(limit=2, window=900)
    limiter = RateLimiter(policy=policy, namespace="login_account")

    # 1. First failure
    f1 = await limiter.record_account_failure("user@example.com", redis_client=mock_redis)
    assert f1.allowed is True
    assert f1.remaining == 1

    # 2. Second failure
    f2 = await limiter.record_account_failure("user@example.com", redis_client=mock_redis)
    assert f2.allowed is True
    assert f2.remaining == 0

    # 3. Third check (before authentication) is blocked!
    peek = await limiter.check_account("user@example.com", redis_client=mock_redis)
    assert peek.allowed is False
    assert peek.retry_after > 0


@pytest.mark.asyncio
async def test_clear_account_resets_failure_counter():
    """Verify that clear_account removes the lockout key after successful login."""
    mock_redis = MockRedisClient()
    policy = RateLimitPolicy(limit=1, window=900)
    limiter = RateLimiter(policy=policy, namespace="login_account")

    await limiter.record_account_failure("user@example.com", redis_client=mock_redis)
    locked = await limiter.check_account("user@example.com", redis_client=mock_redis)
    assert locked.allowed is False

    # User successfully authenticates and clears account failures
    await limiter.clear_account("user@example.com", redis_client=mock_redis)

    # Account is immediately unlocked
    unlocked = await limiter.check_account("user@example.com", redis_client=mock_redis)
    assert unlocked.allowed is True


# ---------------------------------------------------------------------------
# 6. Resilience, Fail-Open, Fail-Closed, and Disabled Config Tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_redis_connection_error_fail_open_true():
    """Verify that when Redis is down and fail_open is True, requests are allowed."""
    mock_redis = MockRedisClient()
    mock_redis.should_fail = True

    policy = RateLimitPolicy(limit=5, window=60)
    limiter = RateLimiter(policy=policy, namespace="resilience", fail_open=True)

    result = await limiter.check_ip("192.168.1.1", redis_client=mock_redis)
    assert result.allowed is True
    assert result.remaining == 5
    assert result.retry_after == 0


@pytest.mark.asyncio
async def test_redis_connection_error_fail_closed_false():
    """Verify that when Redis is down and fail_open is False, HTTP 503 is raised."""
    mock_redis = MockRedisClient()
    mock_redis.should_fail = True

    policy = RateLimitPolicy(limit=5, window=60)
    limiter = RateLimiter(policy=policy, namespace="resilience", fail_open=False)

    with pytest.raises(HTTPException) as exc_info:
        await limiter.check_ip("192.168.1.1", redis_client=mock_redis)

    assert exc_info.value.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
    assert "temporarily unavailable" in exc_info.value.detail


@pytest.mark.asyncio
async def test_privacy_safe_logging_on_redis_failure(caplog: pytest.LogCaptureFixture):
    """Verify that Redis error logging does not expose raw IPs, emails, or full keys."""
    mock_redis = MockRedisClient()
    mock_redis.should_fail = True

    policy = RateLimitPolicy(limit=5, window=60)
    limiter = RateLimiter(policy=policy, namespace="privacy_test", fail_open=True)

    client_ip = "198.51.100.99"
    email = "sensitive.user@company.com"

    with caplog.at_level("WARNING"):
        await limiter.check_ip(client_ip, redis_client=mock_redis)
        await limiter.clear_account(email, redis_client=mock_redis)

    log_output = caplog.text

    # Raw identifiers MUST NOT appear in application logs
    assert client_ip not in log_output
    assert email not in log_output
    assert "sensitive.user" not in log_output
    assert "rl:" not in log_output  # full Redis key omitted

    # Safe diagnostic metadata MUST appear
    assert "privacy_test" in log_output
    assert "failing open" in log_output
    assert "limit=5" in log_output
    assert "window=60s" in log_output
    assert "ConnectionError" in log_output
    assert "Failed to clear rate limit account counter" in log_output


@pytest.mark.asyncio
async def test_rate_limiting_disabled_globally():
    """Verify that when rate limiting is disabled, requests bypass Redis completely."""
    mock_redis = MockRedisClient()
    policy = RateLimitPolicy(limit=1, window=60)
    limiter = RateLimiter(policy=policy, namespace="disabled_test", enabled=False)

    for _ in range(5):
        res = await limiter.check_ip("192.168.1.1", redis_client=mock_redis)
        assert res.allowed is True

    # Zero calls made to Redis
    assert mock_redis.eval_call_count == 0


# ---------------------------------------------------------------------------
# 7. FastAPI Dependency & HTTP 429 Response Headers Tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_fastapi_dependency_rate_limit_exceeded_raises_429():
    """Verify dependency raises RateLimitExceededException with RFC 6585 headers."""
    mock_redis = MockRedisClient()
    policy = RateLimitPolicy(limit=1, window=60)
    limiter = RateLimiter(policy=policy, namespace="dep_test")

    req = _build_mock_request(peer_ip="192.0.2.10")

    # 1st request succeeds
    r1 = await limiter(req, redis_client=mock_redis)
    assert r1.allowed is True

    # 2nd request raises RateLimitExceededException
    with pytest.raises(RateLimitExceededException) as exc_info:
        await limiter(req, redis_client=mock_redis)

    exc = exc_info.value
    assert exc.status_code == status.HTTP_429_TOO_MANY_REQUESTS
    assert "Retry-After" in exc.headers
    assert exc.headers["X-RateLimit-Limit"] == "1"
    assert exc.headers["X-RateLimit-Remaining"] == "0"
    assert "X-RateLimit-Reset" in exc.headers


def test_http_429_json_response_contract():
    """Verify complete HTTP response contract through FastAPI TestClient."""
    app = FastAPI()
    mock_redis = MockRedisClient()
    policy = RateLimitPolicy(limit=1, window=60)
    limiter = RateLimiter(policy=policy, namespace="http_test")

    @app.post("/test-rate-limit")
    async def route(request: Request):
        return await limiter(request, redis_client=mock_redis)

    client = TestClient(app)

    # 1. Allowed request
    res1 = client.post("/test-rate-limit")
    assert res1.status_code == status.HTTP_200_OK

    # 2. Throttled request
    res2 = client.post("/test-rate-limit")
    assert res2.status_code == status.HTTP_429_TOO_MANY_REQUESTS
    assert "Retry-After" in res2.headers
    assert res2.headers["X-RateLimit-Limit"] == "1"
    assert res2.headers["X-RateLimit-Remaining"] == "0"
    assert "X-RateLimit-Reset" in res2.headers

    # Check error response body
    data = res2.json()
    assert "detail" in data or "error" in data


# ---------------------------------------------------------------------------
# 8. High-Concurrency Race Condition Testing
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_concurrent_atomic_rate_limiting():
    """Verify atomic serial execution under high concurrent load using asyncio.gather."""
    mock_redis = MockRedisClient()
    # Limit: exactly 5 requests allowed in 60 seconds
    policy = RateLimitPolicy(limit=5, window=60)
    limiter = RateLimiter(policy=policy, namespace="concurrency_test")

    # Fire 25 simultaneous concurrent requests from the same client IP
    tasks = [
        limiter.check_ip("192.168.1.100", redis_client=mock_redis)
        for _ in range(25)
    ]
    results: list[RateLimitResult] = await asyncio.gather(*tasks)

    allowed_results = [r for r in results if r.allowed]
    denied_results = [r for r in results if not r.allowed]

    # Exactly 5 allowed, exactly 20 denied
    assert len(allowed_results) == 5
    assert len(denied_results) == 20

    # For allowed requests, remaining counts must span {4, 3, 2, 1, 0}
    remaining_counts = sorted(r.remaining for r in allowed_results)
    assert remaining_counts == [0, 1, 2, 3, 4]

    # For denied requests, remaining count must be 0 and retry_after must be positive
    for r in denied_results:
        assert r.remaining == 0
        assert r.retry_after > 0
