"""Unit tests for OIDC JWKS public-key validation."""

import asyncio
import json

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from jwt.algorithms import ECAlgorithm, RSAAlgorithm

from app.core.config import Settings
from app.security.oidc import (
    MAX_JWKS_RESPONSE_BYTES,
    OIDCConfigurationError,
    OIDCDiscoveryError,
    OIDCJWKSManager,
    OIDCProviderMetadata,
    validate_jwks_document,
)

pytestmark = pytest.mark.unit


def make_rsa_jwk(
    kid: str = "rsa-key-1",
    key_size: int = 2048,
) -> dict:
    """Generate a public RSA JWK."""

    private_key = rsa.generate_private_key(
        public_exponent=65537,
        key_size=key_size,
    )

    public_jwk = json.loads(RSAAlgorithm.to_jwk(private_key.public_key()))

    public_jwk.update(
        {
            "kid": kid,
            "use": "sig",
            "alg": "RS256",
        }
    )

    return public_jwk


def make_ec_jwk(kid: str = "ec-key-1") -> dict:
    """Generate a public EC JWK."""

    private_key = ec.generate_private_key(ec.SECP256R1())

    public_jwk = json.loads(ECAlgorithm.to_jwk(private_key.public_key()))

    public_jwk.update(
        {
            "kid": kid,
            "use": "sig",
            "alg": "ES256",
        }
    )

    return public_jwk


def test_accepts_valid_rsa_public_key() -> None:
    jwk = make_rsa_jwk()

    result = validate_jwks_document(
        {"keys": [jwk]},
        allowed_algorithms=("RS256",),
    )

    assert "rsa-key-1" in result
    assert "RS256" in result["rsa-key-1"]


def test_accepts_valid_ec_public_key() -> None:
    jwk = make_ec_jwk()

    result = validate_jwks_document(
        {"keys": [jwk]},
        allowed_algorithms=("ES256",),
    )

    assert "ec-key-1" in result
    assert "ES256" in result["ec-key-1"]


def test_accepts_key_without_advertised_algorithm() -> None:
    jwk = make_rsa_jwk()
    jwk.pop("alg")

    result = validate_jwks_document(
        {"keys": [jwk]},
        allowed_algorithms=("RS256",),
    )

    assert "RS256" in result["rsa-key-1"]


def test_rejects_non_object_jwks() -> None:
    with pytest.raises(OIDCDiscoveryError):
        validate_jwks_document(
            [],
            allowed_algorithms=("RS256",),
        )


def test_rejects_empty_keys_array() -> None:
    with pytest.raises(OIDCDiscoveryError):
        validate_jwks_document(
            {"keys": []},
            allowed_algorithms=("RS256",),
        )


def test_rejects_missing_kid() -> None:
    jwk = make_rsa_jwk()
    jwk.pop("kid")

    with pytest.raises(OIDCDiscoveryError, match="kid"):
        validate_jwks_document(
            {"keys": [jwk]},
            allowed_algorithms=("RS256",),
        )


def test_rejects_duplicate_kid() -> None:
    first = make_rsa_jwk()

    with pytest.raises(OIDCDiscoveryError, match="duplicate"):
        validate_jwks_document(
            {"keys": [first, first.copy()]},
            allowed_algorithms=("RS256",),
        )


def test_rejects_private_key_material() -> None:
    jwk = make_rsa_jwk()
    jwk["d"] = "private-material"

    with pytest.raises(OIDCDiscoveryError, match="public keys only"):
        validate_jwks_document(
            {"keys": [jwk]},
            allowed_algorithms=("RS256",),
        )


def test_rejects_symmetric_key() -> None:
    jwk = {
        "kty": "oct",
        "kid": "symmetric-key",
        "alg": "HS256",
        "use": "sig",
        "k": "c2VjcmV0",
    }

    with pytest.raises(OIDCDiscoveryError, match="unsupported key type"):
        validate_jwks_document(
            {"keys": [jwk]},
            allowed_algorithms=("RS256",),
        )


def test_rejects_unapproved_algorithm() -> None:
    jwk = make_rsa_jwk()
    jwk["alg"] = "HS256"

    with pytest.raises(OIDCDiscoveryError, match="unapproved algorithm"):
        validate_jwks_document(
            {"keys": [jwk]},
            allowed_algorithms=("RS256",),
        )


