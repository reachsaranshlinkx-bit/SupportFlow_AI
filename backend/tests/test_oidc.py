"""Unit tests for platform OIDC discovery."""

import httpx
import pytest

from app.core.config import Settings
from app.security.oidc import (
    MAX_DISCOVERY_RESPONSE_BYTES,
    OIDCConfigurationError,
    OIDCDiscoveryClient,
    OIDCDiscoveryError,
    build_discovery_url,
)

pytestmark = pytest.mark.unit


def make_settings(**overrides: object) -> Settings:
    """Create isolated OIDC settings without reading .env."""
    defaults: dict[str, object] = {
        "PLATFORM_OIDC_ENABLED": True,
        "PLATFORM_OIDC_ISSUER": "https://identity.example.com",
        "PLATFORM_OIDC_AUDIENCE": "supportflow:platform-api",
        "PLATFORM_OIDC_CLIENT_ID": "test-supportflow-client-id",
    }
    defaults.update(overrides)

    return Settings(_env_file=None, **defaults)


@pytest.mark.parametrize(
    ("issuer", "expected"),
    [
        (
            "https://identity.example.com",
            "https://identity.example.com/.well-known/openid-configuration",
        ),
        (
            "https://identity.example.com/",
            "https://identity.example.com/.well-known/openid-configuration",
        ),
        (
            "https://identity.example.com/tenant-a",
            "https://identity.example.com/tenant-a/.well-known/openid-configuration",
        ),
        (
            "https://identity.example.com/tenant-a/",
            "https://identity.example.com/tenant-a/.well-known/openid-configuration",
        ),
    ],
)
def test_build_discovery_url(issuer: str, expected: str) -> None:
    assert build_discovery_url(issuer) == expected


@pytest.mark.parametrize(
    "issuer",
    [
        "http://identity.example.com",
        "identity.example.com",
        "https://",
        "https://user:password@identity.example.com",
        "https://identity.example.com?",
        "https://identity.example.com#",
        "https://identity.example.com:0",
        "https://identity.example.com:65536",
    ],
)
def test_build_discovery_url_rejects_invalid_issuer(issuer: str) -> None:
    with pytest.raises(OIDCConfigurationError):
        build_discovery_url(issuer)


async def test_discover_returns_validated_provider_metadata() -> None:
    settings = make_settings()
    expected_url = "https://identity.example.com/.well-known/openid-configuration"

    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == expected_url
        assert request.headers["accept"] == "application/json"

        return httpx.Response(
            200,
            json={
                "issuer": settings.PLATFORM_OIDC_ISSUER,
                "jwks_uri": "https://identity.example.com/.well-known/jwks.json",
            },
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
    ) as http_client:
        discovery = OIDCDiscoveryClient(settings, http_client)
        metadata = await discovery.discover()

    assert metadata.issuer == settings.PLATFORM_OIDC_ISSUER
    assert metadata.jwks_uri == ("https://identity.example.com/.well-known/jwks.json")


async def test_discover_preserves_issuer_path() -> None:
    settings = make_settings(
        PLATFORM_OIDC_ISSUER="https://identity.example.com/tenant-a",
    )

    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == (
            "https://identity.example.com/tenant-a/.well-known/openid-configuration"
        )

        return httpx.Response(
            200,
            json={
                "issuer": settings.PLATFORM_OIDC_ISSUER,
                "jwks_uri": "https://identity.example.com/tenant-a/jwks",
            },
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
    ) as http_client:
        metadata = await OIDCDiscoveryClient(settings, http_client).discover()

    assert metadata.issuer == settings.PLATFORM_OIDC_ISSUER


async def test_discover_rejects_issuer_mismatch() -> None:
    settings = make_settings()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "issuer": "https://attacker.example.com",
                "jwks_uri": "https://identity.example.com/jwks",
            },
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
    ) as http_client:
        discovery = OIDCDiscoveryClient(settings, http_client)

        with pytest.raises(OIDCDiscoveryError, match="issuer"):
            await discovery.discover()


