"""Unit tests for JWT token service, configuration security, and refresh token hashing.

Tests offline functionality, claim verification, algorithm pinning, token expiry,
tamper detection, and configuration enforcement.
"""

import hashlib
import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest

from app.core.config import Settings
from app.core.token import (
    RESERVED_CLAIMS,
    TokenConfigurationError,
    TokenExpiredError,
    TokenInvalidError,
    create_access_token,
    generate_refresh_token,
    get_jwt_signing_key,
    hash_refresh_token,
    verify_access_token,
)

pytestmark = pytest.mark.unit


# ==============================================================================
# Configuration & Security Settings Tests
# ==============================================================================


def test_production_rejects_missing_jwt_secret():
    """In production, omitting JWT_SECRET_KEY must raise ValueError in validate_jwt_security."""
    s = Settings(
        _env_file=None,
        ENVIRONMENT="production",
        POSTGRES_SERVER="prod-db.internal",
        POSTGRES_PORT=5432,
        POSTGRES_USER="prod_user",
        POSTGRES_PASSWORD="SuperSecureProdPassword123!",
        POSTGRES_DB="supportflow_prod",
    )
    with pytest.raises(ValueError) as exc_info:
        s.validate_jwt_security()
    err = str(exc_info.value)
    assert "JWT_SECRET_KEY must be explicitly configured" in err


def test_production_rejects_empty_jwt_secret():
    """In production, an empty or whitespace JWT_SECRET_KEY must be rejected."""
    s = Settings(
        _env_file=None,
        ENVIRONMENT="production",
        JWT_SECRET_KEY="   ",
        POSTGRES_SERVER="prod-db.internal",
        POSTGRES_PORT=5432,
        POSTGRES_USER="prod_user",
        POSTGRES_PASSWORD="SuperSecureProdPassword123!",
        POSTGRES_DB="supportflow_prod",
    )
    with pytest.raises(ValueError) as exc_info:
        s.validate_jwt_security()
    err = str(exc_info.value)
    assert "JWT_SECRET_KEY cannot be empty" in err


def test_production_rejects_short_jwt_secret():
    """In production, a secret key shorter than 32 characters must be rejected."""
    s = Settings(
        _env_file=None,
        ENVIRONMENT="production",
        JWT_SECRET_KEY="too-short-secret-key-12345",
        POSTGRES_SERVER="prod-db.internal",
        POSTGRES_PORT=5432,
        POSTGRES_USER="prod_user",
        POSTGRES_PASSWORD="SuperSecureProdPassword123!",
        POSTGRES_DB="supportflow_prod",
    )
    with pytest.raises(ValueError) as exc_info:
        s.validate_jwt_security()
    err = str(exc_info.value)
    assert "at least 32 characters long" in err


@pytest.mark.parametrize(
    "placeholder_secret",
    [
        "local-development-jwt-secret-key-change-this-in-production-min32chars",
        "secret",
        "changeme",
        "change-this",
        "jwt-secret",
        "password",
        "placeholder",
        "12345678901234567890123456789012",
        "test-secret-key-change-in-production",
        "your-secret-key",
        "default-secret-key",
    ],
)
def test_production_rejects_insecure_placeholder_jwt_secrets(placeholder_secret: str):
    """In production, known placeholder/insecure secret keys must be rejected."""
    s = Settings(
        _env_file=None,
        ENVIRONMENT="production",
        JWT_SECRET_KEY=placeholder_secret,
        POSTGRES_SERVER="prod-db.internal",
        POSTGRES_PORT=5432,
        POSTGRES_USER="prod_user",
        POSTGRES_PASSWORD="SuperSecureProdPassword123!",
        POSTGRES_DB="supportflow_prod",
    )
    with pytest.raises(ValueError) as exc_info:
        s.validate_jwt_security()
    err = str(exc_info.value)
    assert "Insecure, default, or placeholder JWT_SECRET_KEY cannot be used" in err


def test_production_accepts_valid_jwt_secret():
    """In production, a secure 32+ char key with valid DB config must succeed."""
    valid_key = "a" * 64
    s = Settings(
        _env_file=None,
        ENVIRONMENT="production",
        JWT_SECRET_KEY=valid_key,
        POSTGRES_SERVER="prod-db.internal",
        POSTGRES_PORT=5432,
        POSTGRES_USER="prod_user",
        POSTGRES_PASSWORD="SuperSecureProdPassword123!",
        POSTGRES_DB="supportflow_prod",
    )
    s.validate_jwt_security()
    assert s.JWT_SECRET_KEY == valid_key
    assert s.is_production is True


