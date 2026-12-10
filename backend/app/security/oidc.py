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
import jwt

from app.core.config import Settings

MAX_DISCOVERY_RESPONSE_BYTES = 64 * 1024
MAX_JWKS_RESPONSE_BYTES = 256 * 1024
MIN_RSA_KEY_SIZE_BITS = 2048

_PRIVATE_JWK_PARAMETERS = frozenset(
    {
        "d",
        "p",
        "q",
        "dp",
        "dq",
        "qi",
        "oth",
        "k",
    }
)

_RSA_JWK_ALGORITHMS = frozenset(
    {
        "RS256",
        "RS384",
        "RS512",
        "PS256",
        "PS384",
        "PS512",
    }
)

_EC_JWK_ALGORITHMS = {
    "ES256": "P-256",
    "ES384": "P-384",
    "ES512": "P-521",
}

_OKP_JWK_CURVES = frozenset({"Ed25519", "Ed448"})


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


def _algorithm_matches_jwk(
    algorithm: str,
    key_data: dict[str, Any],
) -> bool:
    """Check whether a JWK type and curve support an algorithm."""

    key_type = key_data.get("kty")

    if algorithm in _RSA_JWK_ALGORITHMS:
        return key_type == "RSA"

    if algorithm in _EC_JWK_ALGORITHMS:
        return key_type == "EC" and key_data.get("crv") == _EC_JWK_ALGORITHMS[algorithm]

    if algorithm == "EdDSA":
        return key_type == "OKP" and key_data.get("crv") in _OKP_JWK_CURVES

    return False


def validate_jwks_document(
    payload: Any,
    *,
    allowed_algorithms: tuple[str, ...],
) -> dict[str, dict[str, jwt.PyJWK]]:
    """Validate a JWKS document and build public verification keys."""

    if not isinstance(payload, dict):
        raise OIDCDiscoveryError("Provider JWKS response must be a JSON object.")

    keys = payload.get("keys")

    if not isinstance(keys, list) or not keys:
        raise OIDCDiscoveryError("Provider JWKS must contain a non-empty keys array.")

    configured_algorithms = frozenset(allowed_algorithms)

    if not configured_algorithms:
        raise OIDCConfigurationError(
            "No platform OIDC signing algorithms are configured."
        )

    validated_keys: dict[str, dict[str, jwt.PyJWK]] = {}

    for key_data in keys:
        if not isinstance(key_data, dict):
            raise OIDCDiscoveryError("Provider JWKS contains an invalid key entry.")

        kid = key_data.get("kid")

        if not isinstance(kid, str) or not kid or kid != kid.strip() or len(kid) > 256:
            raise OIDCDiscoveryError("Every provider JWKS key must have a valid kid.")

        if kid in validated_keys:
            raise OIDCDiscoveryError("Provider JWKS contains duplicate kid values.")

        key_type = key_data.get("kty")

        if not isinstance(key_type, str) or key_type not in {"RSA", "EC", "OKP"}:
            raise OIDCDiscoveryError("Provider JWKS contains an unsupported key type.")

        if _PRIVATE_JWK_PARAMETERS.intersection(key_data):
            raise OIDCDiscoveryError("Provider JWKS must contain public keys only.")

        if "use" in key_data and key_data["use"] != "sig":
            raise OIDCDiscoveryError(
                "Provider JWKS contains a key not intended for signatures."
            )

        if "key_ops" in key_data:
            key_ops = key_data["key_ops"]

            if (
                not isinstance(key_ops, list)
                or not key_ops
                or any(not isinstance(operation, str) for operation in key_ops)
                or set(key_ops) != {"verify"}
            ):
                raise OIDCDiscoveryError(
                    "Provider JWKS key operations must permit verification only."
                )

        if "alg" in key_data:
            advertised_algorithm = key_data["alg"]

            if (
                not isinstance(advertised_algorithm, str)
                or advertised_algorithm not in configured_algorithms
            ):
                raise OIDCDiscoveryError(
                    "Provider JWKS key advertises an unapproved algorithm."
                )

            candidate_algorithms = (advertised_algorithm,)
        else:
            candidate_algorithms = tuple(sorted(configured_algorithms))

        public_keys: dict[str, jwt.PyJWK] = {}

        for algorithm in candidate_algorithms:
            if not _algorithm_matches_jwk(algorithm, key_data):
                continue

            try:
                candidate_key = jwt.PyJWK.from_dict(
                    key_data,
                    algorithm=algorithm,
                )

                if algorithm in _RSA_JWK_ALGORITHMS:
                    key_size = getattr(candidate_key.key, "key_size", 0)

                    if key_size < MIN_RSA_KEY_SIZE_BITS:
                        raise OIDCDiscoveryError(
                            "Provider RSA public key must be at least 2048 bits."
                        )

                public_keys[algorithm] = candidate_key
            except (jwt.PyJWTError, TypeError, ValueError, KeyError) as exc:
                raise OIDCDiscoveryError(
                    "Provider JWKS contains an invalid public key."
                ) from exc

        if not public_keys:
            raise OIDCDiscoveryError(
                "Provider JWKS key is incompatible with configured algorithms."
            )

        validated_keys[kid] = public_keys

    return validated_keys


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


class OIDCJWKSManager:
    """Fetch and validate public signing keys from an OIDC provider.

    The caller owns the HTTPX client and its lifecycle.
    """

    def __init__(
        self,
        settings: Settings,
        http_client: httpx.AsyncClient,
    ) -> None:
        self._settings = settings
        self._http_client = http_client

    async def fetch_keys(
        self,
        metadata: OIDCProviderMetadata,
    ) -> dict[str, dict[str, jwt.PyJWK]]:
        """Fetch and validate the provider's public signing keys."""

        if not self._settings.PLATFORM_OIDC_ENABLED:
            raise OIDCConfigurationError("Platform OIDC is disabled.")

        issuer = self._settings.PLATFORM_OIDC_ISSUER

        if not issuer:
            raise OIDCConfigurationError("PLATFORM_OIDC_ISSUER is not configured.")

        if metadata.issuer != issuer:
            raise OIDCConfigurationError(
                "JWKS metadata issuer does not match configured issuer."
            )

        # Revalidate the JWKS URL immediately before making the request.
        jwks_uri = validate_jwks_uri(
            metadata.jwks_uri,
            issuer=issuer,
            allowed_origins=self._settings.PLATFORM_OIDC_ALLOWED_JWKS_ORIGINS,
        )

        try:
            async with self._http_client.stream(
                "GET",
                jwks_uri,
                headers={
                    "Accept": "application/jwk-set+json, application/json",
                },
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

                if content_type not in {
                    "application/json",
                    "application/jwk-set+json",
                }:
                    raise OIDCDiscoveryError(
                        "Provider JWKS response must use a supported JSON content type."
                    )

                body = bytearray()

                async for chunk in response.aiter_bytes():
                    body.extend(chunk)

                    if len(body) > MAX_JWKS_RESPONSE_BYTES:
                        raise OIDCDiscoveryError(
                            "Provider JWKS response exceeds the size limit."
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
                "Unable to retrieve or parse provider JWKS."
            ) from exc

        return validate_jwks_document(
            payload,
            allowed_algorithms=self._settings.PLATFORM_OIDC_ALLOWED_ALGORITHMS,
        )
