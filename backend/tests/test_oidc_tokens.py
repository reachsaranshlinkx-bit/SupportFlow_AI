"""Tests for platform operator JWT header parsing."""

import base64
import json
import time
from unittest.mock import AsyncMock

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

from app.core.config import Settings
from app.security.oidc import (
    OIDCConfigurationError,
    OIDCJWKSManager,
    OIDCProviderMetadata,
)
from app.security.oidc_tokens import (
    MAX_PLATFORM_JWT_SIZE_BYTES,
    OIDCTokenError,
    PlatformAccessTokenVerifier,
    parse_unverified_jwt_header,
)

pytestmark = pytest.mark.unit


def encode_segment(value: bytes) -> str:
    """Encode one JWT segment using Base64 URL encoding."""

    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def make_unverified_token(header: dict[str, object]) -> str:
    """Build a structurally valid JWT with an intentionally unverified signature."""

    header_segment = encode_segment(json.dumps(header).encode("utf-8"))
    payload_segment = encode_segment(b"{}")

    return f"{header_segment}.{payload_segment}.AA"


def test_accepts_header_with_approved_algorithm() -> None:
    token = make_unverified_token(
        {
            "alg": "RS256",
            "kid": "operator-key-1",
            "typ": "JWT",
        }
    )

    result = parse_unverified_jwt_header(
        token,
        allowed_algorithms=("RS256",),
    )

    assert result.kid == "operator-key-1"
    assert result.algorithm == "RS256"


def test_rejects_malformed_token() -> None:
    with pytest.raises(OIDCTokenError, match="malformed"):
        parse_unverified_jwt_header(
            "not-a-jwt",
            allowed_algorithms=("RS256",),
        )


def test_rejects_non_string_token() -> None:
    with pytest.raises(OIDCTokenError, match="non-empty string"):
        parse_unverified_jwt_header(
            None,  # type: ignore[arg-type]
            allowed_algorithms=("RS256",),
        )


def test_rejects_missing_kid() -> None:
    token = make_unverified_token({"alg": "RS256"})

    with pytest.raises(OIDCTokenError, match="key identifier"):
        parse_unverified_jwt_header(
            token,
            allowed_algorithms=("RS256",),
        )


@pytest.mark.parametrize(
    "kid",
    [
        "",
        " operator-key",
        "operator-key ",
        "x" * 257,
    ],
)
def test_rejects_invalid_kid(kid: str) -> None:
    token = make_unverified_token(
        {
            "alg": "RS256",
            "kid": kid,
        }
    )

    with pytest.raises(OIDCTokenError, match="key identifier"):
        parse_unverified_jwt_header(
            token,
            allowed_algorithms=("RS256",),
        )


@pytest.mark.parametrize(
    "algorithm",
    [
        "none",
        "HS256",
        "HS384",
        "UNKNOWN",
    ],
)
def test_rejects_unapproved_algorithm(algorithm: str) -> None:
    token = make_unverified_token(
        {
            "alg": algorithm,
            "kid": "operator-key-1",
        }
    )

    with pytest.raises(OIDCTokenError, match="unapproved"):
        parse_unverified_jwt_header(
            token,
            allowed_algorithms=("RS256",),
        )


@pytest.mark.parametrize(
    "key_header",
    [
        {"jku": "https://attacker.example/jwks"},
        {"jwk": {"kty": "RSA"}},
        {"x5u": "https://attacker.example/certificate"},
        {"x5c": ["untrusted-certificate"]},
    ],
)
def test_rejects_token_supplied_key_sources(
    key_header: dict[str, object],
) -> None:
    token = make_unverified_token(
        {
            "alg": "RS256",
            "kid": "operator-key-1",
            **key_header,
        }
    )

    with pytest.raises(OIDCTokenError, match="key source"):
        parse_unverified_jwt_header(
            token,
            allowed_algorithms=("RS256",),
        )


@pytest.mark.parametrize(
    "critical_header",
    [
        {"crit": ["example-extension"]},
        {"b64": False},
    ],
)
def test_rejects_unsupported_critical_headers(
    critical_header: dict[str, object],
) -> None:
    token = make_unverified_token(
        {
            "alg": "RS256",
            "kid": "operator-key-1",
            **critical_header,
        }
    )

    with pytest.raises(OIDCTokenError):
        parse_unverified_jwt_header(
            token,
            allowed_algorithms=("RS256",),
        )