def test_development_accepts_default_jwt_secret():
    """In development, default settings succeed without explicit JWT_SECRET_KEY."""
    s = Settings(_env_file=None, ENVIRONMENT="development")
    s.validate_jwt_security()
    assert s.JWT_SECRET_KEY == "local-development-jwt-secret-key-change-this-in-production-min32chars"
    assert s.is_production is False


@pytest.mark.parametrize("invalid_alg", ["none", "RS256", "ES256", "DES", "MD5"])
def test_settings_rejects_unsupported_algorithm(invalid_alg: str):
    """Settings must reject non-HMAC or unsafe algorithms."""
    s = Settings(_env_file=None, JWT_ALGORITHM=invalid_alg)
    with pytest.raises(ValueError) as exc_info:
        s.validate_jwt_security()
    assert "Invalid JWT_ALGORITHM" in str(exc_info.value)


@pytest.mark.parametrize("invalid_min", [0, -1, -60])
def test_settings_rejects_non_positive_access_expiry(invalid_min: int):
    """ACCESS_TOKEN_EXPIRE_MINUTES must be strictly positive."""
    s = Settings(_env_file=None, ACCESS_TOKEN_EXPIRE_MINUTES=invalid_min)
    with pytest.raises(ValueError) as exc_info:
        s.validate_jwt_security()
    assert "ACCESS_TOKEN_EXPIRE_MINUTES must be a positive integer" in str(exc_info.value)


@pytest.mark.parametrize("invalid_days", [0, -1, -30])
def test_settings_rejects_non_positive_refresh_expiry(invalid_days: int):
    """REFRESH_TOKEN_EXPIRE_DAYS must be strictly positive."""
    s = Settings(_env_file=None, REFRESH_TOKEN_EXPIRE_DAYS=invalid_days)
    with pytest.raises(ValueError) as exc_info:
        s.validate_jwt_security()
    assert "REFRESH_TOKEN_EXPIRE_DAYS must be a positive integer" in str(exc_info.value)


@pytest.mark.parametrize("empty_val", ["", "   "])
def test_settings_rejects_empty_issuer_or_audience(empty_val: str):
    """JWT_ISSUER and JWT_AUDIENCE cannot be empty."""
    s1 = Settings(_env_file=None, JWT_ISSUER=empty_val)
    with pytest.raises(ValueError) as exc1:
        s1.validate_jwt_security()
    assert "JWT_ISSUER must be a non-empty string" in str(exc1.value)

    s2 = Settings(_env_file=None, JWT_AUDIENCE=empty_val)
    with pytest.raises(ValueError) as exc2:
        s2.validate_jwt_security()
    assert "JWT_AUDIENCE must be a non-empty string" in str(exc2.value)


# ==============================================================================
# JWT Access Token Generation and Verification Tests
# ==============================================================================


def test_create_and_verify_access_token_roundtrip():
    """Verify that an access token created can be decoded and verified successfully."""
    user_id = uuid.uuid4()
    token = create_access_token(user_id)

    payload = verify_access_token(token)

    assert payload["sub"] == str(user_id)
    assert payload["type"] == "access"
    assert payload["iss"] == "supportflow"
    assert payload["aud"] == "supportflow:api"
    assert "jti" in payload
    assert "iat" in payload
    assert "exp" in payload
    assert payload["exp"] > payload["iat"]


def test_create_access_token_with_string_uuid():
    """Verify create_access_token accepts valid UUID string representations."""
    raw_uuid_str = str(uuid.uuid4())
    token = create_access_token(raw_uuid_str)
    payload = verify_access_token(token)
    assert payload["sub"] == raw_uuid_str


def test_create_access_token_rejects_invalid_user_id():
    """Verify create_access_token rejects invalid user IDs."""
    with pytest.raises(TokenInvalidError) as exc_info:
        create_access_token("not-a-uuid")
    assert "Invalid user_id for token subject" in str(exc_info.value)

    with pytest.raises(TokenInvalidError):
        create_access_token(12345)  # type: ignore[arg-type]


def test_create_access_token_custom_expires_delta():
    """Verify custom expires_delta overrides default expiration duration."""
    user_id = uuid.uuid4()
    custom_delta = timedelta(hours=2)
    token = create_access_token(user_id, expires_delta=custom_delta)
    payload = verify_access_token(token)

    diff = payload["exp"] - payload["iat"]
    assert 7190 <= diff <= 7210  # ~2 hours (7200s)


def test_create_access_token_rejects_non_positive_expires_delta():
    """Verify non-positive expires_delta is rejected."""
    user_id = uuid.uuid4()
    with pytest.raises(TokenInvalidError) as exc_info:
        create_access_token(user_id, expires_delta=timedelta(seconds=0))
    assert "expires_delta must be positive" in str(exc_info.value)

    with pytest.raises(TokenInvalidError):
        create_access_token(user_id, expires_delta=timedelta(minutes=-5))


