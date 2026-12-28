"""SupportFlow Authentication & Session Management Endpoints.

Implements native authentication endpoints adhering to Phase 3 Milestone 4 specifications:
- POST /register: User registration with Argon2id password hashing and anti-enumeration timing protection.
- POST /login: Credential verification, anti-timing dummy hashes, dual transport (HttpOnly cookies vs JSON).
- POST /refresh: Single-use refresh token rotation with replay attack detection and CSRF validation.
- POST /logout: Session revocation and cookie cleanup.
- GET /me: Current user profile resolution with workspace membership filtering.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
import time
import uuid
from datetime import UTC, datetime
from typing import Annotated, Final
from urllib.parse import urlparse

import redis.asyncio as aioredis
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import get_current_active_user, get_redis
from app.core.audit import (
    AuditEventType,
    AuditOutcome,
    log_audit_event,
    mask_ip_address,
)
from app.core.config import Settings
from app.core.config import settings as default_settings
from app.core.rate_limit import (
    RateLimiter,
    RateLimitExceededException,
    RateLimitPolicy,
    TrustedProxyResolver,
    hash_account_identifier,
)
from app.core.security import get_password_hash, verify_password_timing_safe
from app.core.token import (
    TokenExpiredError,
    TokenInvalidError,
    TokenReplayError,
    hash_refresh_token,
)
from app.db.session import get_db_session
from app.models.membership import MembershipStatus, WorkspaceMembership
from app.models.token import RefreshToken
from app.models.user import User
from app.schemas.auth import (
    AuthTokenResponse,
    LogoutRequest,
    MessageResponse,
    RegistrationResponse,
    TokenRefreshRequest,
    TokenRefreshResponse,
    UserLoginRequest,
    UserProfileResponse,
    UserProfileUpdateRequest,
    UserRegisterRequest,
    UserResponse,
    UserWorkspaceMembershipSummary,
)
from app.services.session import (
    create_token_session,
    revoke_token,
    rotate_refresh_token,
)

logger = logging.getLogger("supportflow.auth")

router = APIRouter()

# Cookie and Header Constants
CSRF_COOKIE_NAME: Final[str] = "supportflow_csrf_token"
REFRESH_COOKIE_NAME: Final[str] = "supportflow_refresh_token"
CSRF_HEADER_NAME: Final[str] = "X-CSRF-Token"

# Approved CSRF token lifetime: 7 days (604,800 seconds, matches refresh token TTL)
CSRF_TOKEN_LIFETIME_SECONDS: Final[int] = 7 * 86400
CSRF_MAX_FUTURE_SKEW_SECONDS: Final[int] = 60  # 60 seconds clock skew tolerance

# Rate Limiters & IP Resolution
proxy_resolver = TrustedProxyResolver()

register_ip_limiter = RateLimiter(
    policy=RateLimitPolicy(*default_settings.RATE_LIMIT_REGISTER_IP),
    namespace="auth:register",
    proxy_resolver=proxy_resolver,
)

login_ip_limiter = RateLimiter(
    policy=RateLimitPolicy(*default_settings.RATE_LIMIT_LOGIN_IP),
    namespace="auth:login:ip",
    proxy_resolver=proxy_resolver,
)

login_account_limiter = RateLimiter(
    policy=RateLimitPolicy(*default_settings.RATE_LIMIT_LOGIN_ACCOUNT),
    namespace="auth:login:account",
    proxy_resolver=proxy_resolver,
)

refresh_ip_limiter = RateLimiter(
    policy=RateLimitPolicy(*default_settings.RATE_LIMIT_REFRESH_IP),
    namespace="auth:refresh:ip",
    proxy_resolver=proxy_resolver,
)


# ---------------------------------------------------------------------------
# Cryptographic CSRF & Origin Validation Helpers
# ---------------------------------------------------------------------------


def get_csrf_signing_key(settings_obj: Settings) -> bytes:
    """Derive a purpose-specific CSRF signing key from JWT_SECRET_KEY."""
    return hmac.new(
        settings_obj.JWT_SECRET_KEY.encode("utf-8"),
        b"supportflow-csrf-purpose-key-v1",
        hashlib.sha256,
    ).digest()


def create_csrf_token(
    family_id: uuid.UUID,
    *,
    timestamp: int | None = None,
    entropy: str | None = None,
    settings_obj: Settings | None = None,
) -> str:
    """Generate a signed, timestamped CSRF token bound to a refresh token family.

    Format: <entropy>.<family_id>.<timestamp>.<signature_hex>
    """
    cfg = settings_obj or default_settings
    key = get_csrf_signing_key(cfg)
    ts = timestamp if timestamp is not None else int(time.time())
    ent = entropy if entropy is not None else secrets.token_urlsafe(32)
    fam_str = str(family_id)
    payload = f"{ent}.{fam_str}.{ts}".encode()
    signature = hmac.new(key, payload, hashlib.sha256).hexdigest()
    return f"{ent}.{fam_str}.{ts}.{signature}"


def verify_csrf_token(
    token: str,
    expected_family_id: uuid.UUID,
    *,
    current_time: int | None = None,
    settings_obj: Settings | None = None,
) -> bool:
    """Verify CSRF token format, expiration, clock skew, family binding, and HMAC signature."""
    if not token or not isinstance(token, str):
        return False

    parts = token.split(".")
    if len(parts) != 4:
        return False

    entropy, fam_str, ts_str, signature = parts
    try:
        ts = int(ts_str)
    except (ValueError, TypeError):
        return False

    now = current_time if current_time is not None else int(time.time())

    # Reject future-dated tokens (> clock skew tolerance)
    if ts > now + CSRF_MAX_FUTURE_SKEW_SECONDS:
        return False

    # Reject expired tokens (> lifetime)
    if (now - ts) > CSRF_TOKEN_LIFETIME_SECONDS:
        return False

    # Check family ID match using constant-time comparison
    expected_fam_str = str(expected_family_id)
    if not hmac.compare_digest(fam_str, expected_fam_str):
        return False

    # Verify HMAC signature using constant-time comparison
    cfg = settings_obj or default_settings
    key = get_csrf_signing_key(cfg)
    payload = f"{entropy}.{fam_str}.{ts}".encode()
    expected_sig = hmac.new(key, payload, hashlib.sha256).hexdigest()

    return hmac.compare_digest(signature, expected_sig)


def extract_origin_from_url(url_str: str) -> str | None:
    """Extract normalized scheme://netloc from a full URL or origin string."""
    if not url_str or not isinstance(url_str, str):
        return None
    url_str = url_str.strip()
    try:
        parsed = urlparse(url_str)
        if parsed.scheme and parsed.netloc:
            return f"{parsed.scheme}://{parsed.netloc}".lower()
    except ValueError:
        return None
    return None


