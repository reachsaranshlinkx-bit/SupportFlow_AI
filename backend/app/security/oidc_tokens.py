"""Platform operator JWT access-token validation utilities.

Header parsing in this module does not establish token authenticity.
Cryptographic verification is implemented separately.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import jwt

from app.security.oidc import (
    OIDCConfigurationError,
    OIDCError,
    OIDCJWKSManager,
    OIDCProviderMetadata,
)

MAX_PLATFORM_JWT_SIZE_BYTES = 32 * 1024

_UNTRUSTED_KEY_SOURCE_HEADERS = frozenset(
    {
        "jku",
        "jwk",
        "x5u",
        "x5c",
    }
)

_UNSUPPORTED_CRITICAL_HEADERS = frozenset(
    {
        "crit",
        "b64",
    }
)


class OIDCTokenError(OIDCError):
    """Raised when a platform operator JWT is invalid."""


@dataclass(frozen=True, slots=True)
class UnverifiedJWTHeader:
    """Untrusted JWT header fields extracted before signature verification."""

    kid: str
    algorithm: str


def parse_unverified_jwt_header(
    token: str,
    *,
    allowed_algorithms: tuple[str, ...],
) -> UnverifiedJWTHeader:
    """Parse and validate JWT header structure without trusting the token."""

    if not isinstance(token, str) or not token:
        raise OIDCTokenError("Platform JWT must be a non-empty string.")

    try:
        token_size = len(token.encode("utf-8"))
    except UnicodeEncodeError as exc:
        raise OIDCTokenError("Platform JWT has invalid encoding.") from exc

    if token_size > MAX_PLATFORM_JWT_SIZE_BYTES:
        raise OIDCTokenError("Platform JWT exceeds the permitted size.")

    try:
        header = jwt.get_unverified_header(token)
    except (jwt.PyJWTError, TypeError, ValueError, UnicodeError) as exc:
        raise OIDCTokenError("Platform JWT header is malformed.") from exc

    if not isinstance(header, dict):
        raise OIDCTokenError("Platform JWT header must be a JSON object.")

    if _UNTRUSTED_KEY_SOURCE_HEADERS.intersection(header):
        raise OIDCTokenError("Platform JWT cannot provide its own key source.")

    if _UNSUPPORTED_CRITICAL_HEADERS.intersection(header):
        raise OIDCTokenError("Platform JWT uses an unsupported critical header.")

    algorithm = header.get("alg")

    if not isinstance(algorithm, str) or algorithm not in frozenset(allowed_algorithms):
        raise OIDCTokenError("Platform JWT uses an unapproved signing algorithm.")

    kid = header.get("kid")

    if (
        not isinstance(kid, str)
        or not kid
        or kid != kid.strip()
        or len(kid) > 256
        or not kid.isprintable()
    ):
        raise OIDCTokenError("Platform JWT must contain a valid key identifier.")

    return UnverifiedJWTHeader(
        kid=kid,
        algorithm=algorithm,
    )


class PlatformAccessTokenVerifier:
    """Verify platform operator JWT signatures using trusted OIDC keys.

    This stage verifies cryptographic signatures only. Claims such as
    issuer, audience, expiration and not-before are validated separately.
    """

    def __init__(
        self,
        settings: Any,
        jwks_manager: OIDCJWKSManager,
        metadata: OIDCProviderMetadata,
    ) -> None:
        self._settings = settings
        self._jwks_manager = jwks_manager
        self._metadata = metadata

    async def verify_signature(
        self,
        token: str,
    ) -> dict[str, Any]:
        """Verify the JWT signature and return its signed payload."""

        if not self._settings.PLATFORM_OIDC_ENABLED:
            raise OIDCConfigurationError("Platform OIDC is disabled.")

        issuer = self._settings.PLATFORM_OIDC_ISSUER

        if not issuer or self._metadata.issuer != issuer:
            raise OIDCConfigurationError(
                "JWT verifier metadata does not match configured issuer."
            )

        header = parse_unverified_jwt_header(
            token,
            allowed_algorithms=(self._settings.PLATFORM_OIDC_ALLOWED_ALGORITHMS),
        )

        # The key must come from the trusted JWKS manager.
        public_jwk = await self._jwks_manager.get_key(
            self._metadata,
            kid=header.kid,
            algorithm=header.algorithm,
        )

        try:
            payload = jwt.decode(
                token,
                key=public_jwk.key,
                algorithms=[header.algorithm],
                options={
                    "verify_signature": True,
                    "verify_exp": False,
                    "verify_nbf": False,
                    "verify_iat": False,
                    "verify_aud": False,
                    "verify_iss": False,
                    "verify_sub": False,
                    "verify_jti": False,
                },
            )
        except (jwt.PyJWTError, TypeError, ValueError) as exc:
            raise OIDCTokenError("Platform JWT signature verification failed.") from exc

        if not isinstance(payload, dict):
            raise OIDCTokenError("Platform JWT payload must be a JSON object.")

        return payload