def test_rejects_key_operations_that_allow_signing() -> None:
    jwk = make_rsa_jwk()
    jwk["key_ops"] = ["verify", "sign"]

    with pytest.raises(OIDCDiscoveryError, match="verification only"):
        validate_jwks_document(
            {"keys": [jwk]},
            allowed_algorithms=("RS256",),
        )


def test_rejects_wrong_key_use() -> None:
    jwk = make_rsa_jwk()
    jwk["use"] = "enc"

    with pytest.raises(OIDCDiscoveryError, match="signatures"):
        validate_jwks_document(
            {"keys": [jwk]},
            allowed_algorithms=("RS256",),
        )


def test_rejects_ec_curve_mismatch() -> None:
    jwk = make_ec_jwk()

    # The advertised algorithm is allowed, but does not match P-256.
    jwk["alg"] = "ES384"

    with pytest.raises(OIDCDiscoveryError, match="incompatible"):
        validate_jwks_document(
            {"keys": [jwk]},
            allowed_algorithms=("ES384",),
        )


def test_rejects_weak_rsa_public_key() -> None:
    jwk = make_rsa_jwk(key_size=1024)

    with pytest.raises(OIDCDiscoveryError, match="2048 bits"):
        validate_jwks_document(
            {"keys": [jwk]},
            allowed_algorithms=("RS256",),
        )


def test_rejects_non_string_key_type() -> None:
    jwk = {
        "kid": "invalid-key",
        "kty": [],
    }

    with pytest.raises(OIDCDiscoveryError, match="unsupported key type"):
        validate_jwks_document(
            {"keys": [jwk]},
            allowed_algorithms=("RS256",),
        )


def make_jwks_settings(**overrides: object) -> Settings:
    """Create isolated settings for JWKS retrieval tests."""

    defaults: dict[str, object] = {
        "PLATFORM_OIDC_ENABLED": True,
        "PLATFORM_OIDC_ISSUER": "https://identity.example.com",
        "PLATFORM_OIDC_AUDIENCE": "supportflow:platform-api",
        "PLATFORM_OIDC_CLIENT_ID": "test-supportflow-client-id",
        "PLATFORM_OIDC_ALLOWED_ALGORITHMS": ("RS256",),
    }

    defaults.update(overrides)

    return Settings(_env_file=None, **defaults)


def make_provider_metadata(
    jwks_uri: str = "https://identity.example.com/jwks",
) -> OIDCProviderMetadata:
    """Create validated-provider metadata for manager tests."""

    return OIDCProviderMetadata(
        issuer="https://identity.example.com",
        jwks_uri=jwks_uri,
    )


async def test_jwks_manager_fetches_and_validates_public_keys() -> None:
    settings = make_jwks_settings()
    jwk = make_rsa_jwk()

    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == ("https://identity.example.com/jwks")
        assert "application/jwk-set+json" in request.headers["accept"]

        return httpx.Response(
            200,
            json={"keys": [jwk]},
            headers={"Content-Type": "application/jwk-set+json"},
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        trust_env=False,
    ) as http_client:
        manager = OIDCJWKSManager(settings, http_client)

        keys = await manager.fetch_keys(make_provider_metadata())

    assert "rsa-key-1" in keys
    assert "RS256" in keys["rsa-key-1"]


async def test_jwks_manager_rejects_untrusted_url() -> None:
    settings = make_jwks_settings()

    def handler(request: httpx.Request) -> httpx.Response:
        pytest.fail("Untrusted JWKS URL must not be requested.")

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        trust_env=False,
    ) as http_client:
        manager = OIDCJWKSManager(settings, http_client)

        with pytest.raises(OIDCDiscoveryError, match="allow-list"):
            await manager.fetch_keys(
                make_provider_metadata("https://attacker.example.net/jwks")
            )


async def test_jwks_manager_rejects_issuer_mismatch() -> None:
    settings = make_jwks_settings()

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: httpx.Response(200)),
        trust_env=False,
    ) as http_client:
        manager = OIDCJWKSManager(settings, http_client)

        metadata = OIDCProviderMetadata(
            issuer="https://attacker.example.net",
            jwks_uri="https://identity.example.com/jwks",
        )

        with pytest.raises(OIDCConfigurationError, match="issuer"):
            await manager.fetch_keys(metadata)


