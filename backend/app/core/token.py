"""SupportFlow JWT Token Service and Cryptographic Utilities.

Provides secure JSON Web Token (JWT) generation, strict signature verification,
algorithm pinning, standard claims enforcement, and high-entropy refresh token hashing.
"""

from __future__ import annotations

import hashlib
import logging
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, Final

import jwt

from app.core.config import Settings
from app.core.config import settings as default_settings

logger = logging.getLogger("supportflow.token")

# Reserved JWT claims that cannot be overwritten by extra_claims
RESERVED_CLAIMS: Final[frozenset[str]] = frozenset({
    "sub",
    "jti",
    "iat",
    "exp",
    "nbf",
    "iss",
    "aud",
    "type",
})


class TokenError(Exception):
    """Base exception for all token-related operations."""


class TokenConfigurationError(TokenError):
    """Raised when token configuration (e.g., secret key, algorithm) is invalid."""


class TokenInvalidError(TokenError):
    """Raised when a token is structurally malformed, forged, or fails validation."""


class TokenExpiredError(TokenInvalidError):
    """Raised when a token has passed its expiration timestamp."""


class TokenReplayError(TokenError):
    """Raised when an already revoked token is re-used (potential token theft/replay attack)."""


def get_jwt_signing_key(settings_obj: Settings | None = None) -> str:
    """Return the configured JWT secret signing key.

    Args:
        settings_obj: Optional Settings instance; defaults to application settings.

    Returns:
        The secret key string.

    Raises:
        TokenConfigurationError: If the secret key is invalid or configuration checks fail.
    """
    cfg = settings_obj or default_settings
    if hasattr(cfg, "validate_jwt_security"):
        try:
            cfg.validate_jwt_security()
        except (ValueError, AttributeError) as exc:
            raise TokenConfigurationError(str(exc)) from exc

    key = getattr(cfg, "JWT_SECRET_KEY", None)
    if not key or not isinstance(key, str) or not key.strip():
        raise TokenConfigurationError("JWT_SECRET_KEY is empty or unconfigured.")
    return key


def create_access_token(
    user_id: uuid.UUID | str,
    *,
    extra_claims: dict[str, Any] | None = None,
    expires_delta: timedelta | None = None,
    settings_obj: Settings | None = None,
) -> str:
    """Create a cryptographically signed JWT access token.

    Args:
        user_id: UUID of the authenticated user.
        extra_claims: Optional dictionary of additional claims.
        expires_delta: Optional custom token expiration duration.
        settings_obj: Optional Settings instance; defaults to application settings.

    Returns:
        Encoded and signed JWT access token string.

    Raises:
        TokenInvalidError: If user_id is invalid or extra_claims attempt to overwrite reserved claims.
        TokenConfigurationError: If secret key or algorithm configuration is invalid.
    """
    cfg = settings_obj or default_settings

    # Validate user_id
    if isinstance(user_id, uuid.UUID):
        sub_val = str(user_id)
    elif isinstance(user_id, str):
        cleaned_sub = user_id.strip()
        try:
            parsed_uuid = uuid.UUID(cleaned_sub)
            sub_val = str(parsed_uuid)
        except (ValueError, AttributeError) as exc:
            raise TokenInvalidError(f"Invalid user_id for token subject: '{user_id}'. Must be a valid UUID.") from exc
    else:
        raise TokenInvalidError("user_id must be a UUID instance or a valid UUID string.")

    # Validate extra claims
    if extra_claims:
        for claim in extra_claims:
            if claim in RESERVED_CLAIMS:
                raise TokenInvalidError(
                    f"Cannot overwrite reserved JWT claim '{claim}' with extra_claims."
                )

    now = datetime.now(UTC)
    if expires_delta is not None:
        if expires_delta.total_seconds() <= 0:
            raise TokenInvalidError("expires_delta must be positive.")
        exp_time = now + expires_delta
    else:
        exp_time = now + timedelta(minutes=cfg.ACCESS_TOKEN_EXPIRE_MINUTES)

    jti_val = str(uuid.uuid4())

    payload: dict[str, Any] = {
        "sub": sub_val,
        "jti": jti_val,
        "iat": now,
        "exp": exp_time,
        "iss": cfg.JWT_ISSUER,
        "aud": cfg.JWT_AUDIENCE,
        "type": "access",
    }

    if extra_claims:
        payload.update(extra_claims)

    secret_key = get_jwt_signing_key(cfg)

    try:
        return jwt.encode(payload, secret_key, algorithm=cfg.JWT_ALGORITHM)
    except Exception as exc:
        raise TokenConfigurationError(f"Failed to encode JWT access token: {exc}") from exc