def get_request_origin(request: Request) -> str | None:
    """Extract normalized origin from Origin or Referer header."""
    origin_header = request.headers.get("Origin")
    if origin_header and origin_header.strip():
        return extract_origin_from_url(origin_header)

    referer_header = request.headers.get("Referer")
    if referer_header and referer_header.strip():
        return extract_origin_from_url(referer_header)

    return None


def is_origin_allowed(origin: str, settings_obj: Settings) -> bool:
    """Check if an origin is present in settings.BACKEND_CORS_ORIGINS."""
    normalized_origin = extract_origin_from_url(origin)
    if not normalized_origin:
        return False
    for allowed in settings_obj.BACKEND_CORS_ORIGINS:
        allowed_norm = extract_origin_from_url(allowed)
        if allowed_norm and hmac.compare_digest(normalized_origin, allowed_norm):
            return True
    return False


def validate_client_transport(
    request: Request,
    client_type: str,
    settings_obj: Settings,
) -> bool:
    """Enforce universal Origin and client_type security policy.

    Returns:
        True if browser transport is approved (cookies + CSRF).
        False if mobile/CLI transport is approved (JSON).

    Raises:
        HTTPException(403): If an untrusted Origin or Referer is supplied.
        HTTPException(400): If client_type and Origin presence conflict.
    """
    origin = get_request_origin(request)

    if origin is not None:
        # Browser-originated request detected
        if not is_origin_allowed(origin, settings_obj):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Untrusted origin or referer",
            )
        if client_type in ("mobile", "cli"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Browser requests cannot specify mobile or CLI client type",
            )
        return True
    else:
        # No browser origin headers present
        if client_type == "browser":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Browser client type requires Origin header",
            )
        return False


