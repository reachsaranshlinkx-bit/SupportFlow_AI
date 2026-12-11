"""Platform operator JWT access-token validation utilities.

Header parsing in this module does not establish token authenticity.
Cryptographic verification is implemented separately.
"""

from __future__ import annotations

from dataclasses import dataclass

import jwt

from app.security.oidc import OIDCError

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