def test_rejects_oversized_token() -> None:
    token = "x" * (MAX_PLATFORM_JWT_SIZE_BYTES + 1)

    with pytest.raises(OIDCTokenError, match="exceeds"):
        parse_unverified_jwt_header(
            token,
            allowed_algorithms=("RS256",),
        )


def test_rejects_missing_algorithm() -> None:
    token = make_unverified_token({"kid": "operator-key-1"})

    with pytest.raises(OIDCTokenError, match="unapproved"):
        parse_unverified_jwt_header(
            token,
            allowed_algorithms=("RS256",),
        )


def make_rsa_signing_material():
    """Generate an RSA signing key and its public PyJWK."""

    private_key = rsa.generate_private_key(
        public_exponent=65537,
        key_size=2048,
    )

    public_jwk_data = json.loads(RSAAlgorithm.to_jwk(private_key.public_key()))

    public_jwk_data.update(
        {
            "kid": "operator-key-1",
            "use": "sig",
            "alg": "RS256",
        }
    )

    public_jwk = jwt.PyJWK.from_dict(
        public_jwk_data,
        algorithm="RS256",
    )

    return private_key, public_jwk


def make_verifier_settings(
    **overrides: object,
) -> Settings:
    """Create settings for platform JWT verification tests."""

    defaults: dict[str, object] = {
        "PLATFORM_OIDC_ENABLED": True,
        "PLATFORM_OIDC_ISSUER": "https://identity.example.com",
        "PLATFORM_OIDC_AUDIENCE": "supportflow:platform-api",
        "PLATFORM_OIDC_ALLOWED_ALGORITHMS": ("RS256",),
    }

    defaults.update(overrides)

    return Settings(_env_file=None, **defaults)


def make_claims_verifier():
    settings = make_verifier_settings()
    private_key, public_jwk = make_rsa_signing_material()

    manager = AsyncMock(spec=OIDCJWKSManager)
    manager.get_key.return_value = public_jwk

    metadata = OIDCProviderMetadata(
        issuer=settings.PLATFORM_OIDC_ISSUER,
        jwks_uri="https://identity.example.com/jwks",
    )

    verifier = PlatformAccessTokenVerifier(
        settings,
        manager,
        metadata,
    )

    return verifier, manager, private_key


def make_standard_claims(
    **overrides: object,
) -> dict[str, object]:
    """Create standard JWT claims around a deterministic test timestamp."""

    now = 1_800_000_000

    claims: dict[str, object] = {
        "iss": "https://identity.example.com",
        "sub": "operator-123",
        "aud": "supportflow:platform-api",
        "iat": now,
        "exp": now + 300,
    }

    claims.update(overrides)
    return claims


def make_claims_token(
    private_key: rsa.RSAPrivateKey,
    claims: dict[str, object] | None = None,
) -> str:
    """Create a signed test token with standard claims."""

    now = int(time.time())

    default_claims: dict[str, object] = {
        "iss": "https://identity.example.com",
        "sub": "operator-123",
        "aud": "supportflow:platform-api",
        "iat": now,
        "exp": now + 300,
    }

    payload = default_claims if claims is None else claims

    return jwt.encode(
        payload,
        private_key,
        algorithm="RS256",
        headers={
            "kid": "operator-key-1",
            "typ": "JWT",
        },
    )


def make_signed_token(
    private_key: rsa.RSAPrivateKey,
) -> str:
    """Create a test JWT signed with RS256."""

    return jwt.encode(
        {
            "sub": "operator-123",
            "test_claim": "signature-verified",
        },
        private_key,
        algorithm="RS256",
        headers={
            "kid": "operator-key-1",
            "typ": "JWT",
        },
    )


async def test_verifier_accepts_valid_signature() -> None:
    settings = make_verifier_settings()
    private_key, public_jwk = make_rsa_signing_material()

    manager = AsyncMock(spec=OIDCJWKSManager)
    manager.get_key.return_value = public_jwk

    metadata = OIDCProviderMetadata(
        issuer=settings.PLATFORM_OIDC_ISSUER,
        jwks_uri="https://identity.example.com/jwks",
    )

    verifier = PlatformAccessTokenVerifier(
        settings,
        manager,
        metadata,
    )

    token = make_signed_token(private_key)

    payload = await verifier.verify_signature(token)

    assert payload["sub"] == "operator-123"
    assert payload["test_claim"] == "signature-verified"

    manager.get_key.assert_awaited_once_with(
        metadata,
        kid="operator-key-1",
        algorithm="RS256",
    )


