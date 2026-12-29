"""Tests for platform operator OIDC configuration."""

import pytest
from pydantic import ValidationError

from app.core.config import Settings


def make_settings(**overrides: object) -> Settings:
    """Create isolated settings without reading the local .env file."""
    return Settings(_env_file=None, **overrides)


def test_platform_oidc_is_disabled_by_default() -> None:
    settings = make_settings()

    assert settings.PLATFORM_OIDC_ENABLED is False
    assert settings.PLATFORM_OIDC_ISSUER is None
    assert settings.PLATFORM_OIDC_AUDIENCE is None


def test_platform_oidc_accepts_valid_configuration() -> None:
    settings = make_settings(
        PLATFORM_OIDC_ENABLED=True,
        PLATFORM_OIDC_ISSUER="https://identity.example.com",
        PLATFORM_OIDC_AUDIENCE="supportflow:platform-api",
        PLATFORM_OIDC_CLIENT_ID="test-supportflow-client-id",
    )

    assert settings.PLATFORM_OIDC_ENABLED is True
    assert settings.PLATFORM_OIDC_ALLOWED_ALGORITHMS == ("RS256",)


def test_platform_oidc_enabled_requires_issuer() -> None:
    with pytest.raises(ValidationError, match="PLATFORM_OIDC_ISSUER"):
        make_settings(
            PLATFORM_OIDC_ENABLED=True,
            PLATFORM_OIDC_AUDIENCE="supportflow:platform-api",
        )


def test_platform_oidc_enabled_requires_audience() -> None:
    with pytest.raises(ValidationError, match="PLATFORM_OIDC_AUDIENCE"):
        make_settings(
            PLATFORM_OIDC_ENABLED=True,
            PLATFORM_OIDC_ISSUER="https://identity.example.com",
        )


@pytest.mark.parametrize(
    "issuer",
    [
        "http://identity.example.com",
        "identity.example.com",
        "https://",
        "https://user:password@identity.example.com",
        "https://identity.example.com?tenant=other",
        "https://identity.example.com#fragment",
        "https://identity.example.com:abc",
        "https://identity.example.com:65536",
        "https://identity.example.com:0",
        "https://identity .example.com",
        "https://identity.example.com/path with space",
        "https://identity.example.com?",
        "https://identity.example.com#",
        r"https://identity.example.com\tenant",
    ],
)
def test_platform_oidc_rejects_invalid_issuer(issuer: str) -> None:
    with pytest.raises(ValidationError):
        make_settings(PLATFORM_OIDC_ISSUER=issuer)


def test_platform_oidc_accepts_issuer_with_path() -> None:
    issuer = "https://identity.example.com/tenant-a"

    settings = make_settings(
        PLATFORM_OIDC_ENABLED=True,
        PLATFORM_OIDC_ISSUER=issuer,
        PLATFORM_OIDC_AUDIENCE="supportflow:platform-api",
        PLATFORM_OIDC_CLIENT_ID="test-supportflow-client-id",
    )

    assert settings.PLATFORM_OIDC_ISSUER == issuer


@pytest.mark.parametrize(
    "algorithm",
    [
        "HS256",
        "HS384",
        "none",
        "NONE",
        "INVALID",
    ],
)
def test_platform_oidc_rejects_unsafe_algorithms(algorithm: str) -> None:
    with pytest.raises(ValidationError):
        make_settings(
            PLATFORM_OIDC_ALLOWED_ALGORITHMS=(algorithm,),
        )


def test_platform_oidc_rejects_duplicate_algorithms() -> None:
    with pytest.raises(ValidationError):
        make_settings(
            PLATFORM_OIDC_ALLOWED_ALGORITHMS=("RS256", "RS256"),
        )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("PLATFORM_OIDC_DISCOVERY_TIMEOUT_SECONDS", 0),
        ("PLATFORM_OIDC_DISCOVERY_TIMEOUT_SECONDS", 31),
        ("PLATFORM_OIDC_JWKS_CACHE_TTL_SECONDS", 0),
        ("PLATFORM_OIDC_JWKS_CACHE_TTL_SECONDS", 86401),
        ("PLATFORM_OIDC_CLOCK_SKEW_SECONDS", -1),
        ("PLATFORM_OIDC_CLOCK_SKEW_SECONDS", 121),
        ("PLATFORM_OIDC_DISCOVERY_TIMEOUT_SECONDS", True),
        ("PLATFORM_OIDC_JWKS_CACHE_TTL_SECONDS", True),
        ("PLATFORM_OIDC_CLOCK_SKEW_SECONDS", True),
    ],
)
def test_platform_oidc_rejects_invalid_numeric_settings(
    field: str,
    value: float | bool,
) -> None:
    with pytest.raises(ValidationError):
        make_settings(**{field: value})


def test_platform_oidc_jwks_origins_are_empty_by_default() -> None:
    settings = make_settings()

    assert settings.PLATFORM_OIDC_ALLOWED_JWKS_ORIGINS == ()


def test_platform_oidc_accepts_and_normalizes_jwks_origins() -> None:
    settings = make_settings(
        PLATFORM_OIDC_ALLOWED_JWKS_ORIGINS=(
            "https://keys.example.net/",
            "https://keys.example.org:443",
            "https://keys.example.com:8443",
        ),
    )

    assert settings.PLATFORM_OIDC_ALLOWED_JWKS_ORIGINS == (
        "https://keys.example.net",
        "https://keys.example.org",
        "https://keys.example.com:8443",
    )


@pytest.mark.parametrize(
    "origin",
    [
        "http://keys.example.net",
        "https://",
        "https://user:password@keys.example.net",
        "https://keys.example.net/path",
        "https://keys.example.net?tenant=other",
        "https://keys.example.net#fragment",
        "https://keys.example.net:0",
        "https://keys.example.net:65536",
        "https://keys .example.net",
    ],
)
def test_platform_oidc_rejects_invalid_jwks_origins(
    origin: str,
) -> None:
    with pytest.raises(ValidationError):
        make_settings(
            PLATFORM_OIDC_ALLOWED_JWKS_ORIGINS=(origin,),
        )


def test_platform_oidc_rejects_duplicate_normalized_jwks_origins() -> None:
    with pytest.raises(ValidationError, match="duplicates"):
        make_settings(
            PLATFORM_OIDC_ALLOWED_JWKS_ORIGINS=(
                "https://keys.example.net",
                "https://keys.example.net:443",
            ),
        )


@pytest.fixture(autouse=True)
def clear_platform_oidc_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Keep OIDC configuration tests independent of host environment."""
    for name in (
        "PLATFORM_OIDC_ENABLED",
        "PLATFORM_OIDC_ISSUER",
        "PLATFORM_OIDC_AUDIENCE",
        "PLATFORM_OIDC_ALLOWED_JWKS_ORIGINS",
        "PLATFORM_OIDC_ALLOWED_ALGORITHMS",
        "PLATFORM_OIDC_DISCOVERY_TIMEOUT_SECONDS",
        "PLATFORM_OIDC_JWKS_CACHE_TTL_SECONDS",
        "PLATFORM_OIDC_CLOCK_SKEW_SECONDS",
    ):
        monkeypatch.delenv(name, raising=False)
