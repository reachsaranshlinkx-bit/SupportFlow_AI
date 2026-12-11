"""Tests for platform operator JWT header parsing."""

import base64
import json

import pytest

from app.security.oidc_tokens import (
    MAX_PLATFORM_JWT_SIZE_BYTES,
    OIDCTokenError,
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