@pytest.mark.parametrize(
    "jwks_uri",
    [
        "http://identity.example.com/jwks",
        "https://user:password@identity.example.com/jwks",
        "https://identity.example.com:0/jwks",
        "https://identity.example.com:65536/jwks",
        "https://identity.example.com/jwks#fragment",
    ],
)
async def test_discover_rejects_invalid_jwks_uri(jwks_uri: str) -> None:
    settings = make_settings()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "issuer": settings.PLATFORM_OIDC_ISSUER,
                "jwks_uri": jwks_uri,
            },
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
    ) as http_client:
        discovery = OIDCDiscoveryClient(settings, http_client)

        with pytest.raises(OIDCDiscoveryError):
            await discovery.discover()


async def test_discover_rejects_redirect() -> None:
    settings = make_settings()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            302,
            headers={
                "Location": "https://attacker.example.com/metadata",
            },
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
    ) as http_client:
        discovery = OIDCDiscoveryClient(settings, http_client)

        with pytest.raises(OIDCDiscoveryError):
            await discovery.discover()


async def test_discover_rejects_non_json_response() -> None:
    settings = make_settings()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            content=b"not json",
            headers={"Content-Type": "text/plain"},
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
    ) as http_client:
        discovery = OIDCDiscoveryClient(settings, http_client)

        with pytest.raises(OIDCDiscoveryError, match="application/json"):
            await discovery.discover()


async def test_discover_rejects_when_oidc_is_disabled() -> None:
    settings = make_settings(PLATFORM_OIDC_ENABLED=False)

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: httpx.Response(500)),
    ) as http_client:
        discovery = OIDCDiscoveryClient(settings, http_client)

        with pytest.raises(OIDCConfigurationError, match="disabled"):
            await discovery.discover()


async def test_discover_rejects_http_error() -> None:
    settings = make_settings()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503)

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
    ) as http_client:
        discovery = OIDCDiscoveryClient(settings, http_client)

        with pytest.raises(OIDCDiscoveryError):
            await discovery.discover()


async def test_discover_rejects_malformed_json() -> None:
    settings = make_settings()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            content=b"{invalid-json",
            headers={"Content-Type": "application/json"},
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
    ) as http_client:
        discovery = OIDCDiscoveryClient(settings, http_client)

        with pytest.raises(OIDCDiscoveryError):
            await discovery.discover()


async def test_discover_rejects_oversized_response() -> None:
    settings = make_settings()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            content=b"x" * (MAX_DISCOVERY_RESPONSE_BYTES + 1),
            headers={"Content-Type": "application/json"},
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
    ) as http_client:
        discovery = OIDCDiscoveryClient(settings, http_client)

        with pytest.raises(OIDCDiscoveryError, match="size limit"):
            await discovery.discover()


async def test_discover_rejects_untrusted_jwks_origin() -> None:
    settings = make_settings()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "issuer": settings.PLATFORM_OIDC_ISSUER,
                "jwks_uri": "https://untrusted.example.net/jwks",
            },
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
    ) as http_client:
        discovery = OIDCDiscoveryClient(settings, http_client)

        with pytest.raises(OIDCDiscoveryError, match="allow-list"):
            await discovery.discover()


async def test_discover_accepts_explicitly_trusted_jwks_origin() -> None:
    settings = make_settings(
        PLATFORM_OIDC_ALLOWED_JWKS_ORIGINS=("https://keys.example.net",),
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "issuer": settings.PLATFORM_OIDC_ISSUER,
                "jwks_uri": "https://keys.example.net/jwks",
            },
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
    ) as http_client:
        metadata = await OIDCDiscoveryClient(settings, http_client).discover()

    assert metadata.jwks_uri == "https://keys.example.net/jwks"


async def test_discover_rejects_untrusted_jwks_port() -> None:
    settings = make_settings()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "issuer": settings.PLATFORM_OIDC_ISSUER,
                "jwks_uri": "https://identity.example.com:8443/jwks",
            },
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
    ) as http_client:
        discovery = OIDCDiscoveryClient(settings, http_client)

        with pytest.raises(OIDCDiscoveryError, match="allow-list"):
            await discovery.discover()