def set_auth_cookies(
    response: Response,
    refresh_token: str,
    csrf_token: str,
    settings_obj: Settings,
) -> None:
    """Set secure authentication and CSRF cookies on the HTTP response."""
    secure = settings_obj.is_production
    max_age = int(settings_obj.REFRESH_TOKEN_EXPIRE_DAYS * 86400)

    # HttpOnly refresh token cookie scoped strictly to auth endpoints
    response.set_cookie(
        key=REFRESH_COOKIE_NAME,
        value=refresh_token,
        max_age=max_age,
        path="/api/v1/auth",
        secure=secure,
        httponly=True,
        samesite="lax",
    )
    # JavaScript-readable CSRF token cookie scoped across application
    response.set_cookie(
        key=CSRF_COOKIE_NAME,
        value=csrf_token,
        max_age=max_age,
        path="/",
        secure=secure,
        httponly=False,
        samesite="lax",
    )


def clear_auth_cookies(
    response: Response,
    settings_obj: Settings,
) -> None:
    """Clear authentication and CSRF cookies on logout."""
    secure = settings_obj.is_production
    response.delete_cookie(
        key=REFRESH_COOKIE_NAME,
        path="/api/v1/auth",
        secure=secure,
        httponly=True,
        samesite="lax",
    )
    response.delete_cookie(
        key=CSRF_COOKIE_NAME,
        path="/",
        secure=secure,
        httponly=False,
        samesite="lax",
    )


# ---------------------------------------------------------------------------
# Authentication Endpoints
# ---------------------------------------------------------------------------


@router.post(
    "/register",
    response_model=RegistrationResponse,
    status_code=status.HTTP_200_OK,
    summary="Register a new user account",
    description="Registers a new user account with Argon2id password hashing. Returns a neutral response to prevent user enumeration.",
)
async def register(
    req: UserRegisterRequest,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db_session)],
    redis_client: Annotated[aioredis.Redis, Depends(get_redis)],
) -> RegistrationResponse:
    """Register a new user account with timing and enumeration defenses."""
    client_ip = proxy_resolver.resolve(request)
    masked_ip = mask_ip_address(client_ip)

    # 1. IP-based rate limiting check
    ip_res = await register_ip_limiter.check_ip(client_ip, redis_client=redis_client)
    if not ip_res.allowed:
        log_audit_event(
            AuditEventType.RATE_LIMIT_EXCEEDED,
            AuditOutcome.RATE_LIMITED,
            metadata={
                "scope": "auth.register",
                "limit": ip_res.limit,
                "window": register_ip_limiter.policy.window,
                "remaining": ip_res.remaining,
                "retry_after": ip_res.retry_after,
                "client_ip_masked": masked_ip,
            },
        )
        raise RateLimitExceededException(ip_res)

    # 2. Compute Argon2id hash upfront for constant CPU execution time
    hashed_password = get_password_hash(req.password)

    # 3. Prepare new user entity (default is_active=True, is_verified=False)
    new_user = User(
        email=req.email,
        full_name=req.full_name,
        hashed_password=hashed_password,
        is_active=True,
        is_verified=False,
    )

    # 4. Insert using nested transaction (savepoint) to handle duplicate email collision
    is_expected_collision = False
    try:
        async with db.begin_nested():
            db.add(new_user)
            await db.flush()
    except IntegrityError as exc:
        orig = getattr(exc, "orig", None)
        sqlstate = getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)
        err_msg = str(exc).lower()

        if (
            (sqlstate == "23505" or "uniqueviolation" in type(orig).__name__.lower() or "23505" in err_msg)
            and "uq_users_lower_email" in err_msg
        ):
            is_expected_collision = True

        if is_expected_collision:
            # Generic warning without logging email or user PII
            logger.warning("User registration collision suppressed for unique email index constraint.")
        else:
            raise

    # 5. Outer db.commit() outside the IntegrityError handler
    await db.commit()

    # 6. Audit successful registration only after database commit and only if genuinely created
    if not is_expected_collision:
        account_hash = hash_account_identifier(req.email)
        log_audit_event(
            AuditEventType.AUTH_REGISTER_SUCCESS,
            AuditOutcome.SUCCESS,
            actor_id=new_user.id,
            metadata={
                "client_ip_masked": masked_ip,
                "target_identifier_hash": account_hash,
            },
        )

    return RegistrationResponse(message="Registration request received.")


