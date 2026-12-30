"""Unit tests for test database configuration validation and safety guards."""

from unittest.mock import patch

import pytest
from sqlalchemy.ext.asyncio import create_async_engine

from tests.db_utils import get_validated_test_database_url

pytestmark = pytest.mark.unit


def test_missing_env_var_raises_runtime_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path
):
    """Verify that a missing environment variable raises a clear RuntimeError."""
    monkeypatch.delenv("SUPPORTFLOW_TEST_DATABASE_URL", raising=False)
    fake_empty_env = tmp_path / "empty.env"
    fake_empty_env.write_text("", encoding="utf-8")
    with patch("tests.db_utils.DOTENV_PATH", new=fake_empty_env):
        with pytest.raises(RuntimeError) as exc_info:
            get_validated_test_database_url(
                "SUPPORTFLOW_TEST_DATABASE_URL",
                expected_db="supportflow_test",
            )
        assert "Missing required environment variable" in str(exc_info.value)
        assert "SUPPORTFLOW_TEST_DATABASE_URL" in str(exc_info.value)
        assert "supportflow_test" in str(exc_info.value)


def test_process_env_var_overrides_env_file(monkeypatch: pytest.MonkeyPatch):
    """Verify that actual process environment variables override values in .env."""
    monkeypatch.setenv(
        "SUPPORTFLOW_TEST_DATABASE_URL",
        "postgresql+asyncpg://postgres:pass@127.0.0.1:5433/supportflow_test",
    )
    url = get_validated_test_database_url(
        "SUPPORTFLOW_TEST_DATABASE_URL",
        expected_db="supportflow_test",
    )
    assert url.database == "supportflow_test"
    assert url.host == "127.0.0.1"


def test_non_asyncpg_driver_rejected(monkeypatch: pytest.MonkeyPatch):
    """Verify that synchronous or non-asyncpg drivers are strictly rejected."""
    monkeypatch.setenv(
        "SUPPORTFLOW_TEST_DATABASE_URL",
        "postgresql://postgres:pass@127.0.0.1:5433/supportflow_test",
    )
    with pytest.raises(RuntimeError) as exc_info:
        get_validated_test_database_url(
            "SUPPORTFLOW_TEST_DATABASE_URL",
            expected_db="supportflow_test",
        )
    assert "Invalid database URL driver" in str(exc_info.value)
    assert "Expected 'postgresql+asyncpg'" in str(exc_info.value)


def test_missing_database_name_rejected(monkeypatch: pytest.MonkeyPatch):
    """Verify that a database URL with no database path is rejected."""
    monkeypatch.setenv(
        "SUPPORTFLOW_TEST_DATABASE_URL",
        "postgresql+asyncpg://postgres:pass@127.0.0.1:5433/",
    )
    with pytest.raises(RuntimeError) as exc_info:
        get_validated_test_database_url(
            "SUPPORTFLOW_TEST_DATABASE_URL",
            expected_db="supportflow_test",
        )
    assert "No database specified" in str(exc_info.value)


@pytest.mark.parametrize(
    "forbidden_db", ["supportflow_dev", "supportflow", "postgres", "template1"]
)
def test_forbidden_databases_rejected(
    forbidden_db: str, monkeypatch: pytest.MonkeyPatch
):
    """Verify that development and system databases are strictly rejected as test targets."""
    monkeypatch.setenv(
        "SUPPORTFLOW_TEST_DATABASE_URL",
        f"postgresql+asyncpg://postgres:pass@127.0.0.1:5433/{forbidden_db}",
    )
    with pytest.raises(RuntimeError) as exc_info:
        get_validated_test_database_url(
            "SUPPORTFLOW_TEST_DATABASE_URL",
            expected_db=forbidden_db,
        )
    assert "CRITICAL SAFETY VIOLATION" in str(exc_info.value)
    assert f"targets protected database '{forbidden_db}'" in str(exc_info.value)


def test_wrong_database_name_rejected(monkeypatch: pytest.MonkeyPatch):
    """Verify that a URL targeting a database other than expected_db is rejected."""
    monkeypatch.setenv(
        "SUPPORTFLOW_TEST_DATABASE_URL",
        "postgresql+asyncpg://postgres:pass@127.0.0.1:5433/some_other_test_db",
    )
    with pytest.raises(RuntimeError) as exc_info:
        get_validated_test_database_url(
            "SUPPORTFLOW_TEST_DATABASE_URL",
            expected_db="supportflow_test",
        )
    assert "CRITICAL SAFETY VIOLATION" in str(exc_info.value)
    assert "Expected exactly 'supportflow_test'" in str(exc_info.value)


def test_password_not_exposed_in_exception_messages(monkeypatch: pytest.MonkeyPatch):
    """Verify that passwords are never exposed in validation error messages."""
    secret_password = "super_secret_p@ssw0rd!_12345"
    monkeypatch.setenv(
        "SUPPORTFLOW_TEST_DATABASE_URL",
        f"postgresql+asyncpg://postgres:{secret_password}@127.0.0.1:5433/supportflow_dev",
    )
    with pytest.raises(RuntimeError) as exc_info:
        get_validated_test_database_url(
            "SUPPORTFLOW_TEST_DATABASE_URL",
            expected_db="supportflow_test",
        )
    error_msg = str(exc_info.value)
    assert secret_password not in error_msg
    assert "***" in error_msg or "supportflow_dev" in error_msg


def test_unit_test_cannot_connect_to_database():
    """Verify that the conftest safety guard prevents unit tests from opening connections."""
    fake_engine = create_async_engine(
        "postgresql+asyncpg://postgres:pass@localhost:5433/supportflow_test"
    )
    with pytest.raises(RuntimeError) as exc_info:
        # Attempting connect in an offline unit test must fail immediately
        fake_engine.connect()
    assert "CRITICAL SAFETY VIOLATION" in str(exc_info.value)
    assert (
        "unit test attempted to open a database connection"
        in str(exc_info.value).lower()
    )
