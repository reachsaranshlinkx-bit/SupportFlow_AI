"""Schema validation tests for knowledge upload archive models."""

from sqlalchemy import CheckConstraint, DateTime, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID

from app.db.base import Base
from app.models import (
    KnowledgeDocumentUploadArchiveBatch,
    KnowledgeDocumentUploadArchiveEvent,
    KnowledgeDocumentUploadArchiveItem,
)
from app.models.knowledge_upload_archive import (
    KnowledgeDocumentUploadArchiveBatchStatus,
    KnowledgeDocumentUploadArchiveEventType,
)

BATCH_TABLE = KnowledgeDocumentUploadArchiveBatch.__table__
ITEM_TABLE = KnowledgeDocumentUploadArchiveItem.__table__
EVENT_TABLE = KnowledgeDocumentUploadArchiveEvent.__table__

EXPECTED_ARCHIVE_TABLES = {
    "knowledge_document_upload_archive_batches",
    "knowledge_document_upload_archive_items",
    "knowledge_document_upload_archive_events",
}


def _check_names(table) -> set[str]:
    """Return the names of all check constraints on a table."""
    return {
        constraint.name
        for constraint in table.constraints
        if isinstance(constraint, CheckConstraint)
    }


def _has_unique_columns(table, expected: set[str]) -> bool:
    """Check whether a table has a unique constraint on the given columns."""
    return any(
        isinstance(constraint, UniqueConstraint)
        and {column.name for column in constraint.columns} == expected
        for constraint in table.constraints
    )


def test_archive_models_are_registered() -> None:
    """All archive models must be registered in SQLAlchemy metadata."""
    missing = EXPECTED_ARCHIVE_TABLES - set(Base.metadata.tables)

    assert not missing, f"Missing archive tables: {sorted(missing)}"


def test_archive_models_are_sqlalchemy_models() -> None:
    """All archive model classes must expose SQLAlchemy table metadata."""
    models = (
        KnowledgeDocumentUploadArchiveBatch,
        KnowledgeDocumentUploadArchiveItem,
        KnowledgeDocumentUploadArchiveEvent,
    )

    for model in models:
        assert hasattr(model, "__table__")
        assert set(model.__table__.primary_key.columns.keys()) == {"id"}
        assert isinstance(model.__table__.c.id.type, UUID)


def test_batch_has_expected_required_columns() -> None:
    """Batch metadata must contain required archive tracking fields."""
    required = {
        "id",
        "status",
        "archive_key",
        "format_version",
        "item_count",
        "completed_item_count",
        "cleaned_item_count",
        "attempt_count",
        "verification_attempt_count",
        "created_at",
        "updated_at",
    }

    assert required.issubset(BATCH_TABLE.columns.keys())

    for column in ("status", "archive_key", "format_version", "item_count"):
        assert BATCH_TABLE.c[column].nullable is False


def test_batch_has_expected_status_values() -> None:
    """Batch lifecycle states must remain explicit and stable."""
    assert {status.value for status in KnowledgeDocumentUploadArchiveBatchStatus} == {
        "prepared",
        "archive_written",
        "verified",
        "purged",
        "manual_review",
    }


def test_batch_has_required_integrity_constraints() -> None:
    """Batch table must enforce status, checksum and counter integrity."""
    names = _check_names(BATCH_TABLE)

    expected_suffixes = {
        "status_valid",
        "archive_key_not_empty",
        "format_version_positive",
        "item_count_non_negative",
        "status_counts_non_negative",
        "attempt_count_non_negative",
        "verification_attempt_count_non_negative",
        "records_sha256_format",
        "manifest_sha256_format",
        "archive_sha256_format",
        "verified_archive_has_verification_data",
        "purged_batch_requires_verification",
        "archive_lease_pair",
        "manual_review_has_no_retry",
    }

    for suffix in expected_suffixes:
        assert any(name.endswith(suffix) for name in names), (
            f"Missing batch check constraint: {suffix}"
        )


