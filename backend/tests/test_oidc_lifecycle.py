"""Tests for platform OIDC application lifecycle initialization and cleanup."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

import app.main as main_module
from app.security.oidc import OIDCDiscoveryError, OIDCProviderMetadata

pytestmark = pytest.mark.unit


@pytest.fixture
def lifecycle_runtime(monkeypatch):
    """Provide isolated application resources with no real network or DB access."""
    runtime_app = main_module.create_application()

    storage = MagicMock(name="storage")
    redis_client = MagicMock(name="redis_client")

    mock_engine = MagicMock(name="engine")
    mock_engine.dispose = AsyncMock()

    redis_init = MagicMock(return_value=redis_client)
    redis_close = AsyncMock()

    monkeypatch.setattr(
        main_module,
        "create_storage_backend",
        MagicMock(return_value=storage),
    )
    monkeypatch.setattr(main_module, "engine", mock_engine)

    monkeypatch.setattr(
        main_module.redis_manager,
        "init_client",
        redis_init,
    )
    monkeypatch.setattr(
        main_module.redis_manager,
        "close",
        redis_close,
    )

    monkeypatch.setattr(
        main_module.settings,
        "PLATFORM_OIDC_ENABLED",
        False,
    )
    monkeypatch.setattr(
        main_module.settings,
        "RATE_LIMIT_ENABLED",
        False,
    )

    return SimpleNamespace(
        app=runtime_app,
        storage=storage,
        redis_client=redis_client,
        redis_init=redis_init,
        redis_close=redis_close,
        engine=mock_engine,
    )


def _enable_oidc(monkeypatch):
    """Enable OIDC with test-only provider metadata."""
    metadata = OIDCProviderMetadata(
        issuer="https://issuer.example/",
        jwks_uri="https://issuer.example/.well-known/jwks.json",
    )

    monkeypatch.setattr(
        main_module.settings,
        "PLATFORM_OIDC_ENABLED",
        True,
    )
    monkeypatch.setattr(
        main_module.settings,
        "PLATFORM_OIDC_ISSUER",
        metadata.issuer,
    )

    return metadata


@pytest.mark.asyncio
async def test_lifespan_skips_oidc_when_disabled(
    lifecycle_runtime,
    monkeypatch,
):
    """OIDC must not create an HTTP client when the feature is disabled."""
    http_client_factory = MagicMock()

    monkeypatch.setattr(
        main_module.httpx,
        "AsyncClient",
        http_client_factory,
    )

    async with main_module.lifespan(lifecycle_runtime.app):
        assert lifecycle_runtime.app.state.platform_oidc_verifier is None
        assert lifecycle_runtime.app.state.platform_oidc_metadata is None
        assert lifecycle_runtime.app.state.platform_oidc_http_client is None

        assert lifecycle_runtime.app.state.storage is lifecycle_runtime.storage
        assert lifecycle_runtime.app.state.redis is lifecycle_runtime.redis_client

    http_client_factory.assert_not_called()
    lifecycle_runtime.redis_close.assert_awaited_once()
    lifecycle_runtime.engine.dispose.assert_awaited_once()


@pytest.mark.asyncio
async def test_lifespan_initializes_oidc_successfully(
    lifecycle_runtime,
    monkeypatch,
):
    """Discovery, JWKS warm-up and verifier creation must run in order."""
    metadata = _enable_oidc(monkeypatch)

    http_client = MagicMock(name="oidc_http_client")
    http_client.aclose = AsyncMock()

    http_client_factory = MagicMock(return_value=http_client)
    monkeypatch.setattr(
        main_module.httpx,
        "AsyncClient",
        http_client_factory,
    )

    discovery = MagicMock()
    discovery.discover = AsyncMock(return_value=metadata)

    discovery_factory = MagicMock(return_value=discovery)
    monkeypatch.setattr(
        main_module,
        "OIDCDiscoveryClient",
        discovery_factory,
    )

    jwks_manager = MagicMock()
    jwks_manager.warm_cache = AsyncMock()

    jwks_factory = MagicMock(return_value=jwks_manager)
    monkeypatch.setattr(
        main_module,
        "OIDCJWKSManager",
        jwks_factory,
    )

    verifier = MagicMock(name="platform_token_verifier")
    verifier_factory = MagicMock(return_value=verifier)

    monkeypatch.setattr(
        main_module,
        "PlatformAccessTokenVerifier",
        verifier_factory,
    )

    async with main_module.lifespan(lifecycle_runtime.app):
        assert lifecycle_runtime.app.state.platform_oidc_http_client is http_client
        assert lifecycle_runtime.app.state.platform_oidc_metadata is metadata
        assert lifecycle_runtime.app.state.platform_oidc_verifier is verifier

    http_client_factory.assert_called_once()
    discovery.discover.assert_awaited_once()
    jwks_manager.warm_cache.assert_awaited_once_with(metadata)

    discovery_factory.assert_called_once()
    jwks_factory.assert_called_once()
    verifier_factory.assert_called_once()

    http_client.aclose.assert_awaited_once()
    lifecycle_runtime.redis_close.assert_awaited_once()
    lifecycle_runtime.engine.dispose.assert_awaited_once()

    assert lifecycle_runtime.app.state.platform_oidc_http_client is None
    assert lifecycle_runtime.app.state.platform_oidc_metadata is None
    assert lifecycle_runtime.app.state.platform_oidc_verifier is None


@pytest.mark.asyncio
async def test_lifespan_closes_oidc_client_when_discovery_fails(
    lifecycle_runtime,
    monkeypatch,
):
    """A discovery failure must close the HTTP client and dispose the engine."""
    _enable_oidc(monkeypatch)

    http_client = MagicMock(name="oidc_http_client")
    http_client.aclose = AsyncMock()

    monkeypatch.setattr(
        main_module.httpx,
        "AsyncClient",
        MagicMock(return_value=http_client),
    )

    discovery = MagicMock()
    discovery.discover = AsyncMock(
        side_effect=OIDCDiscoveryError("Simulated discovery failure")
    )

    monkeypatch.setattr(
        main_module,
        "OIDCDiscoveryClient",
        MagicMock(return_value=discovery),
    )

    with pytest.raises(OIDCDiscoveryError, match="Simulated discovery failure"):
        async with main_module.lifespan(lifecycle_runtime.app):
            pass

    http_client.aclose.assert_awaited_once()
    lifecycle_runtime.engine.dispose.assert_awaited_once()

    # Redis initialization occurs after OIDC startup.
    lifecycle_runtime.redis_init.assert_not_called()
    lifecycle_runtime.redis_close.assert_not_awaited()

    assert lifecycle_runtime.app.state.platform_oidc_http_client is None
    assert lifecycle_runtime.app.state.platform_oidc_metadata is None
    assert lifecycle_runtime.app.state.platform_oidc_verifier is None


@pytest.mark.asyncio
async def test_lifespan_closes_oidc_client_when_jwks_warmup_fails(
    lifecycle_runtime,
    monkeypatch,
):
    """A JWKS warm-up failure must not leak the shared HTTP client."""
    metadata = _enable_oidc(monkeypatch)

    http_client = MagicMock(name="oidc_http_client")
    http_client.aclose = AsyncMock()

    monkeypatch.setattr(
        main_module.httpx,
        "AsyncClient",
        MagicMock(return_value=http_client),
    )

    discovery = MagicMock()
    discovery.discover = AsyncMock(return_value=metadata)

    monkeypatch.setattr(
        main_module,
        "OIDCDiscoveryClient",
        MagicMock(return_value=discovery),
    )

    jwks_manager = MagicMock()
    jwks_manager.warm_cache = AsyncMock(
        side_effect=OIDCDiscoveryError("Simulated JWKS failure")
    )

    monkeypatch.setattr(
        main_module,
        "OIDCJWKSManager",
        MagicMock(return_value=jwks_manager),
    )

    verifier_factory = MagicMock()
    monkeypatch.setattr(
        main_module,
        "PlatformAccessTokenVerifier",
        verifier_factory,
    )

    with pytest.raises(OIDCDiscoveryError, match="Simulated JWKS failure"):
        async with main_module.lifespan(lifecycle_runtime.app):
            pass

    discovery.discover.assert_awaited_once()
    jwks_manager.warm_cache.assert_awaited_once_with(metadata)
    verifier_factory.assert_not_called()

    http_client.aclose.assert_awaited_once()
    lifecycle_runtime.engine.dispose.assert_awaited_once()

    lifecycle_runtime.redis_init.assert_not_called()
    lifecycle_runtime.redis_close.assert_not_awaited()

    assert lifecycle_runtime.app.state.platform_oidc_http_client is None
    assert lifecycle_runtime.app.state.platform_oidc_metadata is None
    assert lifecycle_runtime.app.state.platform_oidc_verifier is None