@router.post(
    "/login",
    response_model=AuthTokenResponse,
    status_code=status.HTTP_200_OK,
    summary="Authenticate user and issue tokens",
    description="Authenticates credentials and issues access JWT and refresh token via cookies or JSON based on client type.",
)
async def login(
    req: UserLoginRequest,
    request: Request,
    response: Response,
    db: Annotated[AsyncSession, Depends(get_db_session)],
    redis_client: Annotated[aioredis.Redis, Depends(get_redis)],
) -> AuthTokenResponse:
    """Authenticate user credentials and deliver tokens via dual transport."""
    client_ip = proxy_resolver.resolve(request)
    masked_ip = mask_ip_address(client_ip)
    account_hash = hash_account_identifier(req.email)

    # 1. IP-based rate limiting check (mitigates volumetric Argon2id compute DoS)
    ip_res = await login_ip_limiter.check_ip(client_ip, redis_client=redis_client)
    if not ip_res.allowed:
        log_audit_event(
            AuditEventType.RATE_LIMIT_EXCEEDED,
            AuditOutcome.RATE_LIMITED,
            metadata={
                "scope": "auth.login.ip",
                "limit": ip_res.limit,
                "window": login_ip_limiter.policy.window,
                "remaining": ip_res.remaining,
                "retry_after": ip_res.retry_after,
                "client_ip_masked": masked_ip,
            },
        )
        raise RateLimitExceededException(ip_res)

    # 2. Account-based lockout evaluation (non-consuming check prior to CPU-heavy password verification)
    acct_check_res = await login_account_limiter.check_account(
        req.email,
        consume=False,
        redis_client=redis_client,
    )
    if not acct_check_res.allowed:
        log_audit_event(
            AuditEventType.RATE_LIMIT_EXCEEDED,
            AuditOutcome.RATE_LIMITED,
            metadata={
                "scope": "auth.login.account",
                "limit": acct_check_res.limit,
                "window": login_account_limiter.policy.window,
                "remaining": acct_check_res.remaining,
                "retry_after": acct_check_res.retry_after,
                "client_ip_masked": masked_ip,
                "target_identifier_hash": account_hash,
            },
        )
        raise RateLimitExceededException(
            acct_check_res,
            detail="Account temporarily locked due to too many failed attempts. Please try again later.",
        )

    # 3. Enforce universal Origin and client_type security policy
    is_browser = validate_client_transport(
        request=request,
        client_type=req.client_type,
        settings_obj=default_settings,
    )

    # 4. Case-insensitive user lookup, excluding soft-deleted accounts
    stmt = select(User).where(
        func.lower(User.email) == req.email.lower(),
        User.deleted_at.is_(None),
    )
    result = await db.execute(stmt)
    user = result.scalar_one_or_none()

    # 5. Constant-time password verification against stored hash or dummy hash
    stored_hash = user.hashed_password if user is not None else None
    if not verify_password_timing_safe(req.password, stored_hash):
        # Verification failed! Record account failure in Redis (for both existing and non-existing accounts)
        record_res = await login_account_limiter.record_account_failure(
            req.email,
            redis_client=redis_client,
        )
        current_failures = record_res.limit - record_res.remaining
        log_audit_event(
            AuditEventType.AUTH_LOGIN_FAILURE,
            AuditOutcome.FAILED,
            actor_id=user.id if user is not None else None,
            reason_code="invalid_credentials",
            metadata={
                "client_ip_masked": masked_ip,
                "target_identifier_hash": account_hash,
                "failure_count": current_failures,
            },
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )

    # 6. Inactive account verification after successful credential match
    if not user.is_active:
        log_audit_event(
            AuditEventType.AUTH_LOGIN_FAILURE,
            AuditOutcome.DENIED,
            actor_id=user.id,
            reason_code="inactive_account",
            metadata={
                "client_ip_masked": masked_ip,
                "target_identifier_hash": account_hash,
            },
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Inactive user account",
        )

    # 7. Credential match is valid! Clear the account failure counter
    await login_account_limiter.clear_account(req.email, redis_client=redis_client)

    # 8. Create new session token pair
    user_agent = request.headers.get("User-Agent")

    token_pair = await create_token_session(
        db,
        user_id=user.id,
        user_agent=user_agent,
        ip_address=client_ip,
        settings_obj=default_settings,
    )

    # 9. Update last_login_at timestamp and commit transaction
    user.last_login_at = datetime.now(UTC)
    await db.commit()

    # 10. Audit successful login strictly after transaction commit
    log_audit_event(
        AuditEventType.AUTH_LOGIN_SUCCESS,
        AuditOutcome.SUCCESS,
        actor_id=user.id,
        metadata={
            "client_ip_masked": masked_ip,
            "target_identifier_hash": account_hash,
        },
    )

    # 11. Deliver tokens according to client transport
    user_response = UserResponse.model_validate(user)

    if is_browser:
        csrf_tok = create_csrf_token(token_pair.family_id, settings_obj=default_settings)
        set_auth_cookies(
            response=response,
            refresh_token=token_pair.refresh_token,
            csrf_token=csrf_tok,
            settings_obj=default_settings,
        )
        return AuthTokenResponse(
            access_token=token_pair.access_token,
            token_type="Bearer",
            expires_in=token_pair.expires_in,
            refresh_token=None,
            csrf_token=csrf_tok,
            user=user_response,
        )
    else:
        return AuthTokenResponse(
            access_token=token_pair.access_token,
            token_type="Bearer",
            expires_in=token_pair.expires_in,
            refresh_token=token_pair.refresh_token,
            csrf_token=None,
            user=user_response,
        )


