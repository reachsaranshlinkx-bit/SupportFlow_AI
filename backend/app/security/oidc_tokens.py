"""Platform operator JWT verification utilities.

Unverified header parsing does not establish token authenticity.
Use PlatformAccessTokenVerifier for signature and claims validation.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import Any

import jwt

from app.core.config import Settings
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


def _read_numeric_date(
    payload: dict[str, Any],
    claim_name: str,
) -> float:
    """Read a valid JWT NumericDate claim."""

    value = payload.get(claim_name)

    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise OIDCTokenError(f"Platform JWT requires a valid {claim_name} claim.")

    try:
        numeric_value = float(value)
    except (OverflowError, ValueError) as exc:
        raise OIDCTokenError(
            f"Platform JWT contains an invalid {claim_name} claim."
        ) from exc

    if not math.isfinite(numeric_value):
        raise OIDCTokenError(f"Platform JWT contains an invalid {claim_name} claim.")

    return numeric_value


def _validate_standard_jwt_claims(
    payload: dict[str, Any],
    *,
    expected_issuer: str,
    expected_audience: str,
    current_time: float,
    clock_skew_seconds: int,
) -> dict[str, Any]:
    """Validate standard claims after successful signature verification."""

    if not expected_issuer:
        raise OIDCConfigurationError("Platform OIDC issuer is not configured.")

    if not expected_audience:
        raise OIDCConfigurationError("Platform OIDC audience is not configured.")

    if (
        isinstance(clock_skew_seconds, bool)
        or not isinstance(clock_skew_seconds, int)
        or clock_skew_seconds < 0
    ):
        raise OIDCConfigurationError(
            "Platform OIDC clock skew configuration is invalid."
        )

    if payload.get("iss") != expected_issuer:
        raise OIDCTokenError(
            "Platform JWT issuer does not match the configured issuer."
        )

    subject = payload.get("sub")

    if not isinstance(subject, str) or not subject.strip():
        raise OIDCTokenError("Platform JWT requires a valid subject.")

    audience = payload.get("aud")

    if isinstance(audience, str):
        audiences = (audience,)
    elif (
        isinstance(audience, list)
        and audience
        and all(isinstance(item, str) and item for item in audience)
    ):
        audiences = tuple(audience)
    else:
        raise OIDCTokenError("Platform JWT contains an invalid audience.")

    if expected_audience not in audiences:
        raise OIDCTokenError(
            "Platform JWT audience does not match the configured audience."
        )

    expiration = _read_numeric_date(payload, "exp")
    issued_at = _read_numeric_date(payload, "iat")

    not_before = None

    if "nbf" in payload:
        not_before = _read_numeric_date(payload, "nbf")

    leeway = float(clock_skew_seconds)

    if current_time >= expiration + leeway:
        raise OIDCTokenError("Platform JWT has expired.")

    if issued_at > current_time + leeway:
        raise OIDCTokenError("Platform JWT issued-at time is in the future.")

    if not_before is not None and current_time + leeway < not_before:
        raise OIDCTokenError("Platform JWT is not yet valid.")

    return payload


class PlatformAccessTokenVerifier:
    """Verify platform operator JWT signatures and standard claims.

    verify_signature() checks the signature only.
    verify_standard_claims() checks the signature and standard claims.
    Access-token profile validation is a separate requirement.
    """

    def __init__(
        self,
        settings: Settings,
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

    async def verify_standard_claims(
        self,
        token: str,
    ) -> dict[str, Any]:
        """Verify the signature and validate standard JWT claims."""

        # This returns a payload only after signature verification.
        payload = await self.verify_signature(token)

        issuer = self._settings.PLATFORM_OIDC_ISSUER
        audience = self._settings.PLATFORM_OIDC_AUDIENCE

        if not issuer:
            raise OIDCConfigurationError("Platform OIDC issuer is not configured.")

        if not audience:
            raise OIDCConfigurationError("Platform OIDC audience is not configured.")

        return _validate_standard_jwt_claims(
            payload,
            expected_issuer=issuer,
            expected_audience=audience,
            current_time=_unix_time(),
            clock_skew_seconds=(self._settings.PLATFORM_OIDC_CLOCK_SKEW_SECONDS),
        )

    async def verify_access_token_profile(
        self,
        token: str,
    ) -> dict[str, Any]:
        """Verify RFC 9068 claims and SupportFlow operator API scope."""

        # First establish signature and standard claim validity.
        payload = await self.verify_standard_claims(token)

        # The header is now covered by the successfully verified signature.
        try:
            header = jwt.get_unverified_header(token)
        except (jwt.PyJWTError, TypeError, ValueError) as exc:
            raise OIDCTokenError("Platform JWT header is invalid.") from exc

        token_type = header.get("typ")
        allowed_types = {
            "at+jwt",
            "application/at+jwt",
        }
        if not isinstance(token_type, str) or token_type.lower() not in allowed_types:
            raise OIDCTokenError("Platform JWT has an invalid RFC 9068 typ header.")

        # Validate the registered OAuth client.
        expected_client_id = self._settings.PLATFORM_OIDC_CLIENT_ID

        if not expected_client_id:
            raise OIDCConfigurationError("Platform OIDC client ID is not configured.")
        client_id = payload.get("client_id")
        if (
            not isinstance(client_id, str)
            or not client_id
            or client_id != client_id.strip()
            or client_id != expected_client_id
        ):
            raise OIDCTokenError("Platform JWT client ID is invalid.")
        # RFC 9068 requires a JWT ID.
        jti = payload.get("jti")
        if not isinstance(jti, str) or not jti or jti != jti.strip():
            raise OIDCTokenError("Platform JWT requires a valid jti claim.")

        # SupportFlow-specific access policy.
        scope = payload.get("scope")
        if not isinstance(scope, str) or "platform:access" not in scope.split():
            raise OIDCTokenError(
                "Platform JWT lacks the required platform:access scope."
            )
        return payload


class PlatformIDTokenVerifier:
    """Cryptographically verify Auth0 OIDC ID tokens for the bootstrap CLI."""

    def __init__(
        self,
        settings: Settings,
        jwks_manager: OIDCJWKSManager,
        metadata: OIDCProviderMetadata,
    ) -> None:
        self._settings = settings
        self._jwks_manager = jwks_manager
        self._metadata = metadata

    async def verify_id_token(
        self,
        token: str,
    ) -> dict[str, Any]:
        """Verify an ID token and require a verified email identity."""

        if not self._settings.PLATFORM_OIDC_ENABLED:
            raise OIDCConfigurationError("Platform OIDC is disabled.")

        issuer = self._settings.PLATFORM_OIDC_ISSUER
        client_id = self._settings.PLATFORM_OIDC_CLIENT_ID

        if not issuer or self._metadata.issuer != issuer:
            raise OIDCConfigurationError(
                "ID token verifier metadata does not match the configured issuer."
            )

        if not client_id:
            raise OIDCConfigurationError(
                "Native CLI application Client ID is not configured."
            )

        # Reject unsafe JWT headers before requesting a signing key.
        parsed_header = parse_unverified_jwt_header(
            token,
            allowed_algorithms=(self._settings.PLATFORM_OIDC_ALLOWED_ALGORITHMS),
        )

        try:
            unverified_header = jwt.get_unverified_header(token)
        except (jwt.PyJWTError, TypeError, ValueError) as exc:
            raise OIDCTokenError("ID token header is invalid.") from exc

        token_type = unverified_header.get("typ")

        if token_type is not None:
            if not isinstance(token_type, str):
                raise OIDCTokenError("ID token has an invalid typ header.")

            normalized_type = token_type.lower()

            if normalized_type in {
                "at+jwt",
                "application/at+jwt",
            }:
                raise OIDCTokenError("An access token cannot be used as an ID token.")

            if normalized_type != "jwt":
                raise OIDCTokenError("ID token has an invalid typ header.")

        # Retrieve the signing key exclusively from the trusted JWKS manager.
        public_jwk = await self._jwks_manager.get_key(
            self._metadata,
            kid=parsed_header.kid,
            algorithm=parsed_header.algorithm,
        )

        try:
            payload = jwt.decode(
                token,
                key=public_jwk.key,
                algorithms=[parsed_header.algorithm],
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
            raise OIDCTokenError("ID token signature verification failed.") from exc

        if not isinstance(payload, dict):
            raise OIDCTokenError("ID token payload must be a JSON object.")

        # Validate issuer, audience, exp, iat and optional nbf.
        claims = _validate_standard_jwt_claims(
            payload,
            expected_issuer=issuer,
            expected_audience=client_id,
            current_time=_unix_time(),
            clock_skew_seconds=(self._settings.PLATFORM_OIDC_CLOCK_SKEW_SECONDS),
        )

        audience = claims["aud"]
        audiences = (audience,) if isinstance(audience, str) else tuple(audience)

        authorized_party = claims.get("azp")

        if len(audiences) > 1 and authorized_party != client_id:
            raise OIDCTokenError("ID token requires the correct authorized party.")

        if authorized_party is not None and authorized_party != client_id:
            raise OIDCTokenError(
                "ID token authorized party does not match the Native application."
            )

        subject = claims.get("sub")

        if len(subject) > 255:
            raise OIDCTokenError(
                "ID token subject exceeds the supported identity length."
            )

        email = claims.get("email")

        if (
            not isinstance(email, str)
            or not email
            or email != email.strip()
            or len(email) > 320
            or "@" not in email
        ):
            raise OIDCTokenError("ID token does not contain a valid email address.")

        if claims.get("email_verified") is not True:
            raise OIDCTokenError("The Auth0 account email must be verified.")

        return claims


def _unix_time() -> float:
    """Return the current Unix timestamp."""
    return time.time()
