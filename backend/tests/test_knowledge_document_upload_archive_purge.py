from datetime import UTC, datetime, timedelta
from types import MappingProxyType, SimpleNamespace
from uuid import uuid4

import pytest

from app.models.knowledge_upload import (
    KnowledgeDocumentUploadOperation,
    KnowledgeDocumentUploadOperationStatus,
)
from app.models.knowledge_upload_archive import (
    KnowledgeDocumentUploadArchiveBatch,
    KnowledgeDocumentUploadArchiveBatchStatus,
    KnowledgeDocumentUploadArchiveItem,
)
from app.services.knowledge_document_upload_archive_batch import (
    build_archive_storage_key,
)
from app.services.knowledge_document_upload_archive_format import (
    ARCHIVE_FORMAT_VERSION,
    build_upload_operation_snapshot,
    calculate_snapshot_sha256,
    serialize_archive_batch,
)
from app.services.knowledge_document_upload_archive_purge import (
    MAX_UPLOAD_ARCHIVE_PURGE_BATCH_SIZE,
    UploadArchivePurgeConfig,
    UploadArchivePurgeOutcome,
    UploadArchivePurgeResult,
    _batch_snapshot_set_is_consistent,
    _is_eligible_terminal_source_operation,
    _PurgeCandidateContext,
    _PurgeCandidateLoadResult,
    _source_operation_has_active_lease_or_retry,
    _valid_batch_metadata,
    purge_verified_upload_archive_batch,
)


def test_archive_purge_is_disabled_by_default() -> None:
    config = UploadArchivePurgeConfig()

    assert config.enabled is False
    assert config.retention_days is None
    assert config.batch_size == 100


def test_enabled_purge_requires_explicit_retention() -> None:
    with pytest.raises(ValueError, match="retention_days"):
        UploadArchivePurgeConfig(enabled=True)


def test_purge_accepts_explicit_policy() -> None:
    config = UploadArchivePurgeConfig(
        enabled=True,
        retention_days=90,
        batch_size=50,
    )

    assert config.enabled is True
    assert config.retention_days == 90
    assert config.batch_size == 50


@pytest.mark.parametrize("retention_days", [0, -1, True])
def test_invalid_retention_period_is_rejected(retention_days) -> None:
    with pytest.raises(ValueError, match="retention_days"):
        UploadArchivePurgeConfig(
            enabled=True,
            retention_days=retention_days,
        )


@pytest.mark.parametrize(
    "batch_size",
    [0, -1, True, MAX_UPLOAD_ARCHIVE_PURGE_BATCH_SIZE + 1],
)
def test_invalid_batch_size_is_rejected(batch_size) -> None:
    with pytest.raises(ValueError, match="batch_size"):
        UploadArchivePurgeConfig(batch_size=batch_size)


def test_valid_batch_metadata_enforces_max_archive_bytes() -> None:
    batch_id = uuid4()
    batch = KnowledgeDocumentUploadArchiveBatch(
        id=batch_id,
        status=KnowledgeDocumentUploadArchiveBatchStatus.VERIFIED.value,
        archive_key=build_archive_storage_key(batch_id),
        format_version=ARCHIVE_FORMAT_VERSION,
        item_count=1,
        completed_item_count=0,
        cleaned_item_count=1,
        archive_size_bytes=2048,
        records_sha256="a" * 64,
        manifest_sha256="b" * 64,
        archive_sha256="c" * 64,
        verified_at=datetime(2026, 12, 1, tzinfo=UTC),
    )
    assert _valid_batch_metadata(batch, max_archive_bytes=2048) is True
    assert _valid_batch_metadata(batch, max_archive_bytes=2047) is False


def test_purge_candidate_load_result_invariant() -> None:
    batch_id = uuid4()
    failure = UploadArchivePurgeResult(
        outcome=UploadArchivePurgeOutcome.BATCH_NOT_FOUND,
        batch_id=batch_id,
    )
    assert _PurgeCandidateLoadResult(failure=failure).failure == failure

    with pytest.raises(ValueError, match="Exactly one of context or failure"):
        _PurgeCandidateLoadResult()

    dummy_ctx = _PurgeCandidateContext(
        batch=None,  # type: ignore[arg-type]
        items=(),
        operations=(),
        operation_ids=(),
        cutoff_at=datetime(2026, 12, 1, tzinfo=UTC),
        evaluated_at=datetime(2026, 12, 8, tzinfo=UTC),
    )
    with pytest.raises(ValueError, match="Exactly one of context or failure"):
        _PurgeCandidateLoadResult(context=dummy_ctx, failure=failure)