@router.post(
    "/refresh",
    response_model=TokenRefreshResponse,
    status_code=status.HTTP_200_OK,
    summary="Rotate refresh token and issue new access token",
    description="Rotates a single-use refresh token. Supports HttpOnly cookies with CSRF validation or JSON transport for mobile/CLI.",
)
async def refresh(
    request: Request,
    response: Response,
    db: Annotated[AsyncSession, Depends(get_db_session)],
    redis_client: Annotated[aioredis.Redis, Depends(get_redis)],
    body: TokenRefreshRequest | None = None,
) -> TokenRefreshResponse:
    """Rotate single-use refresh token and issue new token pair."""
    client_ip = proxy_resolver.resolve(request)
    masked_ip = mask_ip_address(client_ip)

    # 1. IP-based rate limiting check
    ip_res = await refresh_ip_limiter.check_ip(client_ip, redis_client=redis_client)
    if not ip_res.allowed:
        log_audit_event(
            AuditEventType.RATE_LIMIT_EXCEEDED,
            AuditOutcome.RATE_LIMITED,
            metadata={
                "scope": "auth.refresh",
                "limit": ip_res.limit,
                "window": refresh_ip_limiter.policy.window,
                "remaining": ip_res.remaining,
                "retry_after": ip_res.retry_after,
                "client_ip_masked": masked_ip,
            },
        )
        raise RateLimitExceededException(ip_res)

    # 2. Determine transport mechanism (cookie takes precedence)
    cookie_refresh = request.cookies.get(REFRESH_COOKIE_NAME)
    actor_id: uuid.UUID | None = None

    if cookie_refresh:
        # Browser transport mode
        is_browser = True
        raw_refresh = cookie_refresh

        # Enforce allowlisted Origin / Referer
        origin = get_request_origin(request)
        if not origin or not is_origin_allowed(origin, default_settings):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Untrusted or missing origin for cookie refresh",
            )

        # Enforce double-submit CSRF matching
        header_csrf = request.headers.get(CSRF_HEADER_NAME)
        cookie_csrf = request.cookies.get(CSRF_COOKIE_NAME)
        if not header_csrf or not cookie_csrf:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="CSRF token missing",
            )
        if not hmac.compare_digest(header_csrf, cookie_csrf):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="CSRF token mismatch",
            )

        # Resolve refresh token record from database to verify family binding before rotation
        token_hash = hash_refresh_token(raw_refresh)
        stmt = select(RefreshToken).where(RefreshToken.token_hash == token_hash)
        res = await db.execute(stmt)
        token_record = res.scalar_one_or_none()

        if token_record is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or unknown refresh token",
            )

        # Validate signed CSRF token bound to family_id
        if not verify_csrf_token(header_csrf, token_record.family_id, settings_obj=default_settings):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Invalid or expired CSRF token",
            )
        actor_id = token_record.user_id
    else:
        # Mobile/CLI JSON transport mode
        is_browser = False

        # Reject browser-originated requests attempting to bypass cookie transport
        origin = get_request_origin(request)
        if origin is not None:
            if not is_origin_allowed(origin, default_settings):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Untrusted origin or referer",
                )
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Browser requests must use cookie transport",
            )

        raw_refresh = body.refresh_token if body else None
        if not raw_refresh or not isinstance(raw_refresh, str) or not raw_refresh.strip():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Refresh token required in request body",
            )

    # 3. Call single-use token rotation service
    user_agent = request.headers.get("User-Agent")

    try:
        new_token_pair = await rotate_refresh_token(
            db,
            raw_refresh_token=raw_refresh,
            user_agent=user_agent,
            ip_address=client_ip,
            settings_obj=default_settings,
        )
    except TokenReplayError as exc:
        # CRITICAL REPLAY INVARIANCE CONTRACT:
        # rotate_refresh_token has revoked all tokens in the session family and flushed.
        # Commit the transaction so family revocation persists before returning 401.
        await db.commit()
        log_audit_event(
            AuditEventType.AUTH_TOKEN_REPLAY_DETECTED,
            AuditOutcome.REPLAY_DETECTED,
            actor_id=actor_id,
            reason_code="replay_detected",
            metadata={
                "client_ip_masked": masked_ip,
            },
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token replay detected",
        ) from exc
    except TokenExpiredError as exc:
        # Persist single-token revocation performed by service
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token has expired",
        ) from exc
    except TokenInvalidError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or unknown refresh token",
        ) from exc

    # 4. Commit successful rotation
    await db.commit()

    # 5. Audit successful rotation (never log raw token strings or hashes)
    log_audit_event(
        AuditEventType.AUTH_TOKEN_ROTATED,
        AuditOutcome.SUCCESS,
        actor_id=actor_id,
        metadata={
            "client_ip_masked": masked_ip,
        },
    )

    # 6. Deliver rotated tokens
    if is_browser:
        new_csrf = create_csrf_token(new_token_pair.family_id, settings_obj=default_settings)
        set_auth_cookies(
            response=response,
            refresh_token=new_token_pair.refresh_token,
            csrf_token=new_csrf,
            settings_obj=default_settings,
        )
        return TokenRefreshResponse(
            access_token=new_token_pair.access_token,
            token_type="Bearer",
            expires_in=new_token_pair.expires_in,
            refresh_token=None,
            csrf_token=new_csrf,
        )
    else:
        return TokenRefreshResponse(
            access_token=new_token_pair.access_token,
            token_type="Bearer",
            expires_in=new_token_pair.expires_in,
            refresh_token=new_token_pair.refresh_token,
            csrf_token=None,
        )