@pytest.mark.parametrize("reserved_claim", list(RESERVED_CLAIMS))
def test_create_access_token_rejects_reserved_claims_overwrite(reserved_claim: str):
    """Verify extra_claims cannot overwrite any reserved JWT claims."""
    user_id = uuid.uuid4()
    with pytest.raises(TokenInvalidError) as exc_info:
        create_access_token(user_id, extra_claims={reserved_claim: "malicious_value"})
    assert f"Cannot overwrite reserved JWT claim '{reserved_claim}'" in str(exc_info.value)


def test_create_access_token_includes_benign_extra_claims():
    """Verify custom benign extra claims are preserved in payload."""
    user_id = uuid.uuid4()
    workspace_id = str(uuid.uuid4())
    extra = {"workspace_id": workspace_id, "role": "admin"}

    token = create_access_token(user_id, extra_claims=extra)
    payload = verify_access_token(token)

    assert payload["workspace_id"] == workspace_id
    assert payload["role"] == "admin"
    assert payload["sub"] == str(user_id)


def test_verify_access_token_detects_expired_token():
    """Verify expired access token raises TokenExpiredError."""
    user_id = uuid.uuid4()
    custom_cfg = Settings(ACCESS_TOKEN_EXPIRE_MINUTES=1)

    # Issue token that expired 10 seconds ago
    past = datetime.now(UTC) - timedelta(seconds=10)
    payload = {
        "sub": str(user_id),
        "jti": str(uuid.uuid4()),
        "iat": past - timedelta(minutes=15),
        "exp": past,
        "iss": custom_cfg.JWT_ISSUER,
        "aud": custom_cfg.JWT_AUDIENCE,
        "type": "access",
    }
    expired_token = jwt.encode(payload, custom_cfg.JWT_SECRET_KEY, algorithm=custom_cfg.JWT_ALGORITHM)

    with pytest.raises(TokenExpiredError) as exc_info:
        verify_access_token(expired_token, settings_obj=custom_cfg)
    assert "Access token has expired" in str(exc_info.value)
    assert issubclass(TokenExpiredError, TokenInvalidError)


def test_verify_access_token_detects_tampered_payload():
    """Verify tampered payload causes signature mismatch and raises TokenInvalidError."""
    user_id = uuid.uuid4()
    token = create_access_token(user_id)

    # Split token and tamper with the payload part
    header_b64, _payload_b64, signature_b64 = token.split(".")
    tampered_token = f"{header_b64}.eyJzdWIiOiAibWFsY2lvdXMifQ.{signature_b64}"

    with pytest.raises(TokenInvalidError) as exc_info:
        verify_access_token(tampered_token)
    assert "Token verification failed" in str(exc_info.value)


def test_verify_access_token_rejects_wrong_secret_key():
    """Verify token signed with an alien secret key is rejected."""
    user_id = uuid.uuid4()
    alien_settings = Settings(JWT_SECRET_KEY="alien-secret-key-that-does-not-match-at-all-min32chars")
    token = create_access_token(user_id, settings_obj=alien_settings)

    with pytest.raises(TokenInvalidError) as exc_info:
        verify_access_token(token)  # default settings has different secret
    assert "Token verification failed" in str(exc_info.value)


def test_verify_access_token_rejects_wrong_audience():
    """Verify token with mismatched audience is rejected."""
    user_id = uuid.uuid4()
    alien_settings = Settings(JWT_AUDIENCE="alien:api")
    token = create_access_token(user_id, settings_obj=alien_settings)

    with pytest.raises(TokenInvalidError) as exc_info:
        verify_access_token(token)
    assert "Token verification failed" in str(exc_info.value)


def test_verify_access_token_rejects_wrong_issuer():
    """Verify token with mismatched issuer is rejected."""
    user_id = uuid.uuid4()
    alien_settings = Settings(JWT_ISSUER="alien_issuer")
    token = create_access_token(user_id, settings_obj=alien_settings)

    with pytest.raises(TokenInvalidError) as exc_info:
        verify_access_token(token)
    assert "Token verification failed" in str(exc_info.value)


def test_verify_access_token_rejects_non_access_type():
    """Verify token with type != 'access' is rejected."""
    user_id = uuid.uuid4()
    cfg = Settings()
    now = datetime.now(UTC)
    payload = {
        "sub": str(user_id),
        "jti": str(uuid.uuid4()),
        "iat": now,
        "exp": now + timedelta(minutes=15),
        "iss": cfg.JWT_ISSUER,
        "aud": cfg.JWT_AUDIENCE,
        "type": "refresh",  # invalid type for access token
    }
    refresh_jwt = jwt.encode(payload, cfg.JWT_SECRET_KEY, algorithm=cfg.JWT_ALGORITHM)

    with pytest.raises(TokenInvalidError) as exc_info:
        verify_access_token(refresh_jwt)
    assert "Invalid token type 'refresh'" in str(exc_info.value)