async def test_verifier_rejects_invalid_signature() -> None:
    settings = make_verifier_settings()

    _trusted_private_key, trusted_public_jwk = make_rsa_signing_material()

    untrusted_private_key, _ = make_rsa_signing_material()

    manager = AsyncMock(spec=OIDCJWKSManager)
    manager.get_key.return_value = trusted_public_jwk

    metadata = OIDCProviderMetadata(
        issuer=settings.PLATFORM_OIDC_ISSUER,
        jwks_uri="https://identity.example.com/jwks",
    )

    verifier = PlatformAccessTokenVerifier(
        settings,
        manager,
        metadata,
    )

    token = make_signed_token(untrusted_private_key)

    with pytest.raises(
        OIDCTokenError,
        match="signature verification failed",
    ):
        await verifier.verify_signature(token)

    manager.get_key.assert_awaited_once()


async def test_verifier_rejects_hmac_algorithm() -> None:
    settings = make_verifier_settings()

    manager = AsyncMock(spec=OIDCJWKSManager)

    metadata = OIDCProviderMetadata(
        issuer=settings.PLATFORM_OIDC_ISSUER,
        jwks_uri="https://identity.example.com/jwks",
    )

    verifier = PlatformAccessTokenVerifier(
        settings,
        manager,
        metadata,
    )

    token = jwt.encode(
        {"sub": "operator-123"},
        "test-secret-value-that-is-at-least-32-bytes-long",
        algorithm="HS256",
        headers={"kid": "operator-key-1"},
    )

    with pytest.raises(OIDCTokenError, match="unapproved"):
        await verifier.verify_signature(token)

    manager.get_key.assert_not_awaited()


async def test_verifier_rejects_when_oidc_is_disabled() -> None:
    settings = make_verifier_settings(
        PLATFORM_OIDC_ENABLED=False,
    )

    manager = AsyncMock(spec=OIDCJWKSManager)

    metadata = OIDCProviderMetadata(
        issuer=settings.PLATFORM_OIDC_ISSUER,
        jwks_uri="https://identity.example.com/jwks",
    )

    verifier = PlatformAccessTokenVerifier(
        settings,
        manager,
        metadata,
    )

    with pytest.raises(
        OIDCConfigurationError,
        match="disabled",
    ):
        await verifier.verify_signature("any-token")

    manager.get_key.assert_not_awaited()


async def test_verifier_accepts_valid_standard_claims() -> None:
    verifier, manager, private_key = make_claims_verifier()

    token = make_claims_token(private_key)

    payload = await verifier.verify_standard_claims(token)

    assert payload["sub"] == "operator-123"
    assert payload["iss"] == "https://identity.example.com"
    assert payload["aud"] == "supportflow:platform-api"

    manager.get_key.assert_awaited_once()


async def test_verifier_rejects_wrong_issuer() -> None:
    verifier, _, private_key = make_claims_verifier()

    claims = make_claims_token(private_key)
    payload = jwt.decode(
        claims,
        options={"verify_signature": False},
        algorithms=["RS256"],
    )
    payload["iss"] = "https://attacker.example.com"

    token = jwt.encode(
        payload,
        private_key,
        algorithm="RS256",
        headers={"kid": "operator-key-1"},
    )

    with pytest.raises(OIDCTokenError, match="issuer"):
        await verifier.verify_standard_claims(token)


async def test_verifier_rejects_wrong_audience() -> None:
    verifier, _, private_key = make_claims_verifier()

    claims = {
        "iss": "https://identity.example.com",
        "sub": "operator-123",
        "aud": "another-api",
        "iat": int(time.time()),
        "exp": int(time.time()) + 300,
    }

    token = make_claims_token(private_key, claims)

    with pytest.raises(OIDCTokenError, match="audience"):
        await verifier.verify_standard_claims(token)


async def test_verifier_rejects_missing_expiration() -> None:
    verifier, _, private_key = make_claims_verifier()

    claims = {
        "iss": "https://identity.example.com",
        "sub": "operator-123",
        "aud": "supportflow:platform-api",
        "iat": int(time.time()),
    }

    token = make_claims_token(private_key, claims)

    with pytest.raises(OIDCTokenError, match="exp"):
        await verifier.verify_standard_claims(token)