@router.post(
    "/logout",
    response_model=MessageResponse,
    status_code=status.HTTP_200_OK,
    summary="Terminate session and revoke refresh token",
    description=(
        "Revokes the presented refresh token and clears session cookies if applicable. "
        "Note: already-issued access JWTs remain valid until their expiration; immediate access "
        "token revocation is not performed."
    ),
)
async def logout(
    request: Request,
    response: Response,
    db: Annotated[AsyncSession, Depends(get_db_session)],
    body: LogoutRequest | None = None,
) -> MessageResponse:
    """Terminate authenticated session and revoke refresh token."""
    client_ip = proxy_resolver.resolve(request)
    masked_ip = mask_ip_address(client_ip)

    # 1. Determine transport mechanism (cookie takes precedence)
    cookie_refresh = request.cookies.get(REFRESH_COOKIE_NAME)
    actor_user_id: uuid.UUID | None = None

    if cookie_refresh:
        # Browser transport mode
        is_browser = True
        raw_refresh = cookie_refresh

        # Enforce allowlisted Origin / Referer
        origin = get_request_origin(request)
        if not origin or not is_origin_allowed(origin, default_settings):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Untrusted or missing origin for cookie logout",
            )

        # Enforce double-submit CSRF matching
        header_csrf = request.headers.get(CSRF_HEADER_NAME)
        cookie_csrf = request.cookies.get(CSRF_COOKIE_NAME)
        if not header_csrf or not cookie_csrf:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="CSRF token missing",
            )
        if not hmac.compare_digest(header_csrf, cookie_csrf):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="CSRF token mismatch",
            )

        # Resolve refresh token record to verify family binding
        token_hash = hash_refresh_token(raw_refresh)
        stmt = select(RefreshToken).where(RefreshToken.token_hash == token_hash)
        res = await db.execute(stmt)
        token_record = res.scalar_one_or_none()

        if token_record is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or unknown refresh token",
            )

        if not verify_csrf_token(header_csrf, token_record.family_id, settings_obj=default_settings):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Invalid or expired CSRF token",
            )
        actor_user_id = token_record.user_id
    else:
        # Mobile/CLI JSON transport mode
        is_browser = False

        origin = get_request_origin(request)
        if origin is not None:
            if not is_origin_allowed(origin, default_settings):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Untrusted origin or referer",
                )
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Browser requests must use cookie transport",
            )

        raw_refresh = body.refresh_token if body else None
        if not raw_refresh or not isinstance(raw_refresh, str) or not raw_refresh.strip():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Refresh token required in request body",
            )

    # 2. Revoke presented refresh token (handles repeated logout safely via idempotent revocation)
    if raw_refresh:
        await revoke_token(db, raw_refresh_token=raw_refresh)
    await db.commit()

    # 3. Clear session cookies for browser clients
    if is_browser:
        clear_auth_cookies(response, default_settings)

    # 4. Audit successful logout strictly after database commit
    log_audit_event(
        AuditEventType.AUTH_LOGOUT,
        AuditOutcome.SUCCESS,
        actor_id=actor_user_id,
        metadata={
            "client_ip_masked": masked_ip,
        },
    )

    return MessageResponse(message="Successfully logged out")


