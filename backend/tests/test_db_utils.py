"""Unit tests for backend/tests/db_utils.py."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests import db_utils


def test_process_env_overrides_dotenv(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    dotenv_file = tmp_path / ".env"
    dotenv_file.write_text(
        "SUPPORTFLOW_TEST_DATABASE_URL=postgresql+asyncpg://u:p@localhost:5435/wrong_db\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(db_utils, "DOTENV_PATH", dotenv_file)
    monkeypatch.setenv(
        "SUPPORTFLOW_TEST_DATABASE_URL",
        "postgresql+asyncpg://u:p@localhost:5435/supportflow_test",
    )

    url = db_utils.get_validated_test_database_url(
        "SUPPORTFLOW_TEST_DATABASE_URL", expected_db="supportflow_test"
    )
    assert url.database == "supportflow_test"
    assert url.drivername == "postgresql+asyncpg"


def test_explicitly_empty_process_env_rejected_even_with_dotenv(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    dotenv_file = tmp_path / ".env"
    dotenv_file.write_text(
        "SUPPORTFLOW_TEST_DATABASE_URL=postgresql+asyncpg://u:p@localhost:5435/supportflow_test\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(db_utils, "DOTENV_PATH", dotenv_file)
    monkeypatch.setenv("SUPPORTFLOW_TEST_DATABASE_URL", "   ")

    with pytest.raises(RuntimeError, match="explicitly set to an empty value"):
        db_utils.get_validated_test_database_url(
            "SUPPORTFLOW_TEST_DATABASE_URL", expected_db="supportflow_test"
        )


def test_missing_env_var_rejected(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("SUPPORTFLOW_TEST_DATABASE_URL", raising=False)
    monkeypatch.setattr(db_utils, "DOTENV_PATH", tmp_path / "missing.env")

    with pytest.raises(RuntimeError, match="Missing required environment variable"):
        db_utils.get_validated_test_database_url(
            "SUPPORTFLOW_TEST_DATABASE_URL", expected_db="supportflow_test"
        )


def test_empty_expected_db_rejected() -> None:
    with pytest.raises(ValueError, match="expected_db"):
        db_utils.get_validated_test_database_url(
            "SUPPORTFLOW_TEST_DATABASE_URL", expected_db="  "
        )


def test_wrong_database_and_case_mismatch_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        "SUPPORTFLOW_TEST_DATABASE_URL",
        "postgresql+asyncpg://secret_user:secret_pass@db.internal:5435/SupportFlow_Test?sslmode=require",
    )
    with pytest.raises(RuntimeError) as exc_info:
        db_utils.get_validated_test_database_url(
            "SUPPORTFLOW_TEST_DATABASE_URL", expected_db="supportflow_test"
        )
    msg = str(exc_info.value)
    assert "secret_user" not in msg
    assert "secret_pass" not in msg
    assert "sslmode" not in msg


@pytest.mark.parametrize(
    "forbidden_db",
    ["supportflow_dev", "supportflow", "postgres", "template0", "template1"],
)
def test_forbidden_databases_rejected(
    monkeypatch: pytest.MonkeyPatch, forbidden_db: str
) -> None:
    monkeypatch.setenv(
        "SUPPORTFLOW_TEST_DATABASE_URL",
        f"postgresql+asyncpg://secret_user:secret_pass@localhost:5435/{forbidden_db}?token=abc",
    )
    with pytest.raises(RuntimeError, match="CRITICAL SAFETY VIOLATION") as exc_info:
        db_utils.get_validated_test_database_url(
            "SUPPORTFLOW_TEST_DATABASE_URL", expected_db="supportflow_test"
        )
    msg = str(exc_info.value)
    assert "secret_user" not in msg
    assert "secret_pass" not in msg
    assert "token=abc" not in msg


def test_wrong_driver_rejected_without_leaking_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        "SUPPORTFLOW_TEST_DATABASE_URL",
        "postgresql://secret_user:secret_pass@localhost:5435/supportflow_test?ssl=true",
    )
    with pytest.raises(RuntimeError, match="Invalid database URL driver") as exc_info:
        db_utils.get_validated_test_database_url(
            "SUPPORTFLOW_TEST_DATABASE_URL", expected_db="supportflow_test"
        )
    msg = str(exc_info.value)
    assert "secret_user" not in msg
    assert "secret_pass" not in msg
    assert "ssl=true" not in msg


def test_malformed_url_rejected_without_leaking_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        "SUPPORTFLOW_TEST_DATABASE_URL",
        "://secret_user:secret_pass@host/db?api_key=xyz",
    )
    with pytest.raises(RuntimeError, match="Failed to parse") as exc_info:
        db_utils.get_validated_test_database_url(
            "SUPPORTFLOW_TEST_DATABASE_URL", expected_db="supportflow_test"
        )
    msg = str(exc_info.value)
    assert "secret_user" not in msg
    assert "secret_pass" not in msg
    assert "api_key=xyz" not in msg
