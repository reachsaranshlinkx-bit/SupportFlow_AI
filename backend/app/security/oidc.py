"""Platform operator OpenID Connect discovery utilities.

This module is intentionally separate from SupportFlow's HS256
user-session token service.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.core.config import Settings

MAX_DISCOVERY_RESPONSE_BYTES = 64 * 1024


class OIDCError(Exception):
    """Base exception for platform OIDC operations."""


class OIDCConfigurationError(OIDCError):
    """Raised when platform OIDC configuration is unavailable or invalid."""


class OIDCDiscoveryError(OIDCError):
    """Raised when provider discovery fails or metadata is invalid."""


@dataclass(frozen=True, slots=True)
class OIDCProviderMetadata:
    """Validated provider metadata required by the OIDC verifier."""

    issuer: str
    jwks_uri: str


def build_discovery_url(issuer: str) -> str:
    """Build the OpenID Connect discovery URL from a trusted issuer."""

    if (
        not isinstance(issuer, str)
        or not issuer
        or issuer != issuer.strip()
        or any(character.isspace() for character in issuer)
        or "?" in issuer
        or "#" in issuer
        or "\\" in issuer
    ):
        raise OIDCConfigurationError("Invalid configured OIDC issuer.")

    try:
        parsed = urlsplit(issuer)
        hostname = parsed.hostname
        port = parsed.port
    except ValueError as exc:
        raise OIDCConfigurationError("Invalid configured OIDC issuer URL.") from exc

    if (
        parsed.scheme != "https"
        or not parsed.netloc
        or not hostname
        or port == 0
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise OIDCConfigurationError(
            "The configured OIDC issuer must be an absolute HTTPS URL."
        )

    # Remove one terminating slash while preserving issuer path components.
    base_issuer = issuer.removesuffix("/")

    return f"{base_issuer}/.well-known/openid-configuration"


def _origin_key(value: str) -> tuple[str, str, int]:
    """Return a normalized HTTPS origin key for exact origin comparison."""

    try:
        parsed = urlsplit(value)
        hostname = parsed.hostname
        port = parsed.port or 443
    except ValueError as exc:
        raise OIDCDiscoveryError("Invalid HTTPS origin.") from exc

    if not hostname:
        raise OIDCDiscoveryError("Invalid HTTPS origin.")

    return (
        parsed.scheme.lower(),
        hostname.lower().rstrip("."),
        port,
    )


def validate_jwks_uri(
    value: Any,
    *,
    issuer: str,
    allowed_origins: tuple[str, ...] = (),
) -> str:
    """Validate that the advertised JWKS endpoint is an HTTPS URL."""

    if (
        not isinstance(value, str)
        or not value
        or value != value.strip()
        or any(character.isspace() for character in value)
        or "\\" in value
        or "#" in value
    ):
        raise OIDCDiscoveryError("Provider returned an invalid JWKS URI.")

    # Trust the issuer's origin and explicitly approved additional origins.
    trusted_origins = {_origin_key(issuer)}
    trusted_origins.update(_origin_key(origin) for origin in allowed_origins)

    # Compare scheme, hostname and effective port, not just hostname.
    if _origin_key(value) not in trusted_origins:
        raise OIDCDiscoveryError(
            "Provider JWKS URI origin is not in the configured trust allow-list."
        )

    try:
        parsed = urlsplit(value)
        hostname = parsed.hostname
        port = parsed.port
    except ValueError as exc:
        raise OIDCDiscoveryError("Provider returned an invalid JWKS URI.") from exc

    if (
        parsed.scheme != "https"
        or not parsed.netloc
        or not hostname
        or port == 0
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise OIDCDiscoveryError(
            "Provider JWKS URI must be an absolute HTTPS URL without credentials."
        )

    return value


class OIDCDiscoveryClient:
    """Retrieve and validate metadata from the configured OIDC provider.

    The caller owns the HTTPX client and its lifecycle.
    """

    def __init__(
        self,
        settings: Settings,
        http_client: httpx.AsyncClient,
    ) -> None:
        self._settings = settings
        self._http_client = http_client

    async def discover(self) -> OIDCProviderMetadata:
        """Retrieve and validate provider discovery metadata."""

        if not self._settings.PLATFORM_OIDC_ENABLED:
            raise OIDCConfigurationError("Platform OIDC is disabled.")

        issuer = self._settings.PLATFORM_OIDC_ISSUER

        if not issuer:
            raise OIDCConfigurationError("PLATFORM_OIDC_ISSUER is not configured.")

        discovery_url = build_discovery_url(issuer)

        try:
            async with self._http_client.stream(
                "GET",
                discovery_url,
                headers={"Accept": "application/json"},
                timeout=self._settings.PLATFORM_OIDC_DISCOVERY_TIMEOUT_SECONDS,
                follow_redirects=False,
            ) as response:
                response.raise_for_status()

                content_type = (
                    response.headers.get("content-type", "")
                    .split(";", maxsplit=1)[0]
                    .strip()
                    .lower()
                )

                if content_type != "application/json":
                    raise OIDCDiscoveryError(
                        "Provider discovery response must use application/json."
                    )

                body = bytearray()

                async for chunk in response.aiter_bytes():
                    body.extend(chunk)

                    if len(body) > MAX_DISCOVERY_RESPONSE_BYTES:
                        raise OIDCDiscoveryError(
                            "Provider discovery response exceeds the size limit."
                        )

            payload = json.loads(body)

        except OIDCDiscoveryError:
            raise
        except (
            httpx.HTTPError,
            json.JSONDecodeError,
            UnicodeDecodeError,
        ) as exc:
            raise OIDCDiscoveryError(
                "Unable to retrieve or parse OIDC provider metadata."
            ) from exc

        if not isinstance(payload, dict):
            raise OIDCDiscoveryError(
                "Provider discovery response must be a JSON object."
            )

        # Exact issuer matching prevents accepting metadata for another issuer.
        if payload.get("issuer") != issuer:
            raise OIDCDiscoveryError(
                "Provider discovery issuer does not match configured issuer."
            )

        jwks_uri = validate_jwks_uri(
            payload.get("jwks_uri"),
            issuer=issuer,
            allowed_origins=(self._settings.PLATFORM_OIDC_ALLOWED_JWKS_ORIGINS),
        )

        return OIDCProviderMetadata(
            issuer=issuer,
            jwks_uri=jwks_uri,
        )