async def test_verifier_rejects_missing_iat(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = 1_800_000_000
    monkeypatch.setattr(
        "app.security.oidc_tokens._unix_time",
        lambda: now,
    )

    verifier, _, private_key = make_claims_verifier()

    claims = make_standard_claims()
    claims.pop("iat")

    token = make_claims_token(private_key, claims)

    with pytest.raises(OIDCTokenError, match="iat"):
        await verifier.verify_standard_claims(token)


async def test_verifier_rejects_expired_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = 1_800_000_000
    monkeypatch.setattr(
        "app.security.oidc_tokens._unix_time",
        lambda: now,
    )

    verifier, _, private_key = make_claims_verifier()

    token = make_claims_token(
        private_key,
        make_standard_claims(exp=now - 31),
    )

    with pytest.raises(OIDCTokenError, match="expired"):
        await verifier.verify_standard_claims(token)


async def test_verifier_rejects_future_iat(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = 1_800_000_000
    monkeypatch.setattr(
        "app.security.oidc_tokens._unix_time",
        lambda: now,
    )

    verifier, _, private_key = make_claims_verifier()

    token = make_claims_token(
        private_key,
        make_standard_claims(iat=now + 31),
    )

    with pytest.raises(OIDCTokenError, match="issued-at"):
        await verifier.verify_standard_claims(token)


async def test_verifier_rejects_future_nbf(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = 1_800_000_000
    monkeypatch.setattr(
        "app.security.oidc_tokens._unix_time",
        lambda: now,
    )

    verifier, _, private_key = make_claims_verifier()

    token = make_claims_token(
        private_key,
        make_standard_claims(nbf=now + 31),
    )

    with pytest.raises(OIDCTokenError, match="not yet valid"):
        await verifier.verify_standard_claims(token)


@pytest.mark.parametrize("subject", [None, ""])
async def test_verifier_rejects_invalid_subject(
    subject: object,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = 1_800_000_000
    monkeypatch.setattr(
        "app.security.oidc_tokens._unix_time",
        lambda: now,
    )

    verifier, _, private_key = make_claims_verifier()

    token = make_claims_token(
        private_key,
        make_standard_claims(sub=subject),
    )

    with pytest.raises(OIDCTokenError, match="subject"):
        await verifier.verify_standard_claims(token)


async def test_verifier_accepts_audience_array(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = 1_800_000_000
    monkeypatch.setattr(
        "app.security.oidc_tokens._unix_time",
        lambda: now,
    )

    verifier, _, private_key = make_claims_verifier()

    token = make_claims_token(
        private_key,
        make_standard_claims(
            aud=[
                "another-api",
                "supportflow:platform-api",
            ]
        ),
    )

    payload = await verifier.verify_standard_claims(token)

    assert "supportflow:platform-api" in payload["aud"]


@pytest.mark.parametrize(
    ("claim_name", "invalid_value"),
    [
        ("exp", "1800000300"),
        ("exp", True),
        ("exp", float("nan")),
        ("iat", "1800000000"),
        ("iat", False),
        ("nbf", "1800000000"),
        ("nbf", True),
    ],
)
async def test_verifier_rejects_invalid_numeric_dates(
    claim_name: str,
    invalid_value: object,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = 1_800_000_000
    monkeypatch.setattr(
        "app.security.oidc_tokens._unix_time",
        lambda: now,
    )

    verifier, _, private_key = make_claims_verifier()

    token = make_claims_token(
        private_key,
        make_standard_claims(**{claim_name: invalid_value}),
    )

    with pytest.raises(OIDCTokenError, match=claim_name):
        await verifier.verify_standard_claims(token)


async def test_verifier_accepts_expiration_within_clock_skew(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = 1_800_000_000
    monkeypatch.setattr(
        "app.security.oidc_tokens._unix_time",
        lambda: now,
    )

    verifier, _, private_key = make_claims_verifier()

    token = make_claims_token(
        private_key,
        make_standard_claims(exp=now - 29),
    )

    payload = await verifier.verify_standard_claims(token)

    assert payload["sub"] == "operator-123"


async def test_verifier_rejects_expiration_at_clock_skew_boundary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = 1_800_000_000
    monkeypatch.setattr(
        "app.security.oidc_tokens._unix_time",
        lambda: now,
    )

    verifier, _, private_key = make_claims_verifier()

    token = make_claims_token(
        private_key,
        make_standard_claims(exp=now - 30),
    )

    with pytest.raises(OIDCTokenError, match="expired"):
        await verifier.verify_standard_claims(token)
