import pytest

from app.services.knowledge_document_upload_archive import (
    UploadArchiveSelectionConfig,
)


def test_archive_selection_is_disabled_by_default() -> None:
    config = UploadArchiveSelectionConfig()

    assert config.enabled is False
    assert config.retention_days is None
    assert config.batch_size == 100


def test_enabled_archive_requires_explicit_retention() -> None:
    with pytest.raises(ValueError, match="retention_days"):
        UploadArchiveSelectionConfig(enabled=True)


def test_archive_selection_accepts_explicit_policy() -> None:
    config = UploadArchiveSelectionConfig(
        enabled=True,
        retention_days=30,
        batch_size=50,
    )

    assert config.enabled is True
    assert config.retention_days == 30
    assert config.batch_size == 50


@pytest.mark.parametrize("retention_days", [0, -1, True])
def test_invalid_retention_period_is_rejected(retention_days) -> None:
    with pytest.raises(ValueError, match="retention_days"):
        UploadArchiveSelectionConfig(
            enabled=True,
            retention_days=retention_days,
        )


@pytest.mark.parametrize("batch_size", [0, -1, True, 501])
def test_invalid_batch_size_is_rejected(batch_size) -> None:
    with pytest.raises(ValueError, match="batch_size"):
        UploadArchiveSelectionConfig(batch_size=batch_size)