def verify_access_token(
    token: str,
    *,
    settings_obj: Settings | None = None,
) -> dict[str, Any]:
    """Verify and decode a JWT access token with strict claims and algorithm pinning.

    Args:
        token: Raw JWT access token string.
        settings_obj: Optional Settings instance; defaults to application settings.

    Returns:
        Decoded payload dictionary.

    Raises:
        TokenInvalidError: If token is malformed, signature invalid, or missing required claims.
        TokenExpiredError: If token has expired.
        TokenConfigurationError: If algorithm configuration is invalid.
    """
    if not token or not isinstance(token, str) or not token.strip():
        raise TokenInvalidError("Token must be a non-empty string.")

    cfg = settings_obj or default_settings
    secret_key = get_jwt_signing_key(cfg)

    try:
        payload = jwt.decode(
            token.strip(),
            secret_key,
            algorithms=[cfg.JWT_ALGORITHM],
            issuer=cfg.JWT_ISSUER,
            audience=cfg.JWT_AUDIENCE,
            options={
                "verify_signature": True,
                "verify_exp": True,
                "verify_iat": True,
                "verify_iss": True,
                "verify_aud": True,
                "require": ["sub", "jti", "iat", "exp", "iss", "aud"],
            },
        )
    except jwt.ExpiredSignatureError as exc:
        raise TokenExpiredError("Access token has expired.") from exc
    except jwt.InvalidAlgorithmError as exc:
        raise TokenConfigurationError(f"Invalid or untrusted JWT algorithm: {exc}") from exc
    except jwt.PyJWTError as exc:
        raise TokenInvalidError(f"Token verification failed: {exc}") from exc

    # Validate token type claim
    token_type = payload.get("type")
    if token_type != "access":
        raise TokenInvalidError(f"Invalid token type '{token_type}', expected 'access'.")

    # Validate subject UUID
    sub_str = payload.get("sub")
    if not sub_str:
        raise TokenInvalidError("Token subject (sub) claim is missing or empty.")
    try:
        uuid.UUID(str(sub_str))
    except (ValueError, AttributeError) as exc:
        raise TokenInvalidError(f"Token subject '{sub_str}' is not a valid UUID.") from exc

    return payload


def generate_refresh_token() -> str:
    """Generate a cryptographically secure, high-entropy raw refresh token.

    Returns:
        A URL-safe string containing 256 bits (32 bytes) of random entropy.
    """
    return secrets.token_urlsafe(32)


def hash_refresh_token(raw_token: str) -> str:
    """Hash a raw refresh token using SHA-256 for persistent database storage.

    Raw refresh tokens are never persisted to the database.

    Args:
        raw_token: High-entropy raw refresh token string.

    Returns:
        64-character lowercase hexadecimal SHA-256 digest string.

    Raises:
        TypeError: If raw_token is not a string.
        ValueError: If raw_token is empty or whitespace-only.
    """
    if not isinstance(raw_token, str):
        raise TypeError("Refresh token must be a string.")
    clean = raw_token.strip()
    if not clean:
        raise ValueError("Refresh token cannot be empty.")
    return hashlib.sha256(clean.encode("utf-8")).hexdigest()
