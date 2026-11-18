"""SupportFlow Sliding-Window Rate Limiting Engine.

Provides distributed, atomic rate limiting backed by Redis sorted sets (ZSET),
trusted reverse proxy IP resolution with CIDR filtering, dual-key tracking (IP and HMAC account),
and RFC 6585 compliant HTTP 429 response handling.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import hashlib
import hmac
import ipaddress
import logging
from typing import Annotated, Any, Final
import uuid

from fastapi import Depends, HTTPException, Request, status
import redis.asyncio as aioredis
from redis.exceptions import RedisError

from app.core.config import Settings, settings as default_settings
from app.core.redis import get_redis_client, redis_manager

logger = logging.getLogger("supportflow.rate_limit")
logger.disabled = False

# Reserved identifier for requests where direct client peer socket is unavailable
UNKNOWN_CLIENT_IDENTIFIER: Final[str] = "unknown_client"


# ---------------------------------------------------------------------------
# Trusted Reverse Proxy Resolution
# ---------------------------------------------------------------------------


class TrustedProxyResolver:
    """Resolves authentic client IP from HTTP requests by validating reverse proxy hops."""

    def __init__(
        self,
        trusted_proxies: list[str] | None = None,
        settings_obj: Settings | None = None,
    ) -> None:
        cfg = settings_obj or default_settings
        raw_proxies = (
            trusted_proxies
            if trusted_proxies is not None
            else cfg.RATE_LIMIT_TRUSTED_PROXIES
        )
        self._trusted_networks: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...] = tuple(
            self._parse_network(p) for p in raw_proxies if p and p.strip()
        )

    @staticmethod
    def _parse_network(entry: str) -> ipaddress.IPv4Network | ipaddress.IPv6Network:
        clean = entry.strip()
        net = ipaddress.ip_network(clean, strict=False)
        if net.prefixlen == 0:
            raise ValueError(f"Trusted proxy CIDR cannot be a wildcard: {clean!r}")
        return net

    @staticmethod
    def normalize_ip(raw_ip: str) -> str:
        """Normalize IPv4, IPv6, and IPv4-mapped IPv6 addresses consistently."""
        cleaned = raw_ip.strip()
        try:
            addr = ipaddress.ip_address(cleaned)
            mapped = getattr(addr, "ipv4_mapped", None)
            if mapped is not None:
                return str(mapped)
            return str(addr)
        except ValueError:
            return cleaned

    def is_trusted(self, ip_str: str) -> bool:
        """Check if an IP address falls within any configured trusted proxy network."""
        try:
            addr = ipaddress.ip_address(self.normalize_ip(ip_str))
            return any(addr in net for net in self._trusted_networks)
        except ValueError:
            return False

    def resolve(self, request: Request) -> str:
        """Extract the authentic client IP address from a FastAPI/Starlette request.

        - If direct peer is not a trusted proxy, X-Forwarded-For is ignored.
        - If direct peer is a trusted proxy, X-Forwarded-For is traversed right-to-left
          until the first untrusted hop is found.
        - Malformed hops safely fall back to the direct peer IP.
        """
        if request.client is None or not request.client.host:
            # Direct peer socket is unavailable or missing.
            # Never treat as local loopback (127.0.0.1); use reserved unknown identifier
            # and never trust forwarded headers.
            return UNKNOWN_CLIENT_IDENTIFIER

        peer_ip = request.client.host
        norm_peer = self.normalize_ip(peer_ip)

        # 1. If direct peer is not a trusted proxy, do not trust any forwarded headers
        if not self.is_trusted(norm_peer):
            return norm_peer

        # 2. Direct peer is trusted; inspect X-Forwarded-For header
        forwarded = request.headers.get("X-Forwarded-For")
        if not forwarded or not forwarded.strip():
            return norm_peer

        raw_hops = [h.strip() for h in forwarded.split(",") if h.strip()]
        if not raw_hops:
            return norm_peer

        # 3. Traverse right-to-left (nearest proxy backwards towards client)
        for raw_hop in reversed(raw_hops):
            norm_hop = self.normalize_ip(raw_hop)
            try:
                hop_addr = ipaddress.ip_address(norm_hop)
            except ValueError:
                logger.warning(
                    "Malformed IP in X-Forwarded-For header; falling back to direct peer."
                )
                return norm_peer

            if not self.is_trusted(norm_hop):
                # First untrusted hop found: authentic client IP
                return str(hop_addr)

        # All hops in X-Forwarded-For were trusted proxies; return the leftmost hop
        return self.normalize_ip(raw_hops[0])


# ---------------------------------------------------------------------------
# Rate Limit Policy & Result Data Structures
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class RateLimitPolicy:
    """Defines a rate limit policy: max requests permitted in a sliding time window."""

    limit: int
    window: int  # in seconds

    def __post_init__(self) -> None:
        if isinstance(self.limit, bool) or not isinstance(self.limit, int) or self.limit <= 0:
            raise ValueError(
                f"RateLimitPolicy limit must be a positive integer (not boolean), got {self.limit!r}"
            )
        if isinstance(self.window, bool) or not isinstance(self.window, int) or self.window <= 0:
            raise ValueError(
                f"RateLimitPolicy window must be a positive integer (not boolean), got {self.window!r}"
            )


@dataclass(frozen=True, slots=True)
class RateLimitResult:
    """Result of evaluating a rate limit policy."""

    allowed: bool
    limit: int
    remaining: int
    retry_after: int  # seconds to wait before retrying (0 if allowed)
    reset: int  # epoch timestamp in seconds when the current window resets


class RateLimitExceededException(HTTPException):
    """HTTP 429 exception raised when a rate limit is exceeded."""

    def __init__(
        self,
        result: RateLimitResult,
        detail: str = "Too many requests. Please try again later.",
    ) -> None:
        headers = {
            "Retry-After": str(result.retry_after),
            "X-RateLimit-Limit": str(result.limit),
            "X-RateLimit-Remaining": str(result.remaining),
            "X-RateLimit-Reset": str(result.reset),
        }
        super().__init__(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=detail,
            headers=headers,
        )
        self.result = result


# ---------------------------------------------------------------------------
# Key Derivation & HMAC Helpers
# ---------------------------------------------------------------------------


def hash_account_identifier(identifier: str, secret_key: str | None = None) -> str:
    """Generate a keyed HMAC-SHA256 hex digest for sensitive account identifiers (e.g. emails).

    Ensures zero plaintext account identities or PII are stored in Redis keys.
    """
    key = (secret_key or default_settings.JWT_SECRET_KEY).encode("utf-8")
    normalized = identifier.strip().lower().encode("utf-8")
    return hmac.new(
        key,
        b"rate_limit_account_v1:" + normalized,
        hashlib.sha256,
    ).hexdigest()


# ---------------------------------------------------------------------------
# Atomic Redis Sliding Window Lua Script
# ---------------------------------------------------------------------------

SLIDING_WINDOW_LUA_SCRIPT: Final[str] = """
-- KEYS[1]: rate limit sorted set key
-- ARGV[1]: window in seconds
-- ARGV[2]: limit (max allowed requests)
-- ARGV[3]: unique event member ID
-- ARGV[4]: consume flag (1 = consume token if allowed, 0 = check only)

