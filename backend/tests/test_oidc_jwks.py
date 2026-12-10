"""Unit tests for OIDC JWKS public-key validation."""

import json

import pytest
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from jwt.algorithms import ECAlgorithm, RSAAlgorithm

from app.security.oidc import (
    OIDCDiscoveryError,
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