@router.get(
    "/me",
    response_model=UserProfileResponse,
    status_code=status.HTTP_200_OK,
    summary="Get current user profile",
    description=(
        "Retrieves the authenticated user profile. Inactive accounts receive HTTP 403. "
        "Workspace memberships are queried only for verified users."
    ),
)
async def get_me(
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> UserProfileResponse:
    """Retrieve authenticated user identity and active workspace memberships."""
    # 1. For unverified users, return workspaces=[] without querying membership data
    if not current_user.is_verified:
        return UserProfileResponse(
            id=current_user.id,
            email=current_user.email,
            full_name=current_user.full_name,
            is_active=current_user.is_active,
            is_verified=current_user.is_verified,
            created_at=current_user.created_at,
            workspaces=[],
        )

    # 2. For verified users, retrieve active memberships with eager-loaded workspaces
    stmt = (
        select(User)
        .where(User.id == current_user.id)
        .options(
            selectinload(User.memberships).selectinload(WorkspaceMembership.workspace),
        )
    )
    res = await db.execute(stmt)
    user_with_memberships = res.scalar_one()

    workspaces_summary: list[UserWorkspaceMembershipSummary] = []
    for m in user_with_memberships.memberships:
        if (
            m.status == MembershipStatus.ACTIVE
            and m.workspace is not None
            and m.workspace.deleted_at is None
        ):
            workspaces_summary.append(
                UserWorkspaceMembershipSummary(
                    workspace_id=m.workspace.id,
                    workspace_name=m.workspace.name,
                    workspace_slug=m.workspace.slug,
                    role=m.role,
                    status=m.status,
                )
            )

    return UserProfileResponse(
        id=user_with_memberships.id,
        email=user_with_memberships.email,
        full_name=user_with_memberships.full_name,
        is_active=user_with_memberships.is_active,
        is_verified=user_with_memberships.is_verified,
        created_at=user_with_memberships.created_at,
        workspaces=workspaces_summary,
    )


@router.patch(
    "/me",
    response_model=UserProfileResponse,
    status_code=status.HTTP_200_OK,
    summary="Update current user profile",
    description="Updates the authenticated user's full_name and returns the updated profile.",
)
async def update_me(
    payload: UserProfileUpdateRequest,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> UserProfileResponse:
    """Update the authenticated user's full_name."""
    current_user.full_name = payload.full_name
    await db.commit()
    await db.refresh(current_user)
    return await get_me(current_user=current_user, db=db)


__all__ = [
    "CSRF_COOKIE_NAME",
    "CSRF_HEADER_NAME",
    "CSRF_MAX_FUTURE_SKEW_SECONDS",
    "CSRF_TOKEN_LIFETIME_SECONDS",
    "REFRESH_COOKIE_NAME",
    "clear_auth_cookies",
    "create_csrf_token",
    "extract_origin_from_url",
    "get_csrf_signing_key",
    "get_request_origin",
    "is_origin_allowed",
    "router",
    "set_auth_cookies",
    "validate_client_transport",
    "verify_csrf_token",
]