local key = KEYS[1]
local window = tonumber(ARGV[1])
local limit = tonumber(ARGV[2])
local member = ARGV[3]
local consume = tonumber(ARGV[4])

-- 1. Get Redis server time in milliseconds
local time_res = redis.call('TIME')
local now_sec = tonumber(time_res[1])
local now_usec = tonumber(time_res[2])
local now_ms = (now_sec * 1000) + math.floor(now_usec / 1000)
local window_ms = window * 1000

-- 2. Remove expired entries outside the sliding window
local clear_before = now_ms - window_ms
redis.call('ZREMRANGEBYSCORE', key, '-inf', clear_before)

-- 3. Count remaining entries in the window
local current_count = redis.call('ZCARD', key)

local oldest_score = nil
if current_count > 0 then
    local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
    if oldest and #oldest >= 2 then
        oldest_score = tonumber(oldest[2])
    end
end

if current_count >= limit then
    -- Over limit: calculate retry-after based on oldest entry in window
    local retry_after = 1
    local reset_sec = now_sec + window
    if oldest_score ~= nil then
        local oldest_sec = oldest_score / 1000
        reset_sec = math.ceil(oldest_sec + window)
        retry_after = reset_sec - now_sec
        if retry_after < 1 then retry_after = 1 end
    end
    return {0, limit, 0, retry_after, reset_sec}