def _make_operation(
    *,
    status: str = KnowledgeDocumentUploadOperationStatus.CLEANED.value,
    actor_user_id=None,
) -> KnowledgeDocumentUploadOperation:
    now = datetime(2026, 12, 1, 10, 0, 0, tzinfo=UTC)
    op_id = uuid4()
    is_completed = status == KnowledgeDocumentUploadOperationStatus.COMPLETED.value
    return KnowledgeDocumentUploadOperation(
        id=op_id,
        workspace_id=uuid4(),
        knowledge_base_id=uuid4(),
        actor_user_id=actor_user_id,
        document_id=uuid4() if is_completed else None,
        version_id=uuid4() if is_completed else None,
        storage_key=f"knowledge-documents/{op_id.hex}",
        original_filename="test.pdf",
        mime_type="application/pdf",
        size_bytes=512,
        source_file_sha256="a" * 64 if is_completed else None,
        status=status,
        attempt_count=1,
        completed_at=now if is_completed else None,
        cleaned_at=now
        if status == KnowledgeDocumentUploadOperationStatus.CLEANED.value
        else None,
        created_at=now - timedelta(minutes=5),
        updated_at=now,
    )


def test_source_operation_terminal_and_lease_rules() -> None:
    completed = _make_operation(
        status=KnowledgeDocumentUploadOperationStatus.COMPLETED.value
    )
    cleaned = _make_operation(
        status=KnowledgeDocumentUploadOperationStatus.CLEANED.value
    )
    assert _is_eligible_terminal_source_operation(completed) is True
    assert _is_eligible_terminal_source_operation(cleaned) is True
    assert _source_operation_has_active_lease_or_retry(cleaned) is False

    for non_terminal in (
        KnowledgeDocumentUploadOperationStatus.PREPARED.value,
        KnowledgeDocumentUploadOperationStatus.STORED.value,
        KnowledgeDocumentUploadOperationStatus.CLEANUP_PENDING.value,
        KnowledgeDocumentUploadOperationStatus.MANUAL_REVIEW.value,
    ):
        op = _make_operation(status=non_terminal)
        assert _is_eligible_terminal_source_operation(op) is False

    leased = _make_operation()
    leased.recovery_lease_token = uuid4()
    leased.recovery_lease_expires_at = datetime(2026, 12, 8, tzinfo=UTC)
    assert _source_operation_has_active_lease_or_retry(leased) is True
    assert _is_eligible_terminal_source_operation(leased) is False

    retried = _make_operation()
    retried.next_attempt_at = datetime(2026, 12, 8, tzinfo=UTC)
    assert _source_operation_has_active_lease_or_retry(retried) is True
    assert _is_eligible_terminal_source_operation(retried) is False


def test_batch_snapshot_consistency_allows_cleared_actor_user_id() -> None:
    original_actor = uuid4()
    op = _make_operation(actor_user_id=original_actor)
    snap = build_upload_operation_snapshot(op)
    batch_id = uuid4()
    serialized = serialize_archive_batch(archive_batch_id=batch_id, snapshots=[snap])
    batch = KnowledgeDocumentUploadArchiveBatch(
        id=batch_id,
        status=KnowledgeDocumentUploadArchiveBatchStatus.VERIFIED.value,
        archive_key=build_archive_storage_key(batch_id),
        format_version=ARCHIVE_FORMAT_VERSION,
        item_count=1,
        completed_item_count=0,
        cleaned_item_count=1,
        archive_size_bytes=serialized.archive_size_bytes,
        records_sha256=serialized.records_sha256,
        manifest_sha256=serialized.manifest_sha256,
        archive_sha256=serialized.archive_sha256,
        verified_at=datetime(2026, 12, 1, tzinfo=UTC),
    )
    item = KnowledgeDocumentUploadArchiveItem(
        id=uuid4(),
        batch_id=batch_id,
        operation_id=op.id,
        snapshot_sha256=calculate_snapshot_sha256(snap),
        snapshot=snap,
    )

    op.actor_user_id = None
    assert (
        _batch_snapshot_set_is_consistent(
            batch=batch,
            items=[item],
            operations_by_id={op.id: op},
        )
        is True
    )
    assert isinstance(MappingProxyType(snap), MappingProxyType)


@pytest.mark.asyncio
async def test_purge_disabled_returns_disabled_without_touching_deps() -> None:
    batch_id = uuid4()
    res = await purge_verified_upload_archive_batch(
        session_factory=SimpleNamespace(),  # type: ignore[arg-type]
        storage=SimpleNamespace(),  # type: ignore[arg-type]
        batch_id=batch_id,
        config=UploadArchivePurgeConfig(enabled=False),
    )
    assert res.outcome == UploadArchivePurgeOutcome.DISABLED
    assert res.batch_id == batch_id
    assert res.purged_count == 0