def test_verify_access_token_rejects_non_uuid_subject():
    """Verify token whose subject is not a valid UUID is rejected."""
    cfg = Settings()
    now = datetime.now(UTC)
    payload = {
        "sub": "not-a-valid-uuid-12345",
        "jti": str(uuid.uuid4()),
        "iat": now,
        "exp": now + timedelta(minutes=15),
        "iss": cfg.JWT_ISSUER,
        "aud": cfg.JWT_AUDIENCE,
        "type": "access",
    }
    bad_sub_jwt = jwt.encode(payload, cfg.JWT_SECRET_KEY, algorithm=cfg.JWT_ALGORITHM)

    with pytest.raises(TokenInvalidError) as exc_info:
        verify_access_token(bad_sub_jwt)
    assert "not a valid UUID" in str(exc_info.value)


@pytest.mark.parametrize("empty_token", ["", "   ", None])
def test_verify_access_token_rejects_empty_token(empty_token: str | None):
    """Verify empty or None token is rejected with TokenInvalidError."""
    with pytest.raises(TokenInvalidError) as exc_info:
        verify_access_token(empty_token)  # type: ignore[arg-type]
    assert "Token must be a non-empty string" in str(exc_info.value)


def test_verify_access_token_rejects_algorithm_none():
    """Verify token signed with 'none' algorithm is rejected."""
    user_id = uuid.uuid4()
    cfg = Settings()
    now = datetime.now(UTC)
    payload = {
        "sub": str(user_id),
        "jti": str(uuid.uuid4()),
        "iat": now,
        "exp": now + timedelta(minutes=15),
        "iss": cfg.JWT_ISSUER,
        "aud": cfg.JWT_AUDIENCE,
        "type": "access",
    }
    # Create unsigned token
    unsigned_token = jwt.encode(payload, key="", algorithm="none")

    with pytest.raises((TokenInvalidError, TokenConfigurationError)):
        verify_access_token(unsigned_token)


def test_get_jwt_signing_key_validation():
    """Verify get_jwt_signing_key validates presence of key."""
    cfg = Settings()
    assert get_jwt_signing_key(cfg) == cfg.JWT_SECRET_KEY

    # Object with empty secret key
    class FakeSettings:
        JWT_SECRET_KEY = ""

    with pytest.raises(TokenConfigurationError) as exc_info:
        get_jwt_signing_key(FakeSettings())  # type: ignore[arg-type]
    assert "JWT_SECRET_KEY is empty or unconfigured" in str(exc_info.value)


# ==============================================================================
# Refresh Token Generation and Hashing Tests
# ==============================================================================


def test_generate_refresh_token_properties():
    """Verify generated refresh token has high entropy and URL-safe format."""
    tokens = {generate_refresh_token() for _ in range(100)}
    # 100 tokens must be completely distinct
    assert len(tokens) == 100

    sample = next(iter(tokens))
    # 32 bytes base64-urlsafe is 43 characters
    assert len(sample) >= 42
    assert isinstance(sample, str)


def test_hash_refresh_token_deterministic_sha256():
    """Verify hash_refresh_token computes standard 64-character lowercase SHA-256."""
    raw = "test-raw-refresh-token-value-xyz-123"
    expected = hashlib.sha256(raw.encode("utf-8")).hexdigest()

    h = hash_refresh_token(raw)

    assert h == expected
    assert len(h) == 64
    assert h.islower()
    assert all(c in "0123456789abcdef" for c in h)


def test_hash_refresh_token_trims_whitespace():
    """Verify hash_refresh_token trims leading and trailing whitespace."""
    raw = "  token-with-whitespace-123  "
    expected = hashlib.sha256(b"token-with-whitespace-123").hexdigest()

    assert hash_refresh_token(raw) == expected


@pytest.mark.parametrize("empty_input", ["", "   "])
def test_hash_refresh_token_rejects_empty(empty_input: str):
    """Verify empty refresh token raises ValueError."""
    with pytest.raises(ValueError) as exc_info:
        hash_refresh_token(empty_input)
    assert "Refresh token cannot be empty" in str(exc_info.value)


@pytest.mark.parametrize("invalid_type", [123, None, ["token"], b"token"])
def test_hash_refresh_token_rejects_non_string(invalid_type: object):
    """Verify non-string refresh token raises TypeError."""
    with pytest.raises(TypeError) as exc_info:
        hash_refresh_token(invalid_type)  # type: ignore[arg-type]
    assert "Refresh token must be a string" in str(exc_info.value)