else
    -- Under limit
    if consume == 1 then
        redis.call('ZADD', key, now_ms, member)
        redis.call('EXPIRE', key, window + 1)
        current_count = current_count + 1
        if oldest_score == nil then
            oldest_score = now_ms
        end
    end

    local remaining = limit - current_count
    if remaining < 0 then remaining = 0 end

    local reset_sec = now_sec + window
    if oldest_score ~= nil then
        reset_sec = math.ceil((oldest_score / 1000) + window)
    end

    return {1, limit, remaining, 0, reset_sec}
end
"""


# ---------------------------------------------------------------------------
# RateLimiter Dependency & Service Engine
# ---------------------------------------------------------------------------


class RateLimiter:
    """Sliding-window rate limiter utilizing atomic Redis sorted sets."""

    def __init__(
        self,
        policy: RateLimitPolicy,
        namespace: str = "default",
        *,
        proxy_resolver: TrustedProxyResolver | None = None,
        fail_open: bool | None = None,
        enabled: bool | None = None,
        settings_obj: Settings | None = None,
    ) -> None:
        self.policy = policy
        self.namespace = namespace
        self._settings = settings_obj or default_settings
        self.proxy_resolver = proxy_resolver or TrustedProxyResolver(
            settings_obj=self._settings
        )
        self._fail_open = fail_open
        self._enabled = enabled

    @property
    def enabled(self) -> bool:
        """Return True if rate limiting is enabled."""
        if self._enabled is not None:
            return self._enabled
        return bool(self._settings.RATE_LIMIT_ENABLED)

    @property
    def fail_open(self) -> bool:
        """Return True if the limiter fails open on Redis errors."""
        if self._fail_open is not None:
            return self._fail_open
        return bool(self._settings.RATE_LIMIT_FAIL_OPEN)

    def get_key(self, identifier: str) -> str:
        """Construct the Redis key for an arbitrary identifier under this namespace."""
        return f"rl:{self.namespace}:{identifier}"

    def get_ip_key(self, client_ip: str) -> str:
        """Construct the Redis key for an IP address."""
        norm_ip = TrustedProxyResolver.normalize_ip(client_ip)
        return f"rl:{self.namespace}:ip:{norm_ip}"

    def get_account_key(self, account_identifier: str) -> str:
        """Construct the Redis key for a sensitive account identifier (using HMAC)."""
        h = hash_account_identifier(
            account_identifier, secret_key=self._settings.JWT_SECRET_KEY
        )
        return f"rl:{self.namespace}:account:{h}"

    async def check(
        self,
        identifier: str,
        *,
        policy: RateLimitPolicy | None = None,
        consume: bool = True,
        redis_client: aioredis.Redis | None = None,
    ) -> RateLimitResult:
        """Evaluate a rate limit decision atomically against Redis."""
        active_policy = policy or self.policy

        if not self.enabled:
            return RateLimitResult(
                allowed=True,
                limit=active_policy.limit,
                remaining=active_policy.limit,
                retry_after=0,
                reset=0,
            )

        client = redis_client or redis_manager.get_client()
        key = self.get_key(identifier)
        event_id = uuid.uuid4().hex

        try:
            res = await client.eval(
                SLIDING_WINDOW_LUA_SCRIPT,
                1,
                key,
                str(active_policy.window),
                str(active_policy.limit),
                event_id,
                str(1 if consume else 0),
            )
            return RateLimitResult(
                allowed=bool(res[0]),
                limit=int(res[1]),
                remaining=int(res[2]),
                retry_after=int(res[3]),
                reset=int(res[4]),
            )
        except (RedisError, OSError, asyncio.TimeoutError) as exc:
            if self.fail_open:
                logger.warning(
                    "Redis rate limit check failed for namespace '%s' (limit=%d, window=%ds, error=%s); failing open.",
                    self.namespace,
                    active_policy.limit,
                    active_policy.window,
                    type(exc).__name__,
                )
                return RateLimitResult(
                    allowed=True,
                    limit=active_policy.limit,
                    remaining=active_policy.limit,
                    retry_after=0,
                    reset=0,
                )
            else:
                logger.error(
                    "Redis rate limit check failed for namespace '%s' (limit=%d, window=%ds, error=%s); failing closed.",
                    self.namespace,
                    active_policy.limit,
                    active_policy.window,
                    type(exc).__name__,
                )
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Authentication service temporarily unavailable",
                ) from exc

    async def check_ip(
        self,
        client_ip: str,
        *,
        policy: RateLimitPolicy | None = None,
        consume: bool = True,
        redis_client: aioredis.Redis | None = None,
    ) -> RateLimitResult:
        """Convenience method to check rate limit for a client IP."""
        norm_ip = TrustedProxyResolver.normalize_ip(client_ip)
        return await self.check(
            identifier=f"ip:{norm_ip}",
            policy=policy,
            consume=consume,
            redis_client=redis_client,
        )

    async def check_account(
        self,
        account_identifier: str,
        *,
        policy: RateLimitPolicy | None = None,
        consume: bool = False,
        redis_client: aioredis.Redis | None = None,
    ) -> RateLimitResult:
        """Check rate limit for an account identifier without consuming a token by default.

        Supports account-based login safety: evaluate whether the account is currently
        throttled prior to credential verification.
        """
        h = hash_account_identifier(
            account_identifier, secret_key=self._settings.JWT_SECRET_KEY
        )
        return await self.check(
            identifier=f"account:{h}",
            policy=policy,
            consume=consume,
            redis_client=redis_client,
        )

    async def record_account_failure(
        self,
        account_identifier: str,
        *,
        policy: RateLimitPolicy | None = None,
        redis_client: aioredis.Redis | None = None,
    ) -> RateLimitResult:
        """Record an authentication failure against an account identifier."""
        h = hash_account_identifier(
            account_identifier, secret_key=self._settings.JWT_SECRET_KEY
        )
        return await self.check(
            identifier=f"account:{h}",
            policy=policy,
            consume=True,
            redis_client=redis_client,
        )

    async def clear_account(
        self,
        account_identifier: str,
        *,
        redis_client: aioredis.Redis | None = None,
    ) -> None:
        """Clear rate limit history for an account (e.g. after successful login)."""
        client = redis_client or redis_manager.get_client()
        key = self.get_account_key(account_identifier)
        try:
            await client.delete(key)
        except (RedisError, OSError, asyncio.TimeoutError) as exc:
            logger.warning(
                "Failed to clear rate limit account counter for namespace '%s' (error=%s)",
                self.namespace,
                type(exc).__name__,
            )

    async def __call__(
        self,
        request: Request,
        redis_client: Annotated[aioredis.Redis, Depends(get_redis_client)],
    ) -> RateLimitResult:
        """FastAPI dependency evaluation: extracts client IP and enforces rate limit."""
        client_ip = self.proxy_resolver.resolve(request)
        result = await self.check_ip(
            client_ip=client_ip,
            policy=self.policy,
            consume=True,
            redis_client=redis_client,
        )
        if not result.allowed:
            raise RateLimitExceededException(result)
        return result