async def test_jwks_manager_rejects_when_oidc_is_disabled() -> None:
    settings = make_jwks_settings(PLATFORM_OIDC_ENABLED=False)

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: httpx.Response(200)),
        trust_env=False,
    ) as http_client:
        manager = OIDCJWKSManager(settings, http_client)

        with pytest.raises(OIDCConfigurationError, match="disabled"):
            await manager.fetch_keys(make_provider_metadata())


async def test_jwks_manager_rejects_http_error() -> None:
    settings = make_jwks_settings()

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: httpx.Response(503)),
        trust_env=False,
    ) as http_client:
        manager = OIDCJWKSManager(settings, http_client)

        with pytest.raises(OIDCDiscoveryError):
            await manager.fetch_keys(make_provider_metadata())


async def test_jwks_manager_rejects_redirect() -> None:
    settings = make_jwks_settings()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            302,
            headers={"Location": "https://attacker.example.net/jwks"},
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        trust_env=False,
    ) as http_client:
        manager = OIDCJWKSManager(settings, http_client)

        with pytest.raises(OIDCDiscoveryError):
            await manager.fetch_keys(make_provider_metadata())


async def test_jwks_manager_rejects_non_json_response() -> None:
    settings = make_jwks_settings()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            content=b"not json",
            headers={"Content-Type": "text/plain"},
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        trust_env=False,
    ) as http_client:
        manager = OIDCJWKSManager(settings, http_client)

        with pytest.raises(OIDCDiscoveryError, match="content type"):
            await manager.fetch_keys(make_provider_metadata())


async def test_jwks_manager_rejects_malformed_json() -> None:
    settings = make_jwks_settings()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            content=b"{invalid-json",
            headers={"Content-Type": "application/json"},
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        trust_env=False,
    ) as http_client:
        manager = OIDCJWKSManager(settings, http_client)

        with pytest.raises(OIDCDiscoveryError):
            await manager.fetch_keys(make_provider_metadata())


async def test_jwks_manager_rejects_oversized_response() -> None:
    settings = make_jwks_settings()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            content=b"x" * (MAX_JWKS_RESPONSE_BYTES + 1),
            headers={"Content-Type": "application/json"},
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        trust_env=False,
    ) as http_client:
        manager = OIDCJWKSManager(settings, http_client)

        with pytest.raises(OIDCDiscoveryError, match="size limit"):
            await manager.fetch_keys(make_provider_metadata())


async def test_jwks_manager_rejects_invalid_key_document() -> None:
    settings = make_jwks_settings()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"keys": []},
            headers={"Content-Type": "application/json"},
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        trust_env=False,
    ) as http_client:
        manager = OIDCJWKSManager(settings, http_client)

        with pytest.raises(OIDCDiscoveryError, match="keys array"):
            await manager.fetch_keys(make_provider_metadata())


async def test_jwks_manager_reuses_cached_keys() -> None:
    settings = make_jwks_settings()
    jwk = make_rsa_jwk()

    request_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal request_count
        request_count += 1

        return httpx.Response(
            200,
            json={"keys": [jwk]},
            headers={"Content-Type": "application/json"},
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        trust_env=False,
    ) as http_client:
        manager = OIDCJWKSManager(settings, http_client)
        metadata = make_provider_metadata()

        first_key = await manager.get_key(
            metadata,
            kid="rsa-key-1",
            algorithm="RS256",
        )

        second_key = await manager.get_key(
            metadata,
            kid="rsa-key-1",
            algorithm="RS256",
        )

    assert first_key is second_key
    assert request_count == 1


