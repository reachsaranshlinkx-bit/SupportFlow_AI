"""PostgreSQL integration tests for the manual-review archive inspection CLI."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.cli import inspect_knowledge_upload_archives as cli
from app.models.knowledge_upload_archive import (
    KnowledgeDocumentUploadArchiveBatch,
    KnowledgeDocumentUploadArchiveBatchStatus,
    KnowledgeDocumentUploadArchiveEvent,
    KnowledgeDocumentUploadArchiveEventType,
)

pytestmark = pytest.mark.integration

FIXED_NOW = datetime(2026, 12, 6, 10, 0, 0, tzinfo=UTC)


@pytest.mark.asyncio
async def test_inspect_cli_lists_filters_orders_redacts_and_leaves_db_unchanged(
    test_engine: AsyncEngine,
    capsys: pytest.CaptureFixture[str],
) -> None:
    connection = await test_engine.connect()
    outer_transaction = await connection.begin()

    session_factory = async_sessionmaker(
        bind=connection,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
        join_transaction_mode="create_savepoint",
    )

    try:
        writer_batch_id = uuid4()
        verifier_batch_id = uuid4()
        unknown_stage_batch_id = uuid4()
        prepared_batch_id = uuid4()

        writer_lease_token = uuid4()
        verifier_lease_token = uuid4()

        writer_key = f"knowledge-upload-archives/{writer_batch_id.hex}"
        verifier_key = f"knowledge-upload-archives/{verifier_batch_id.hex}"
        unknown_key = f"knowledge-upload-archives/{unknown_stage_batch_id.hex}"
        prepared_key = f"knowledge-upload-archives/{prepared_batch_id.hex}"

        async with session_factory() as session, session.begin():
            session.add_all(
                [
                    KnowledgeDocumentUploadArchiveBatch(
                        id=writer_batch_id,
                        status=KnowledgeDocumentUploadArchiveBatchStatus.MANUAL_REVIEW.value,
                        archive_key=writer_key,
                        format_version=1,
                        item_count=2,
                        completed_item_count=1,
                        cleaned_item_count=1,
                        attempt_count=5,
                        verification_attempt_count=0,
                        last_error_code="WriterLeaseExpiredMaxAttempts",
                        reason="scheduled_retention",
                        archive_lease_token=writer_lease_token,
                        archive_lease_expires_at=FIXED_NOW - timedelta(minutes=10),
                        created_at=FIXED_NOW - timedelta(minutes=30),
                        updated_at=FIXED_NOW - timedelta(minutes=5),
                    ),
                    KnowledgeDocumentUploadArchiveBatch(
                        id=verifier_batch_id,
                        status=KnowledgeDocumentUploadArchiveBatchStatus.MANUAL_REVIEW.value,
                        archive_key=verifier_key,
                        format_version=1,
                        item_count=1,
                        completed_item_count=0,
                        cleaned_item_count=1,
                        archive_size_bytes=512,
                        records_sha256="a" * 64,
                        manifest_sha256="b" * 64,
                        archive_sha256="c" * 64,
                        attempt_count=1,
                        verification_attempt_count=5,
                        last_error_code="VerifierLeaseExpiredMaxAttempts",
                        archive_lease_token=verifier_lease_token,
                        archive_lease_expires_at=FIXED_NOW - timedelta(minutes=2),
                        created_at=FIXED_NOW - timedelta(minutes=20),
                        updated_at=FIXED_NOW - timedelta(minutes=1),
                    ),
                    KnowledgeDocumentUploadArchiveBatch(
                        id=unknown_stage_batch_id,
                        status=KnowledgeDocumentUploadArchiveBatchStatus.MANUAL_REVIEW.value,
                        archive_key=unknown_key,
                        format_version=1,
                        item_count=1,
                        completed_item_count=1,
                        cleaned_item_count=0,
                        last_error_code="LegacyError",
                        created_at=FIXED_NOW - timedelta(minutes=40),
                        updated_at=FIXED_NOW - timedelta(minutes=10),
                    ),
                    KnowledgeDocumentUploadArchiveBatch(
                        id=prepared_batch_id,
                        status=KnowledgeDocumentUploadArchiveBatchStatus.PREPARED.value,
                        archive_key=prepared_key,
                        format_version=1,
                        item_count=1,
                        completed_item_count=1,
                        cleaned_item_count=0,
                        created_at=FIXED_NOW,
                        updated_at=FIXED_NOW,
                    ),
                ]
            )
            await session.flush()

            session.add_all(
                [
                    KnowledgeDocumentUploadArchiveEvent(
                        batch_id=writer_batch_id,
                        event_type=KnowledgeDocumentUploadArchiveEventType.BATCH_PREPARED.value,
                        details={"archive_key": writer_key, "item_count": 2},
                        created_at=FIXED_NOW - timedelta(minutes=29),
                    ),
                    KnowledgeDocumentUploadArchiveEvent(
                        batch_id=writer_batch_id,
                        event_type=KnowledgeDocumentUploadArchiveEventType.MANUAL_REVIEW_REQUIRED.value,
                        details={
                            "archive_key": writer_key,
                            "lease_token": str(writer_lease_token),
                            "credentials": "SENTINEL_CREDENTIAL",
                            "snapshot": {"content": "SENTINEL_SNAPSHOT"},
                            "stage": "writer",
                            "attempt_count": 5,
                            "max_attempts": 5,
                            "completed_item_count": {"nested": "SENTINEL_NESTED_IN_DB"},
                            "cleaned_item_count": -1,
                            "recovered_existing": False,
                            "error_code": "WriterLeaseExpiredMaxAttempts",
                            "recovery_reason": "writer_lease_expired_after_max_attempts",
                            "arbitrary_secret_blob": "SENTINEL_UNFILTERED_BLOB",
                        },
                        created_at=FIXED_NOW - timedelta(minutes=5),
                    ),
                    KnowledgeDocumentUploadArchiveEvent(
                        batch_id=verifier_batch_id,
                        event_type=KnowledgeDocumentUploadArchiveEventType.MANUAL_REVIEW_REQUIRED.value,
                        details={
                            "archive_key": verifier_key,
                            "stage": "verifier",
                            "verification_attempt_count": 5,
                            "max_attempts": 5,
                            "error_code": "VerifierLeaseExpiredMaxAttempts",
                            "recovery_reason": "verifier_lease_expired_after_max_attempts",
                        },
                        created_at=FIXED_NOW - timedelta(minutes=1),
                    ),
                ]
            )
            await session.flush()

        seeded_batch_ids = [
            writer_batch_id,
            verifier_batch_id,
            unknown_stage_batch_id,
            prepared_batch_id,
        ]
        async with session_factory() as session:
            before_batches = int(
                (
                    await session.scalar(
                        select(func.count()).select_from(
                            KnowledgeDocumentUploadArchiveBatch
                        )
                    )
                )
                or 0
            )
            before_events = int(
                (
                    await session.scalar(
                        select(func.count()).select_from(
                            KnowledgeDocumentUploadArchiveEvent
                        )
                    )
                )
                or 0
            )
            before_batch_rows = list(
                (
                    await session.execute(
                        select(
                            KnowledgeDocumentUploadArchiveBatch.id,
                            KnowledgeDocumentUploadArchiveBatch.status,
                            KnowledgeDocumentUploadArchiveBatch.attempt_count,
                            KnowledgeDocumentUploadArchiveBatch.verification_attempt_count,
                            KnowledgeDocumentUploadArchiveBatch.archive_size_bytes,
                            KnowledgeDocumentUploadArchiveBatch.records_sha256,
                            KnowledgeDocumentUploadArchiveBatch.manifest_sha256,
                            KnowledgeDocumentUploadArchiveBatch.archive_sha256,
                            KnowledgeDocumentUploadArchiveBatch.updated_at,
                        )
                        .where(
                            KnowledgeDocumentUploadArchiveBatch.id.in_(seeded_batch_ids)
                        )
                        .order_by(KnowledgeDocumentUploadArchiveBatch.id.asc())
                    )
                ).all()
            )
            before_event_rows = list(
                (
                    await session.execute(
                        select(
                            KnowledgeDocumentUploadArchiveEvent.id,
                            KnowledgeDocumentUploadArchiveEvent.batch_id,
                            KnowledgeDocumentUploadArchiveEvent.event_type,
                            KnowledgeDocumentUploadArchiveEvent.details,
                            KnowledgeDocumentUploadArchiveEvent.created_at,
                        )
                        .where(
                            KnowledgeDocumentUploadArchiveEvent.batch_id.in_(
                                seeded_batch_ids
                            )
                        )
                        .order_by(KnowledgeDocumentUploadArchiveEvent.id.asc())
                    )
                ).all()
            )

        # 1. List all manual_review batches.
        list_payload = await cli.inspect_manual_review_archive_batches(
            session_factory=session_factory,
            limit=50,
        )
        returned_ids = {b["batch_id"] for b in list_payload["batches"]}
        assert str(writer_batch_id) in returned_ids
        assert str(verifier_batch_id) in returned_ids
        assert str(unknown_stage_batch_id) in returned_ids
        assert str(prepared_batch_id) not in returned_ids

        # 2. Inspect one writer batch by UUID and verify chronological events & redaction.
        writer_payload = await cli.inspect_manual_review_archive_batches(
            session_factory=session_factory,
            limit=50,
            batch_id=writer_batch_id,
        )
        assert writer_payload["count"] == 1
        w_entry = writer_payload["batches"][0]
        assert "archive_lease_expires_at" not in w_entry
        assert w_entry["stage"] == "writer"
        assert w_entry["recovery_reason"] == "writer_lease_expired_after_max_attempts"
        assert [e["event_type"] for e in w_entry["events"]] == [
            "batch_prepared",
            "manual_review_required",
        ]
        mr_details = w_entry["events"][1]["details"]
        assert mr_details == {
            "attempt_count": 5,
            "error_code": "WriterLeaseExpiredMaxAttempts",
            "max_attempts": 5,
            "recovered_existing": False,
            "recovery_reason": "writer_lease_expired_after_max_attempts",
            "stage": "writer",
        }
        rendered_writer = json.dumps(writer_payload)
        assert writer_key not in rendered_writer
        assert str(writer_lease_token) not in rendered_writer
        assert "SENTINEL_UNFILTERED_BLOB" not in rendered_writer
        assert "SENTINEL_CREDENTIAL" not in rendered_writer
        assert "SENTINEL_SNAPSHOT" not in rendered_writer
        assert "SENTINEL_NESTED_IN_DB" not in rendered_writer

        # 2b. Verify requested limit is respected.
        limited_payload = await cli.inspect_manual_review_archive_batches(
            session_factory=session_factory,
            limit=1,
        )
        assert limited_payload["count"] == 1
        assert len(limited_payload["batches"]) == 1

        # 3. Inspect verifier batch and unknown-stage batch.
        verifier_payload = await cli.inspect_manual_review_archive_batches(
            session_factory=session_factory,
            batch_id=verifier_batch_id,
        )
        assert verifier_payload["batches"][0]["stage"] == "verifier"

        unknown_payload = await cli.inspect_manual_review_archive_batches(
            session_factory=session_factory,
            batch_id=unknown_stage_batch_id,
        )
        assert unknown_payload["batches"][0]["stage"] is None

        # 4. Non-manual-review batch must not be returned.
        non_mr_payload = await cli.inspect_manual_review_archive_batches(
            session_factory=session_factory,
            batch_id=prepared_batch_id,
        )
        assert non_mr_payload["count"] == 0
        assert non_mr_payload["batches"] == []

        # 5. Missing UUID returns empty result cleanly.
        missing_payload = await cli.inspect_manual_review_archive_batches(
            session_factory=session_factory,
            batch_id=uuid4(),
        )
        assert missing_payload["count"] == 0
        assert missing_payload["batches"] == []

        # 6. Database contents remain completely unchanged.
        async with session_factory() as session:
            after_batches = int(
                (
                    await session.scalar(
                        select(func.count()).select_from(
                            KnowledgeDocumentUploadArchiveBatch
                        )
                    )
                )
                or 0
            )
            after_events = int(
                (
                    await session.scalar(
                        select(func.count()).select_from(
                            KnowledgeDocumentUploadArchiveEvent
                        )
                    )
                )
                or 0
            )
            after_batch_rows = list(
                (
                    await session.execute(
                        select(
                            KnowledgeDocumentUploadArchiveBatch.id,
                            KnowledgeDocumentUploadArchiveBatch.status,
                            KnowledgeDocumentUploadArchiveBatch.attempt_count,
                            KnowledgeDocumentUploadArchiveBatch.verification_attempt_count,
                            KnowledgeDocumentUploadArchiveBatch.archive_size_bytes,
                            KnowledgeDocumentUploadArchiveBatch.records_sha256,
                            KnowledgeDocumentUploadArchiveBatch.manifest_sha256,
                            KnowledgeDocumentUploadArchiveBatch.archive_sha256,
                            KnowledgeDocumentUploadArchiveBatch.updated_at,
                        )
                        .where(
                            KnowledgeDocumentUploadArchiveBatch.id.in_(seeded_batch_ids)
                        )
                        .order_by(KnowledgeDocumentUploadArchiveBatch.id.asc())
                    )
                ).all()
            )
            after_event_rows = list(
                (
                    await session.execute(
                        select(
                            KnowledgeDocumentUploadArchiveEvent.id,
                            KnowledgeDocumentUploadArchiveEvent.batch_id,
                            KnowledgeDocumentUploadArchiveEvent.event_type,
                            KnowledgeDocumentUploadArchiveEvent.details,
                            KnowledgeDocumentUploadArchiveEvent.created_at,
                        )
                        .where(
                            KnowledgeDocumentUploadArchiveEvent.batch_id.in_(
                                seeded_batch_ids
                            )
                        )
                        .order_by(KnowledgeDocumentUploadArchiveEvent.id.asc())
                    )
                ).all()
            )
        assert after_batches == before_batches
        assert after_events == before_events
        assert after_batch_rows == before_batch_rows
        assert after_event_rows == before_event_rows
    finally:
        await outer_transaction.rollback()
        await connection.close()