def test_batch_has_nullable_archive_lease_columns_and_claim_index() -> None:
    """Batch table must expose nullable lease/retry columns and a claiming index."""
    assert "archive_lease_token" in BATCH_TABLE.columns
    assert "archive_lease_expires_at" in BATCH_TABLE.columns
    assert "next_attempt_at" in BATCH_TABLE.columns

    token_col = BATCH_TABLE.c.archive_lease_token
    expires_col = BATCH_TABLE.c.archive_lease_expires_at
    next_attempt_col = BATCH_TABLE.c.next_attempt_at

    assert token_col.nullable is True
    assert isinstance(token_col.type, UUID)
    assert expires_col.nullable is True
    assert isinstance(expires_col.type, DateTime)
    assert expires_col.type.timezone is True
    assert next_attempt_col.nullable is True
    assert isinstance(next_attempt_col.type, DateTime)
    assert next_attempt_col.type.timezone is True

    claim_index = next(
        (
            idx
            for idx in BATCH_TABLE.indexes
            if idx.name == "ix_kdoc_upload_archive_batches_claim"
        ),
        None,
    )
    assert claim_index is not None
    assert [col.name for col in claim_index.columns] == [
        "status",
        "archive_lease_expires_at",
        "next_attempt_at",
        "created_at",
    ]
    assert "where" in claim_index.dialect_options["postgresql"]
    assert claim_index.dialect_options["postgresql"]["where"] is not None


def test_batch_archive_key_is_unique() -> None:
    """An archive key must identify only one archive batch."""
    assert _has_unique_columns(BATCH_TABLE, {"archive_key"})


def test_item_snapshot_uses_postgresql_jsonb() -> None:
    """Archive item snapshots must use JSONB."""
    assert isinstance(ITEM_TABLE.c.snapshot.type, JSONB)
    assert ITEM_TABLE.c.snapshot.nullable is False
    assert ITEM_TABLE.c.snapshot_sha256.nullable is False


def test_item_operation_id_is_unique() -> None:
    """An operation must not be staged in multiple archive batches."""
    assert _has_unique_columns(ITEM_TABLE, {"operation_id"})


def test_item_batch_foreign_key_restricts_deletion() -> None:
    """A batch cannot be deleted while staging items reference it."""
    foreign_keys = list(ITEM_TABLE.foreign_keys)

    batch_fk = next(fk for fk in foreign_keys if fk.parent.name == "batch_id")

    assert batch_fk.target_fullname == ("knowledge_document_upload_archive_batches.id")
    assert batch_fk.ondelete == "RESTRICT"


def test_item_does_not_reference_source_operation() -> None:
    """The original upload operation must not be a required FK dependency."""
    targets = {fk.target_fullname for fk in ITEM_TABLE.foreign_keys}

    assert "knowledge_document_upload_operations.id" not in targets


def test_event_uses_jsonb_details() -> None:
    """Optional event details must use PostgreSQL JSONB."""
    assert isinstance(EVENT_TABLE.c.details.type, JSONB)
    assert EVENT_TABLE.c.details.nullable is True


def test_event_has_expected_types() -> None:
    """Supported archive audit event names must remain explicit."""
    assert {event.value for event in KnowledgeDocumentUploadArchiveEventType} == {
        "batch_prepared",
        "archive_written",
        "archive_verified",
        "purge_started",
        "restore_completed",
        "purge_completed",
        "manual_review_required",
        "batch_failed",
    }


def test_event_table_has_required_integrity_constraints() -> None:
    """Event table must validate event types and details."""
    names = _check_names(EVENT_TABLE)

    assert any(name.endswith("event_type_valid") for name in names)
    assert any(name.endswith("details_must_be_object") for name in names)


def test_event_does_not_reference_source_operation() -> None:
    """Audit events must survive original operation deletion."""
    targets = {fk.target_fullname for fk in EVENT_TABLE.foreign_keys}

    assert "knowledge_document_upload_operations.id" not in targets


def test_event_uses_creation_timestamp_without_updated_at() -> None:
    """Audit events must not have a mutable updated_at timestamp."""
    assert "created_at" in EVENT_TABLE.columns
    assert "updated_at" not in EVENT_TABLE.columns

    assert isinstance(EVENT_TABLE.c.created_at.type, DateTime)
    assert EVENT_TABLE.c.created_at.type.timezone is True


def test_archive_tables_have_expected_timestamps() -> None:
    """Batch and snapshot creation timestamps must be timezone-aware."""
    for table in (BATCH_TABLE, ITEM_TABLE, EVENT_TABLE):
        assert isinstance(table.c.created_at.type, DateTime)
        assert table.c.created_at.type.timezone is True
