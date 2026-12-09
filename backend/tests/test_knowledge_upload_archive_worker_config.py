import pytest
from pydantic import ValidationError

from app.core.config import Settings


@pytest.mark.unit
def test_archive_selection_is_disabled_by_default() -> None:
    config = Settings(_env_file=None)

    assert config.UPLOAD_ARCHIVE_SELECTION_ENABLED is False
    assert config.UPLOAD_ARCHIVE_RETENTION_DAYS is None
    assert config.UPLOAD_ARCHIVE_SELECTION_BATCH_SIZE == 100
    assert config.UPLOAD_ARCHIVE_WORKER_POLL_INTERVAL_SECONDS == 30


@pytest.mark.unit
def test_archive_selection_requires_retention_days() -> None:
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            UPLOAD_ARCHIVE_SELECTION_ENABLED=True,
        )


@pytest.mark.unit
def test_archive_selection_accepts_valid_configuration() -> None:
    config = Settings(
        _env_file=None,
        UPLOAD_ARCHIVE_SELECTION_ENABLED=True,
        UPLOAD_ARCHIVE_RETENTION_DAYS=30,
        UPLOAD_ARCHIVE_SELECTION_BATCH_SIZE=50,
    )

    assert config.UPLOAD_ARCHIVE_SELECTION_ENABLED is True
    assert config.UPLOAD_ARCHIVE_RETENTION_DAYS == 30
    assert config.UPLOAD_ARCHIVE_SELECTION_BATCH_SIZE == 50


@pytest.mark.unit
@pytest.mark.parametrize("batch_size", [0, -1, 501])
def test_archive_selection_rejects_invalid_batch_size(
    batch_size: int,
) -> None:
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            UPLOAD_ARCHIVE_SELECTION_BATCH_SIZE=batch_size,
        )


@pytest.mark.unit
@pytest.mark.parametrize("retention_days", [0, -1])
def test_archive_selection_rejects_invalid_retention_days(
    retention_days: int,
) -> None:
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            UPLOAD_ARCHIVE_RETENTION_DAYS=retention_days,
        )


@pytest.mark.unit
def test_archive_worker_rejects_invalid_poll_interval() -> None:
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            UPLOAD_ARCHIVE_WORKER_POLL_INTERVAL_SECONDS=0,
        )


@pytest.mark.unit
def test_archive_purge_is_disabled_by_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("UPLOAD_ARCHIVE_PURGE_ENABLED", raising=False)
    monkeypatch.delenv("UPLOAD_ARCHIVE_PURGE_RETENTION_DAYS", raising=False)
    monkeypatch.delenv("UPLOAD_ARCHIVE_PURGE_BATCH_SIZE", raising=False)

    config = Settings(_env_file=None)

    assert config.UPLOAD_ARCHIVE_PURGE_ENABLED is False
    assert config.UPLOAD_ARCHIVE_PURGE_RETENTION_DAYS is None
    assert config.UPLOAD_ARCHIVE_PURGE_BATCH_SIZE == 100


@pytest.mark.unit
def test_archive_purge_requires_retention_days() -> None:
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            UPLOAD_ARCHIVE_PURGE_ENABLED=True,
        )


@pytest.mark.unit
def test_archive_purge_accepts_valid_configuration() -> None:
    config = Settings(
        _env_file=None,
        UPLOAD_ARCHIVE_PURGE_ENABLED=True,
        UPLOAD_ARCHIVE_PURGE_RETENTION_DAYS=90,
        UPLOAD_ARCHIVE_PURGE_BATCH_SIZE=50,
    )

    assert config.UPLOAD_ARCHIVE_PURGE_ENABLED is True
    assert config.UPLOAD_ARCHIVE_PURGE_RETENTION_DAYS == 90
    assert config.UPLOAD_ARCHIVE_PURGE_BATCH_SIZE == 50


@pytest.mark.unit
@pytest.mark.parametrize("batch_size", [0, -1, 501])
def test_archive_purge_rejects_invalid_batch_size(
    batch_size: int,
) -> None:
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            UPLOAD_ARCHIVE_PURGE_BATCH_SIZE=batch_size,
        )


@pytest.mark.unit
@pytest.mark.parametrize("retention_days", [0, -1])
def test_archive_purge_rejects_invalid_retention_days(
    retention_days: int,
) -> None:
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            UPLOAD_ARCHIVE_PURGE_RETENTION_DAYS=retention_days,
        )
