"""Unit tests for Argon2id cryptographic password security module."""

import logging

import pytest

from app.core.security import (
    ARGON2_HASH_LEN,
    ARGON2_MEMORY_COST,
    ARGON2_PARALLELISM,
    ARGON2_SALT_LEN,
    ARGON2_TIME_COST,
    UNUSABLE_PASSWORD_HASH,
    get_dummy_argon2_hash,
    get_password_hash,
    is_unusable_password_hash,
    needs_rehash,
    verify_password,
    verify_password_timing_safe,
)

pytestmark = pytest.mark.unit


def test_argon2id_parameters_conform_to_owasp():
    """Verify Argon2id parameter constants match OWASP recommendations."""
    assert ARGON2_TIME_COST == 3
    assert ARGON2_MEMORY_COST == 65536  # 64 MiB
    assert ARGON2_PARALLELISM == 1
    assert ARGON2_HASH_LEN == 32
    assert ARGON2_SALT_LEN == 16


def test_lazy_initialization_of_dummy_hash():
    """Verify dummy hash is lazily initialized and formatted as a valid Argon2id string."""
    dummy = get_dummy_argon2_hash()
    assert isinstance(dummy, str)
    assert dummy.startswith("$argon2id$v=19$m=65536,t=3,p=1$")
    # Idempotent call returns identical cached hash
    assert get_dummy_argon2_hash() is dummy


def test_get_password_hash_generates_valid_argon2id_string():
    """Verify hash format contains argon2id signature and configured parameters."""
    password = "SuperSecretPassword123!"
    hashed = get_password_hash(password)

    assert isinstance(hashed, str)
    assert hashed.startswith("$argon2id$v=19$m=65536,t=3,p=1$")
    assert not needs_rehash(hashed)


def test_password_hash_input_validation():
    """Verify get_password_hash rejects non-string and empty inputs."""
    with pytest.raises(TypeError, match="Password must be a string"):
        get_password_hash(12345)  # type: ignore

    with pytest.raises(ValueError, match="Password cannot be empty"):
        get_password_hash("")


def test_unusable_placeholder_hash_properties():
    """Verify properties of the UNUSABLE_PASSWORD_HASH placeholder."""
    assert is_unusable_password_hash(UNUSABLE_PASSWORD_HASH) is True
    assert is_unusable_password_hash(None) is True
    assert is_unusable_password_hash("") is True
    assert is_unusable_password_hash("$argon2id$v=19$m=65536,t=3,p=1$unusable_custom") is True
    assert is_unusable_password_hash("$argon2id$v=19$m=65536,t=3,p=1$normal_hash_abc") is False


def test_unusable_placeholder_cannot_authenticate():
    """Ensure unusable password placeholders can never authenticate under any candidate."""
    candidates = [
        "password",
        "admin",
        "unusable_password_hash_placeholder",
        "SuperSecret123!",
        "",
        "   ",
    ]
    for candidate in candidates:
        assert verify_password(candidate, UNUSABLE_PASSWORD_HASH) is False
        assert verify_password_timing_safe(candidate, UNUSABLE_PASSWORD_HASH) is False


def test_timing_safe_missing_stored_hash():
    """Verify timing-safe verification rejects missing hashes after executing dummy verification."""
    assert verify_password_timing_safe("Password123!", None) is False
    assert verify_password_timing_safe("Password123!", "") is False
    assert verify_password_timing_safe("Password123!", 12345) is False  # type: ignore


def test_timing_safe_unusable_placeholder_hash():
    """Verify timing-safe verification rejects unusable placeholders."""
    assert verify_password_timing_safe("SecretPass1!", UNUSABLE_PASSWORD_HASH) is False
    assert verify_password_timing_safe("SecretPass1!", "$argon2id$v=19$m=65536,t=3,p=1$unusable_prefix") is False


def test_timing_safe_malformed_argon2_hash():
    """Verify timing-safe verification handles malformed/corrupted hashes safely."""
    malformed_hashes = [
        "not_an_argon2_hash",
        "$argon2id$malformed",
        "$argon2id$v=19$m=65536,t=3,p=1$invalid_base64_salt$invalid_digest",
        "$pbkdf2-sha256$29000$badhash",
        "$bcrypt$v=98$badhash",
    ]
    for bad_hash in malformed_hashes:
        assert verify_password(bad_hash, "SecretPass1!") is False
        assert verify_password_timing_safe("SecretPass1!", bad_hash) is False


def test_timing_safe_wrong_password_against_valid_hash():
    """Verify timing-safe verification returns False for incorrect password."""
    valid_hash = get_password_hash("CorrectPassword123!")
    assert verify_password_timing_safe("WrongPassword123!", valid_hash) is False
    assert verify_password_timing_safe("", valid_hash) is False


def test_timing_safe_correct_password_against_valid_hash():
    """Verify timing-safe verification returns True for correct password."""
    password = "CorrectHorseBatteryStaple42!"
    valid_hash = get_password_hash(password)
    assert verify_password_timing_safe(password, valid_hash) is True


def test_needs_rehash_detection():
    """Verify needs_rehash returns False for current parameters and True for outdated/unusable ones."""
    fresh_hash = get_password_hash("TestPassword123")
    assert needs_rehash(fresh_hash) is False
    assert needs_rehash(UNUSABLE_PASSWORD_HASH) is True
    assert needs_rehash("corrupted_hash") is True
    assert needs_rehash("") is True


def test_no_passwords_or_hashes_logged_during_verification(caplog: pytest.LogCaptureFixture):
    """Verify security logger never leaks passwords or hashes in log messages."""
    secret = "TopSecretPassword999!"
    secret_hash = get_password_hash(secret)

    with caplog.at_level(logging.DEBUG):
        verify_password("wrong_password", secret_hash)
        verify_password_timing_safe("wrong_password", secret_hash)
        verify_password_timing_safe(secret, "malformed_hash")

    # Confirm secrets are not present in any captured log records
    for record in caplog.records:
        assert secret not in record.message
        assert secret_hash not in record.message