async def test_jwks_manager_refreshes_after_cache_expiry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = make_jwks_settings(
        PLATFORM_OIDC_JWKS_CACHE_TTL_SECONDS=30,
    )

    clock = [100.0]
    monkeypatch.setattr(
        "app.security.oidc._monotonic",
        lambda: clock[0],
    )

    jwk = make_rsa_jwk()
    request_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal request_count
        request_count += 1

        return httpx.Response(
            200,
            json={"keys": [jwk]},
            headers={"Content-Type": "application/json"},
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        trust_env=False,
    ) as http_client:
        manager = OIDCJWKSManager(settings, http_client)
        metadata = make_provider_metadata()

        await manager.get_key(
            metadata,
            kid="rsa-key-1",
            algorithm="RS256",
        )

        assert request_count == 1

        clock[0] += 31

        await manager.get_key(
            metadata,
            kid="rsa-key-1",
            algorithm="RS256",
        )

    assert request_count == 2


async def test_jwks_manager_does_not_use_expired_cache_on_refresh_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = make_jwks_settings(
        PLATFORM_OIDC_JWKS_CACHE_TTL_SECONDS=30,
    )

    clock = [100.0]
    monkeypatch.setattr(
        "app.security.oidc._monotonic",
        lambda: clock[0],
    )

    jwk = make_rsa_jwk()
    request_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal request_count
        request_count += 1

        if request_count == 1:
            return httpx.Response(
                200,
                json={"keys": [jwk]},
                headers={"Content-Type": "application/json"},
            )

        return httpx.Response(503)

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        trust_env=False,
    ) as http_client:
        manager = OIDCJWKSManager(settings, http_client)
        metadata = make_provider_metadata()

        await manager.get_key(
            metadata,
            kid="rsa-key-1",
            algorithm="RS256",
        )

        clock[0] += 31

        with pytest.raises(OIDCDiscoveryError):
            await manager.get_key(
                metadata,
                kid="rsa-key-1",
                algorithm="RS256",
            )

    assert request_count == 2


async def test_jwks_manager_refreshes_once_for_concurrent_requests() -> None:
    settings = make_jwks_settings()
    jwk = make_rsa_jwk()
    request_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal request_count
        request_count += 1

        return httpx.Response(
            200,
            json={"keys": [jwk]},
            headers={"Content-Type": "application/json"},
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        trust_env=False,
    ) as http_client:
        manager = OIDCJWKSManager(settings, http_client)
        metadata = make_provider_metadata()

        results = await asyncio.gather(
            *(
                manager.get_key(
                    metadata,
                    kid="rsa-key-1",
                    algorithm="RS256",
                )
                for _ in range(10)
            )
        )

    assert request_count == 1
    assert all(key is results[0] for key in results)


async def test_jwks_manager_refreshes_for_unknown_kid() -> None:
    settings = make_jwks_settings()

    first_jwk = make_rsa_jwk(kid="rsa-key-1")
    second_jwk = make_rsa_jwk(kid="rsa-key-2")

    request_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal request_count
        request_count += 1

        keys = [first_jwk] if request_count == 1 else [first_jwk, second_jwk]

        return httpx.Response(
            200,
            json={"keys": keys},
            headers={"Content-Type": "application/json"},
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        trust_env=False,
    ) as http_client:
        manager = OIDCJWKSManager(settings, http_client)
        metadata = make_provider_metadata()

        first_key = await manager.get_key(
            metadata,
            kid="rsa-key-1",
            algorithm="RS256",
        )

        new_key = await manager.get_key(
            metadata,
            kid="rsa-key-2",
            algorithm="RS256",
        )

    assert new_key.algorithm_name == "RS256"
    assert new_key.key is not first_key.key
    assert request_count == 2


async def test_jwks_manager_limits_unknown_kid_refreshes() -> None:
    settings = make_jwks_settings()
    jwk = make_rsa_jwk()
    request_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal request_count
        request_count += 1

        return httpx.Response(
            200,
            json={"keys": [jwk]},
            headers={"Content-Type": "application/json"},
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        trust_env=False,
    ) as http_client:
        manager = OIDCJWKSManager(settings, http_client)
        metadata = make_provider_metadata()

        await manager.get_key(
            metadata,
            kid="rsa-key-1",
            algorithm="RS256",
        )

        for unknown_kid in ("unknown-1", "unknown-2"):
            with pytest.raises(OIDCDiscoveryError, match="not found"):
                await manager.get_key(
                    metadata,
                    kid=unknown_kid,
                    algorithm="RS256",
                )

    # Initial fetch + one controlled unknown-kid refresh.
    assert request_count == 2
