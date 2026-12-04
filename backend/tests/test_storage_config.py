"""Tests for document storage configuration."""

import pytest
from pydantic import ValidationError

from app.core.config import BACKEND_ROOT, Settings


def test_default_storage_configuration():
    settings = Settings(_env_file=None)

    assert settings.DOCUMENT_STORAGE_BACKEND == "local"
    assert settings.DOCUMENT_STORAGE_ROOT == (
        BACKEND_ROOT / "var" / "private-documents"
    )
    assert settings.DOCUMENT_STORAGE_MAX_FILE_BYTES == 25 * 1024 * 1024


def test_custom_storage_root(tmp_path):
    root = tmp_path / "private-documents"

    settings = Settings(
        _env_file=None,
        DOCUMENT_STORAGE_ROOT=str(root),
    )

    assert settings.DOCUMENT_STORAGE_ROOT == root
    assert settings.DOCUMENT_STORAGE_ROOT.is_absolute()


def test_relative_storage_root_resolves_against_backend():
    settings = Settings(
        _env_file=None,
        DOCUMENT_STORAGE_ROOT="var/custom-storage",
    )

    assert settings.DOCUMENT_STORAGE_ROOT == (BACKEND_ROOT / "var" / "custom-storage")


def test_empty_storage_root_is_rejected():
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            DOCUMENT_STORAGE_ROOT="   ",
        )


def test_unsupported_storage_backend_is_rejected():
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            DOCUMENT_STORAGE_BACKEND="s3",
        )


@pytest.mark.parametrize(
    "value",
    [0, -1, True, False, "invalid", 1.5, "1.5"],
)
def test_invalid_storage_size_limit_is_rejected(value):
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            DOCUMENT_STORAGE_MAX_FILE_BYTES=value,
        )


def test_custom_storage_size_limit():
    settings = Settings(
        _env_file=None,
        DOCUMENT_STORAGE_MAX_FILE_BYTES=10 * 1024 * 1024,
    )

    assert settings.DOCUMENT_STORAGE_MAX_FILE_BYTES == 10 * 1024 * 1024


def test_default_upload_and_recovery_lease_settings():
    settings = Settings(_env_file=None)

    assert settings.UPLOAD_LEASE_SECONDS == 120
    assert settings.UPLOAD_HEARTBEAT_INTERVAL_SECONDS == 30
    assert settings.UPLOAD_RECOVERY_LEASE_SECONDS == 120
    assert settings.UPLOAD_RECOVERY_HEARTBEAT_INTERVAL_SECONDS == 30
    assert settings.UPLOAD_ARCHIVE_LEASE_SECONDS == 120
    assert settings.UPLOAD_ARCHIVE_HEARTBEAT_INTERVAL_SECONDS == 30
    assert settings.UPLOAD_ARCHIVE_MAX_BYTES == 50 * 1024 * 1024
    assert settings.UPLOAD_ARCHIVE_MAX_ATTEMPTS == 5
    assert settings.UPLOAD_ARCHIVE_BASE_BACKOFF_SECONDS == 30
    assert settings.UPLOAD_ARCHIVE_MAX_BACKOFF_SECONDS == 1800
    assert settings.UPLOAD_ARCHIVE_VERIFICATION_MAX_ATTEMPTS == 5
    assert settings.UPLOAD_ARCHIVE_VERIFICATION_BASE_BACKOFF_SECONDS == 30
    assert settings.UPLOAD_ARCHIVE_VERIFICATION_MAX_BACKOFF_SECONDS == 1800


@pytest.mark.parametrize(
    "field",
    [
        "UPLOAD_LEASE_SECONDS",
        "UPLOAD_HEARTBEAT_INTERVAL_SECONDS",
        "UPLOAD_RECOVERY_HEARTBEAT_INTERVAL_SECONDS",
        "UPLOAD_ARCHIVE_LEASE_SECONDS",
        "UPLOAD_ARCHIVE_HEARTBEAT_INTERVAL_SECONDS",
        "UPLOAD_ARCHIVE_MAX_BYTES",
        "UPLOAD_ARCHIVE_MAX_ATTEMPTS",
        "UPLOAD_ARCHIVE_BASE_BACKOFF_SECONDS",
        "UPLOAD_ARCHIVE_MAX_BACKOFF_SECONDS",
        "UPLOAD_ARCHIVE_VERIFICATION_MAX_ATTEMPTS",
        "UPLOAD_ARCHIVE_VERIFICATION_BASE_BACKOFF_SECONDS",
        "UPLOAD_ARCHIVE_VERIFICATION_MAX_BACKOFF_SECONDS",
    ],
)
@pytest.mark.parametrize("value", [0, -5, True, False, "bad", 1.5])
def test_non_positive_or_invalid_lease_settings_are_rejected(field, value):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **{field: value})


def test_heartbeat_must_be_strictly_less_than_lease_duration():
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            UPLOAD_LEASE_SECONDS=30,
            UPLOAD_HEARTBEAT_INTERVAL_SECONDS=30,
        )

    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            UPLOAD_RECOVERY_LEASE_SECONDS=30,
            UPLOAD_RECOVERY_HEARTBEAT_INTERVAL_SECONDS=45,
        )

    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            UPLOAD_ARCHIVE_LEASE_SECONDS=30,
            UPLOAD_ARCHIVE_HEARTBEAT_INTERVAL_SECONDS=30,
        )

    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            UPLOAD_ARCHIVE_BASE_BACKOFF_SECONDS=60,
            UPLOAD_ARCHIVE_MAX_BACKOFF_SECONDS=30,
        )

    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            UPLOAD_ARCHIVE_VERIFICATION_BASE_BACKOFF_SECONDS=60,
            UPLOAD_ARCHIVE_VERIFICATION_MAX_BACKOFF_SECONDS=30,
        )
