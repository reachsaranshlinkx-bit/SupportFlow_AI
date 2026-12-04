"""PostgreSQL integration tests for durable upload recovery worker."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.models.knowledge import (
    KnowledgeBase,
    KnowledgeDocument,
    KnowledgeDocumentStatus,
    KnowledgeDocumentVersion,
    KnowledgeProcessingStatus,
    KnowledgeSourceType,
)
from app.models.knowledge_upload import (
    KnowledgeDocumentUploadOperation,
    KnowledgeDocumentUploadOperationStatus,
)
from app.models.workspace import Workspace
from app.schemas.knowledge import KnowledgeDocumentUploadForm
from app.services.knowledge_document_upload import create_uploaded_knowledge_document
from app.services.knowledge_document_upload_recovery import (
    REFERENCED_ERROR_CODE,
    RecoveryPreviewAction,
    RequeueManualReviewOutcome,
    UploadRecoveryConfig,
    UploadRecoveryOutcome,
    inspect_manual_review_operations,
    preview_upload_recovery_batch,
    requeue_manual_review_operation,
    run_upload_recovery_batch,
)
from app.services.storage import LocalStorage
from app.services.storage.exceptions import StorageOperationError

pytestmark = pytest.mark.integration


def _test_config(
    *,
    batch_size: int = 10,
    lease_seconds: float = 60,
    prepared_grace_seconds: int = 300,
    stored_grace_seconds: int = 300,
    max_attempts: int = 3,
    base_backoff_seconds: int = 15,
    max_backoff_seconds: int = 120,
    heartbeat_interval_seconds: float | None = None,
) -> UploadRecoveryConfig:
    return UploadRecoveryConfig(
        batch_size=batch_size,
        lease_seconds=lease_seconds,
        prepared_grace_seconds=prepared_grace_seconds,
        stored_grace_seconds=stored_grace_seconds,
        max_attempts=max_attempts,
        base_backoff_seconds=base_backoff_seconds,
        max_backoff_seconds=max_backoff_seconds,
        heartbeat_interval_seconds=heartbeat_interval_seconds,
    )


async def _seed_workspace_and_kb(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    suffix: str,
) -> tuple[UUID, UUID]:
    async with session_factory() as session:
        ws = Workspace(
            name=f"Recovery Test Workspace {suffix}",
            slug=f"recovery-ws-{suffix}",
        )
        session.add(ws)
        await session.flush()

        kb = KnowledgeBase(
            workspace_id=ws.id,
            name=f"Recovery Test KB {suffix}",
            slug=f"recovery-kb-{suffix}",
        )
        session.add(kb)
        await session.commit()
        return ws.id, kb.id


async def _cleanup_workspace(
    session_factory: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
) -> None:
    async with session_factory() as session:
        await session.execute(
            delete(KnowledgeDocumentUploadOperation).where(
                KnowledgeDocumentUploadOperation.workspace_id == workspace_id
            )
        )
        await session.execute(delete(Workspace).where(Workspace.id == workspace_id))
        await session.commit()


async def _put_dummy_file(storage: LocalStorage, *, key: str, body: bytes) -> str:
    async def _chunks():
        yield body

    stored = await storage.put(
        _chunks(),
        namespace="knowledge-documents",
        storage_key=key,
    )
    return stored.sha256


@pytest.mark.asyncio
async def test_postgres_skip_locked_skips_row_locked_by_another_worker(
    test_engine: AsyncEngine,
    tmp_path,
) -> None:
    """Verify FOR UPDATE SKIP LOCKED skips locked rows and claims unlocked ones."""

    session_factory = async_sessionmaker(bind=test_engine, expire_on_commit=False)
    suffix = uuid4().hex[:12]
    workspace_id, kb_id = await _seed_workspace_and_kb(session_factory, suffix=suffix)
    storage = LocalStorage(root=tmp_path / "private-documents")

    op1_id = uuid4()
    op2_id = uuid4()
    key1 = f"knowledge-documents/{op1_id.hex}"
    key2 = f"knowledge-documents/{op2_id.hex}"
    body = b"%PDF-1.4\nRecovery SKIP LOCKED\n"
    sha1 = await _put_dummy_file(storage, key=key1, body=body)
    sha2 = await _put_dummy_file(storage, key=key2, body=body)

    try:
        async with session_factory() as session:
            session.add_all(
                [
                    KnowledgeDocumentUploadOperation(
                        id=op1_id,
                        workspace_id=workspace_id,
                        knowledge_base_id=kb_id,
                        storage_key=key1,
                        original_filename="locked.pdf",
                        mime_type="application/pdf",
                        size_bytes=len(body),
                        source_file_sha256=sha1,
                        status=KnowledgeDocumentUploadOperationStatus.CLEANUP_PENDING,
                    ),
                    KnowledgeDocumentUploadOperation(
                        id=op2_id,
                        workspace_id=workspace_id,
                        knowledge_base_id=kb_id,
                        storage_key=key2,
                        original_filename="unlocked.pdf",
                        mime_type="application/pdf",
                        size_bytes=len(body),
                        source_file_sha256=sha2,
                        status=KnowledgeDocumentUploadOperationStatus.CLEANUP_PENDING,
                    ),
                ]
            )
            await session.commit()

        # Worker 1 holds a PostgreSQL row lock on op1 without committing yet.
        async with session_factory() as lock_session:
            locked_op = await lock_session.scalar(
                select(KnowledgeDocumentUploadOperation)
                .where(KnowledgeDocumentUploadOperation.id == op1_id)
                .with_for_update()
            )
            assert locked_op is not None

            # Worker 2 runs concurrently; SKIP LOCKED must skip op1 and clean op2.
            res = await run_upload_recovery_batch(
                session_factory=session_factory,
                storage=storage,
                config=_test_config(batch_size=10),
            )
            assert res.claimed_count == 1
            assert res.cleaned_deleted_count == 1
            assert res.outcomes[0].operation_id == op2_id

            await lock_session.rollback()

        assert await storage.exists(key1)
        assert not await storage.exists(key2)
    finally:
        await _cleanup_workspace(session_factory, workspace_id)


@pytest.mark.asyncio
async def test_postgres_concurrent_workers_claim_disjoint_batches(
    test_engine: AsyncEngine,
    tmp_path,
) -> None:
    """Verify two concurrent PostgreSQL workers partition operations cleanly."""

    session_factory = async_sessionmaker(bind=test_engine, expire_on_commit=False)
    suffix = uuid4().hex[:12]
    workspace_id, kb_id = await _seed_workspace_and_kb(session_factory, suffix=suffix)
    storage = LocalStorage(root=tmp_path / "private-documents")
    body = b"%PDF-1.4\nConcurrent workers\n"

    op_ids: list[UUID] = []
    keys: list[str] = []
    try:
        async with session_factory() as session:
            for idx in range(4):
                op_id = uuid4()
                key = f"knowledge-documents/{op_id.hex}"
                sha = await _put_dummy_file(storage, key=key, body=body)
                op_ids.append(op_id)
                keys.append(key)
                session.add(
                    KnowledgeDocumentUploadOperation(
                        id=op_id,
                        workspace_id=workspace_id,
                        knowledge_base_id=kb_id,
                        storage_key=key,
                        original_filename=f"doc-{idx}.pdf",
                        mime_type="application/pdf",
                        size_bytes=len(body),
                        source_file_sha256=sha,
                        status=KnowledgeDocumentUploadOperationStatus.CLEANUP_PENDING,
                    )
                )
            await session.commit()

        config = _test_config(batch_size=2, lease_seconds=60)
        res_a, res_b = await asyncio.gather(
            run_upload_recovery_batch(
                session_factory=session_factory,
                storage=storage,
                config=config,
            ),
            run_upload_recovery_batch(
                session_factory=session_factory,
                storage=storage,
                config=config,
            ),
        )

        claimed_a = {o.operation_id for o in res_a.outcomes}
        claimed_b = {o.operation_id for o in res_b.outcomes}
        assert len(claimed_a) == 2
        assert len(claimed_b) == 2
        assert claimed_a.isdisjoint(claimed_b)
        assert claimed_a | claimed_b == set(op_ids)

        for key in keys:
            assert not await storage.exists(key)

        async with session_factory() as verify_session:
            persisted = list(
                await verify_session.scalars(
                    select(KnowledgeDocumentUploadOperation).where(
                        KnowledgeDocumentUploadOperation.workspace_id == workspace_id
                    )
                )
            )
            assert len(persisted) == 4
            assert all(
                op.status == KnowledgeDocumentUploadOperationStatus.CLEANED
                and op.cleaned_at is not None
                and op.attempt_count == 1
                for op in persisted
            )
    finally:
        await _cleanup_workspace(session_factory, workspace_id)


@pytest.mark.asyncio
async def test_postgres_lease_prevents_early_reclaim_and_allows_recovery_after_expiry(
    test_engine: AsyncEngine,
    tmp_path,
) -> None:
    """Verify active leases block competing claims until lease expiration."""

    session_factory = async_sessionmaker(bind=test_engine, expire_on_commit=False)
    suffix = uuid4().hex[:12]
    workspace_id, kb_id = await _seed_workspace_and_kb(session_factory, suffix=suffix)
    storage = LocalStorage(root=tmp_path / "private-documents")

    op_id = uuid4()
    key = f"knowledge-documents/{op_id.hex}"
    body = b"%PDF-1.4\nLease handling\n"
    sha = await _put_dummy_file(storage, key=key, body=body)
    t0 = datetime(2026, 12, 1, 14, 0, tzinfo=UTC)

    try:
        async with session_factory() as session:
            session.add(
                KnowledgeDocumentUploadOperation(
                    id=op_id,
                    workspace_id=workspace_id,
                    knowledge_base_id=kb_id,
                    storage_key=key,
                    original_filename="leased.pdf",
                    mime_type="application/pdf",
                    size_bytes=len(body),
                    source_file_sha256=sha,
                    status=KnowledgeDocumentUploadOperationStatus.CLEANUP_PENDING,
                    attempt_count=1,
                    last_attempt_at=t0,
                    next_attempt_at=t0 + timedelta(seconds=120),
                )
            )
            await session.commit()

        # Before lease expiry -> must not claim.
        res_early = await run_upload_recovery_batch(
            session_factory=session_factory,
            storage=storage,
            config=_test_config(lease_seconds=120),
            now=lambda: t0 + timedelta(seconds=60),
        )
        assert res_early.claimed_count == 0
        assert await storage.exists(key)

        # After lease expiry -> reclaimed and cleaned.
        res_expired = await run_upload_recovery_batch(
            session_factory=session_factory,
            storage=storage,
            config=_test_config(lease_seconds=120),
            now=lambda: t0 + timedelta(seconds=121),
        )
        assert res_expired.claimed_count == 1
        assert res_expired.cleaned_deleted_count == 1
        assert not await storage.exists(key)

        async with session_factory() as verify_session:
            op = await verify_session.scalar(
                select(KnowledgeDocumentUploadOperation).where(
                    KnowledgeDocumentUploadOperation.id == op_id
                )
            )
            assert op is not None
            assert op.status == KnowledgeDocumentUploadOperationStatus.CLEANED
            assert op.attempt_count == 2
            assert op.last_attempt_at == t0 + timedelta(seconds=121)
            assert op.next_attempt_at is None
    finally:
        await _cleanup_workspace(session_factory, workspace_id)


@pytest.mark.asyncio
async def test_postgres_persists_attempt_counters_and_retry_timestamps(
    test_engine: AsyncEngine,
    tmp_path,
) -> None:
    """Verify retry metadata is persisted on storage failure and cleared on cleanup."""

    session_factory = async_sessionmaker(bind=test_engine, expire_on_commit=False)
    suffix = uuid4().hex[:12]
    workspace_id, kb_id = await _seed_workspace_and_kb(session_factory, suffix=suffix)
    storage = LocalStorage(root=tmp_path / "private-documents")

    op_id = uuid4()
    key = f"knowledge-documents/{op_id.hex}"
    body = b"%PDF-1.4\nRetry persistence\n"
    sha = await _put_dummy_file(storage, key=key, body=body)
    t0 = datetime(2026, 12, 1, 15, 0, tzinfo=UTC)

    failing_storage = AsyncMock()
    failing_storage.exists = AsyncMock(side_effect=storage.exists)
    failing_storage.delete = AsyncMock(
        side_effect=StorageOperationError("Transient delete error.")
    )

    try:
        async with session_factory() as session:
            session.add(
                KnowledgeDocumentUploadOperation(
                    id=op_id,
                    workspace_id=workspace_id,
                    knowledge_base_id=kb_id,
                    storage_key=key,
                    original_filename="retry.pdf",
                    mime_type="application/pdf",
                    size_bytes=len(body),
                    source_file_sha256=sha,
                    status=KnowledgeDocumentUploadOperationStatus.CLEANUP_PENDING,
                )
            )
            await session.commit()

        config = _test_config(
            max_attempts=3,
            base_backoff_seconds=20,
            max_backoff_seconds=100,
        )
        res1 = await run_upload_recovery_batch(
            session_factory=session_factory,
            storage=failing_storage,
            config=config,
            now=lambda: t0,
        )
        assert res1.retry_scheduled_count == 1
        assert await storage.exists(key)

        async with session_factory() as verify_session:
            op = await verify_session.scalar(
                select(KnowledgeDocumentUploadOperation).where(
                    KnowledgeDocumentUploadOperation.id == op_id
                )
            )
            assert op is not None
            assert op.status == KnowledgeDocumentUploadOperationStatus.CLEANUP_PENDING
            assert op.attempt_count == 1
            assert op.last_attempt_at == t0
            assert op.next_attempt_at == t0 + timedelta(seconds=20)
            assert op.last_error_code == "StorageOperationError"
            assert op.cleaned_at is None

        # Second pass after backoff succeeds with real LocalStorage.
        res2 = await run_upload_recovery_batch(
            session_factory=session_factory,
            storage=storage,
            config=config,
            now=lambda: t0 + timedelta(seconds=20),
        )
        assert res2.cleaned_deleted_count == 1
        assert not await storage.exists(key)

        async with session_factory() as verify_session:
            op = await verify_session.scalar(
                select(KnowledgeDocumentUploadOperation).where(
                    KnowledgeDocumentUploadOperation.id == op_id
                )
            )
            assert op is not None
            assert op.status == KnowledgeDocumentUploadOperationStatus.CLEANED
            assert op.attempt_count == 2
            assert op.next_attempt_at is None
            assert op.last_error_code is None
            assert op.cleaned_at == t0 + timedelta(seconds=20)
    finally:
        await _cleanup_workspace(session_factory, workspace_id)


@pytest.mark.asyncio
async def test_postgres_operations_survive_soft_delete_and_preserve_referenced_files(
    test_engine: AsyncEngine,
    tmp_path,
) -> None:
    """Verify recovery cleans soft-deleted KB/workspace orphans while sparing referenced files."""

    session_factory = async_sessionmaker(bind=test_engine, expire_on_commit=False)
    suffix = uuid4().hex[:12]
    workspace_id, kb_id = await _seed_workspace_and_kb(session_factory, suffix=suffix)
    storage = LocalStorage(root=tmp_path / "private-documents")

    cleanup_op_id = uuid4()
    cleanup_key = f"knowledge-documents/{cleanup_op_id.hex}"
    referenced_op_id = uuid4()
    referenced_key = f"knowledge-documents/{referenced_op_id.hex}"
    body = b"%PDF-1.4\nDeletion survival & reference safety\n"
    sha_cleanup = await _put_dummy_file(storage, key=cleanup_key, body=body)
    sha_ref = await _put_dummy_file(storage, key=referenced_key, body=body)
    t0 = datetime(2026, 12, 1, 16, 0, tzinfo=UTC)

    try:
        async with session_factory() as session:
            # Create a real document + version referencing referenced_key.
            doc = KnowledgeDocument(
                workspace_id=workspace_id,
                knowledge_base_id=kb_id,
                current_version_id=None,
                display_id=f"DOC-{uuid4().hex[:8].upper()}",
                title="Referenced Doc",
                slug=f"referenced-doc-{suffix}",
                category="Support",
                status=KnowledgeDocumentStatus.DRAFT,
            )
            session.add(doc)
            await session.flush()

            version = KnowledgeDocumentVersion(
                workspace_id=workspace_id,
                document_id=doc.id,
                version_number=1,
                version_label="v1.0",
                source_type=KnowledgeSourceType.UPLOAD,
                storage_key=referenced_key,
                original_filename="referenced.pdf",
                mime_type="application/pdf",
                size_bytes=len(body),
                source_file_sha256=sha_ref,
                processing_status=KnowledgeProcessingStatus.PENDING,
            )
            session.add(version)
            await session.flush()

            # Simulate soft-deletion of the workspace and knowledge base (as performed
            # by DELETE /workspaces/{workspace_id}).
            ws = await session.scalar(
                select(Workspace).where(Workspace.id == workspace_id)
            )
            kb = await session.scalar(
                select(KnowledgeBase).where(KnowledgeBase.id == kb_id)
            )
            assert ws is not None and kb is not None
            ws.deleted_at = t0
            kb.deleted_at = t0

            session.add_all(
                [
                    KnowledgeDocumentUploadOperation(
                        id=cleanup_op_id,
                        workspace_id=workspace_id,
                        knowledge_base_id=kb_id,
                        storage_key=cleanup_key,
                        original_filename="orphan.pdf",
                        mime_type="application/pdf",
                        size_bytes=len(body),
                        source_file_sha256=sha_cleanup,
                        status=KnowledgeDocumentUploadOperationStatus.CLEANUP_PENDING,
                    ),
                    KnowledgeDocumentUploadOperation(
                        id=referenced_op_id,
                        workspace_id=workspace_id,
                        knowledge_base_id=kb_id,
                        storage_key=referenced_key,
                        original_filename="referenced.pdf",
                        mime_type="application/pdf",
                        size_bytes=len(body),
                        source_file_sha256=sha_ref,
                        status=KnowledgeDocumentUploadOperationStatus.STORED,
                        updated_at=t0 - timedelta(minutes=15),
                    ),
                ]
            )
            await session.commit()

        # Run recovery well after stored grace period.
        res = await run_upload_recovery_batch(
            session_factory=session_factory,
            storage=storage,
            config=_test_config(stored_grace_seconds=60),
            now=lambda: t0,
        )

        assert res.claimed_count == 2
        assert res.cleaned_deleted_count == 1
        assert res.skipped_referenced_count == 1

        # Orphan deleted; referenced version file preserved!
        assert not await storage.exists(cleanup_key)
        assert await storage.exists(referenced_key)

        async with session_factory() as verify_session:
            cleanup_op = await verify_session.scalar(
                select(KnowledgeDocumentUploadOperation).where(
                    KnowledgeDocumentUploadOperation.id == cleanup_op_id
                )
            )
            referenced_op = await verify_session.scalar(
                select(KnowledgeDocumentUploadOperation).where(
                    KnowledgeDocumentUploadOperation.id == referenced_op_id
                )
            )
            assert cleanup_op is not None
            assert cleanup_op.status == KnowledgeDocumentUploadOperationStatus.CLEANED
            assert referenced_op is not None
            assert (
                referenced_op.status
                == KnowledgeDocumentUploadOperationStatus.MANUAL_REVIEW
            )
            assert referenced_op.next_attempt_at is None

            assert referenced_op.upload_lease_token is None
            assert referenced_op.upload_lease_expires_at is None

            assert referenced_op.recovery_lease_token is None
            assert referenced_op.recovery_lease_expires_at is None

            assert referenced_op.last_error_code is not None

            assert await storage.exists(referenced_key)
            assert referenced_op.last_error_code == REFERENCED_ERROR_CODE
            assert referenced_op.next_attempt_at is None

        follow_up = await run_upload_recovery_batch(
            session_factory=session_factory,
            storage=storage,
            config=_test_config(stored_grace_seconds=60),
            now=lambda: t0 + timedelta(hours=1),
        )
        assert follow_up.claimed_count == 0
        assert await storage.exists(referenced_key)
    finally:
        await _cleanup_workspace(session_factory, workspace_id)


@pytest.mark.asyncio
async def test_postgres_active_and_expired_upload_lease_claim_behavior(
    test_engine: AsyncEngine,
    tmp_path,
) -> None:
    """Verify unexpired upload leases block recovery while expired ones are reclaimed."""

    session_factory = async_sessionmaker(bind=test_engine, expire_on_commit=False)
    suffix = uuid4().hex[:12]
    workspace_id, kb_id = await _seed_workspace_and_kb(session_factory, suffix=suffix)
    storage = LocalStorage(root=tmp_path / "private-documents")

    active_op_id = uuid4()
    expired_op_id = uuid4()
    active_token = uuid4()
    expired_token = uuid4()
    active_key = f"knowledge-documents/{active_op_id.hex}"
    expired_key = f"knowledge-documents/{expired_op_id.hex}"
    body = b"%PDF-1.4\nUpload lease integration test\n"
    await _put_dummy_file(storage, key=active_key, body=body)
    await _put_dummy_file(storage, key=expired_key, body=body)

    t0 = datetime.now(UTC)

    try:
        async with session_factory() as session:
            session.add_all(
                [
                    KnowledgeDocumentUploadOperation(
                        id=active_op_id,
                        workspace_id=workspace_id,
                        knowledge_base_id=kb_id,
                        storage_key=active_key,
                        original_filename="active-upload.pdf",
                        mime_type="application/pdf",
                        size_bytes=len(body),
                        status=KnowledgeDocumentUploadOperationStatus.PREPARED,
                        upload_lease_token=active_token,
                        upload_lease_expires_at=t0 + timedelta(seconds=60),
                        created_at=t0 - timedelta(minutes=20),
                        updated_at=t0 - timedelta(minutes=20),
                    ),
                    KnowledgeDocumentUploadOperation(
                        id=expired_op_id,
                        workspace_id=workspace_id,
                        knowledge_base_id=kb_id,
                        storage_key=expired_key,
                        original_filename="expired-upload.pdf",
                        mime_type="application/pdf",
                        size_bytes=len(body),
                        status=KnowledgeDocumentUploadOperationStatus.PREPARED,
                        upload_lease_token=expired_token,
                        upload_lease_expires_at=t0 - timedelta(seconds=5),
                        created_at=t0 - timedelta(minutes=20),
                        updated_at=t0 - timedelta(minutes=20),
                    ),
                ]
            )
            await session.commit()

        res = await run_upload_recovery_batch(
            session_factory=session_factory,
            storage=storage,
            config=_test_config(prepared_grace_seconds=60),
            now=lambda: t0,
        )

        assert res.claimed_count == 1
        assert res.cleaned_deleted_count == 1
        assert await storage.exists(active_key)
        assert not await storage.exists(expired_key)

        async with session_factory() as verify_session:
            active_op = await verify_session.scalar(
                select(KnowledgeDocumentUploadOperation).where(
                    KnowledgeDocumentUploadOperation.id == active_op_id
                )
            )
            expired_op = await verify_session.scalar(
                select(KnowledgeDocumentUploadOperation).where(
                    KnowledgeDocumentUploadOperation.id == expired_op_id
                )
            )
            assert active_op is not None
            assert active_op.status == KnowledgeDocumentUploadOperationStatus.PREPARED
            assert active_op.upload_lease_token == active_token
            assert active_op.recovery_lease_token is None

            assert expired_op is not None
            assert expired_op.status == KnowledgeDocumentUploadOperationStatus.CLEANED
            assert expired_op.upload_lease_token is None
            assert expired_op.upload_lease_expires_at is None
            assert expired_op.recovery_lease_token is None
            assert expired_op.recovery_lease_expires_at is None
    finally:
        await _cleanup_workspace(session_factory, workspace_id)


@pytest.mark.asyncio
async def test_postgres_recovery_heartbeat_renews_lease_and_releases_row_lock(
    test_engine: AsyncEngine,
    tmp_path,
) -> None:
    """Verify recovery heartbeat renews lease in PostgreSQL while row lock is released."""

    session_factory = async_sessionmaker(bind=test_engine, expire_on_commit=False)
    suffix = uuid4().hex[:12]
    workspace_id, kb_id = await _seed_workspace_and_kb(session_factory, suffix=suffix)
    real_storage = LocalStorage(root=tmp_path / "private-documents")

    op_id = uuid4()
    storage_key = f"knowledge-documents/{op_id.hex}"
    body = b"%PDF-1.4\nRecovery heartbeat integration test\n"
    await _put_dummy_file(real_storage, key=storage_key, body=body)
    stale_at = datetime.now(UTC) - timedelta(minutes=20)

    try:
        async with session_factory() as session:
            session.add(
                KnowledgeDocumentUploadOperation(
                    id=op_id,
                    workspace_id=workspace_id,
                    knowledge_base_id=kb_id,
                    storage_key=storage_key,
                    original_filename="slow-delete.pdf",
                    mime_type="application/pdf",
                    size_bytes=len(body),
                    status=KnowledgeDocumentUploadOperationStatus.PREPARED,
                    created_at=stale_at,
                    updated_at=stale_at,
                )
            )
            await session.commit()

        observed_expiries: list[datetime | None] = []
        observed_row_lock_free = False
        orig_delete = real_storage.delete

        async def slow_delete(*args, **kwargs):
            nonlocal observed_row_lock_free
            async with session_factory() as inspect_session:
                locked = await inspect_session.scalar(
                    select(KnowledgeDocumentUploadOperation.recovery_lease_expires_at)
                    .where(KnowledgeDocumentUploadOperation.id == op_id)
                    .with_for_update(nowait=True)
                )
                observed_expiries.append(locked)
                observed_row_lock_free = True
                await inspect_session.rollback()

            await asyncio.sleep(0.18)

            async with session_factory() as inspect_session:
                renewed = await inspect_session.scalar(
                    select(
                        KnowledgeDocumentUploadOperation.recovery_lease_expires_at
                    ).where(KnowledgeDocumentUploadOperation.id == op_id)
                )
                observed_expiries.append(renewed)

            return await orig_delete(*args, **kwargs)

        storage_proxy = AsyncMock(wraps=real_storage)
        storage_proxy.exists = real_storage.exists
        storage_proxy.delete = AsyncMock(side_effect=slow_delete)

        res = await run_upload_recovery_batch(
            session_factory=session_factory,
            storage=storage_proxy,
            config=_test_config(
                lease_seconds=10,
                heartbeat_interval_seconds=0.03,
                prepared_grace_seconds=60,
            ),
        )

        assert res.claimed_count == 1
        assert res.cleaned_deleted_count == 1
        assert observed_row_lock_free is True
        assert observed_expiries[0] is not None
        assert observed_expiries[1] is not None
        assert observed_expiries[1] > observed_expiries[0]
        assert not await real_storage.exists(storage_key)
    finally:
        await _cleanup_workspace(session_factory, workspace_id)


@pytest.mark.asyncio
async def test_postgres_old_recovery_worker_fenced_after_lease_reclaim(
    test_engine: AsyncEngine,
    tmp_path,
) -> None:
    """Verify Worker A cannot finalize CLEANED or overwrite retry state after Worker B reclaims."""

    session_factory = async_sessionmaker(bind=test_engine, expire_on_commit=False)
    suffix = uuid4().hex[:12]
    workspace_id, kb_id = await _seed_workspace_and_kb(session_factory, suffix=suffix)
    real_storage = LocalStorage(root=tmp_path / "private-documents")

    op_finalize_id = uuid4()
    op_retry_id = uuid4()
    key_finalize = f"knowledge-documents/{op_finalize_id.hex}"
    key_retry = f"knowledge-documents/{op_retry_id.hex}"
    body = b"%PDF-1.4\nRecovery lease fencing\n"
    await _put_dummy_file(real_storage, key=key_finalize, body=body)
    await _put_dummy_file(real_storage, key=key_retry, body=body)

    t0 = datetime.now(UTC)

    try:
        async with session_factory() as session:
            session.add_all(
                [
                    KnowledgeDocumentUploadOperation(
                        id=op_finalize_id,
                        workspace_id=workspace_id,
                        knowledge_base_id=kb_id,
                        storage_key=key_finalize,
                        original_filename="fenced-finalize.pdf",
                        mime_type="application/pdf",
                        size_bytes=len(body),
                        status=KnowledgeDocumentUploadOperationStatus.PREPARED,
                        created_at=t0 - timedelta(minutes=20),
                        updated_at=t0 - timedelta(minutes=20),
                    ),
                    KnowledgeDocumentUploadOperation(
                        id=op_retry_id,
                        workspace_id=workspace_id,
                        knowledge_base_id=kb_id,
                        storage_key=key_retry,
                        original_filename="fenced-retry.pdf",
                        mime_type="application/pdf",
                        size_bytes=len(body),
                        status=KnowledgeDocumentUploadOperationStatus.PREPARED,
                        created_at=t0 - timedelta(minutes=20),
                        updated_at=t0 - timedelta(minutes=20),
                    ),
                ]
            )
            await session.commit()

        # Worker A claims one op at a time cleanly: test finalize fencing first,
        # then retry fencing while op_retry_id is reclaimed by Worker B.
        finalize_worker_a_started = asyncio.Event()
        finalize_worker_a_resume = asyncio.Event()

        async def paused_delete_finalize(*args, **kwargs):
            finalize_worker_a_started.set()
            await finalize_worker_a_resume.wait()
            return await real_storage.delete(*args, **kwargs)

        storage_a_finalize = AsyncMock(wraps=real_storage)
        storage_a_finalize.exists = real_storage.exists
        storage_a_finalize.delete = AsyncMock(side_effect=paused_delete_finalize)

        # Restrict op_retry_id outside batch_size by temporarily placing active upload lease
        # on op_retry_id while testing op_finalize_id fencing.
        async with session_factory() as session:
            op_retry = await session.scalar(
                select(KnowledgeDocumentUploadOperation).where(
                    KnowledgeDocumentUploadOperation.id == op_retry_id
                )
            )
            assert op_retry is not None
            op_retry.upload_lease_token = uuid4()
            op_retry.upload_lease_expires_at = t0 + timedelta(hours=1)
            await session.commit()

        task_a_finalize = asyncio.create_task(
            run_upload_recovery_batch(
                session_factory=session_factory,
                storage=storage_a_finalize,
                config=_test_config(lease_seconds=10, prepared_grace_seconds=60),
                now=lambda: t0,
            )
        )
        await asyncio.wait_for(finalize_worker_a_started.wait(), timeout=15)

        # Worker B runs after Worker A's lease expires and cleans op_finalize_id first.
        res_b_finalize = await run_upload_recovery_batch(
            session_factory=session_factory,
            storage=real_storage,
            config=_test_config(lease_seconds=60, prepared_grace_seconds=60),
            now=lambda: t0 + timedelta(seconds=30),
        )
        assert res_b_finalize.claimed_count == 1
        assert res_b_finalize.cleaned_deleted_count == 1

        finalize_worker_a_resume.set()
        res_a_finalize = await task_a_finalize
        assert res_a_finalize.claimed_count == 1
        assert res_a_finalize.cleaned_deleted_count == 0
        assert res_a_finalize.cleaned_missing_count == 0
        assert (
            res_a_finalize.outcomes[0].outcome
            == UploadRecoveryOutcome.SKIPPED_ALREADY_CLEANED
        )

        # Now expire the temporary upload lease on op_retry_id and test retry fencing.
        retry_worker_a_started = asyncio.Event()
        retry_worker_a_resume = asyncio.Event()

        async def paused_failed_delete_retry(*args, **kwargs):
            retry_worker_a_started.set()
            await retry_worker_a_resume.wait()
            raise StorageOperationError("Old worker stale failure")

        storage_a_retry = AsyncMock(wraps=real_storage)
        storage_a_retry.exists = real_storage.exists
        storage_a_retry.delete = AsyncMock(side_effect=paused_failed_delete_retry)

        task_a_retry = asyncio.create_task(
            run_upload_recovery_batch(
                session_factory=session_factory,
                storage=storage_a_retry,
                config=_test_config(lease_seconds=10, prepared_grace_seconds=60),
                now=lambda: t0 + timedelta(hours=2),
            )
        )
        await asyncio.wait_for(retry_worker_a_started.wait(), timeout=15)

        # Worker B reclaims op_retry_id after Worker A's 10s lease expires and pauses mid-I/O
        # or fails cleanly to schedule Worker B's retry; verify Worker A cannot overwrite it.
        storage_b_retry = AsyncMock(wraps=real_storage)
        storage_b_retry.exists = real_storage.exists
        storage_b_retry.delete = AsyncMock(
            side_effect=StorageOperationError("Worker B current failure")
        )
        t_reclaim = t0 + timedelta(hours=2, seconds=30)
        res_b_retry = await run_upload_recovery_batch(
            session_factory=session_factory,
            storage=storage_b_retry,
            config=_test_config(
                lease_seconds=60,
                prepared_grace_seconds=60,
                base_backoff_seconds=15,
            ),
            now=lambda: t_reclaim,
        )
        assert res_b_retry.claimed_count == 1
        assert res_b_retry.retry_scheduled_count == 1

        retry_worker_a_resume.set()
        res_a_retry = await task_a_retry
        assert res_a_retry.claimed_count == 1
        assert (
            res_a_retry.outcomes[0].outcome == UploadRecoveryOutcome.SKIPPED_LEASE_LOST
        )

        async with session_factory() as verify_session:
            row = await verify_session.scalar(
                select(KnowledgeDocumentUploadOperation).where(
                    KnowledgeDocumentUploadOperation.id == op_retry_id
                )
            )
            assert row is not None
            assert row.status == KnowledgeDocumentUploadOperationStatus.CLEANUP_PENDING
            assert row.last_error_code == "StorageOperationError"
            assert row.attempt_count == 2

            assert row.next_attempt_at == (t_reclaim + timedelta(seconds=30))
    finally:
        await _cleanup_workspace(session_factory, workspace_id)


@pytest.mark.asyncio
async def test_postgres_concurrent_slow_upload_heartbeat_blocks_recovery_batch(
    test_engine: AsyncEngine,
    tmp_path,
) -> None:
    """Verify active upload heartbeat protects slow upload from concurrent recovery."""

    from io import BytesIO

    session_factory = async_sessionmaker(bind=test_engine, expire_on_commit=False)
    suffix = uuid4().hex[:12]
    workspace_id, kb_id = await _seed_workspace_and_kb(session_factory, suffix=suffix)
    real_storage = LocalStorage(root=tmp_path / "private-documents")
    pdf_bytes = b"%PDF-1.4\nConcurrent slow upload heartbeat integration test\n"

    recovery_results = []
    recovery_ran = asyncio.Event()
    orig_put = real_storage.put

    async def slow_put(chunks, *, namespace: str, storage_key: str, max_bytes=None):
        stored = await orig_put(
            chunks,
            namespace=namespace,
            storage_key=storage_key,
            max_bytes=max_bytes,
        )
        await asyncio.sleep(0.15)
        batch = await run_upload_recovery_batch(
            session_factory=session_factory,
            storage=real_storage,
            config=_test_config(
                lease_seconds=10,
                prepared_grace_seconds=0,
                stored_grace_seconds=0,
            ),
        )
        recovery_results.append(batch)
        recovery_ran.set()
        await asyncio.sleep(0.1)
        return stored

    storage_proxy = AsyncMock(wraps=real_storage)
    storage_proxy.put = AsyncMock(side_effect=slow_put)

    form = KnowledgeDocumentUploadForm(
        title="Concurrent Safe Policy",
        slug=f"concurrent-safe-{suffix}",
        category="Operations",
        version_label="v1.0",
        summary="Concurrent upload vs recovery test",
        tags="concurrent,lease",
        change_summary="Initial upload",
    )

    try:
        async with session_factory() as upload_session:
            response = await create_uploaded_knowledge_document(
                db=upload_session,
                storage=storage_proxy,
                workspace_id=workspace_id,
                knowledge_base_id=kb_id,
                actor_user_id=None,
                upload_stream=BytesIO(pdf_bytes),
                original_filename="concurrent-safe.pdf",
                form=form,
                max_file_bytes=25 * 1024 * 1024,
                upload_lease_seconds=1,
                upload_heartbeat_interval_seconds=0.04,
                session_factory=session_factory,
            )

        assert recovery_ran.is_set()
        assert len(recovery_results) == 1
        assert recovery_results[0].claimed_count == 0

        async with session_factory() as verify_session:
            op = await verify_session.scalar(
                select(KnowledgeDocumentUploadOperation).where(
                    KnowledgeDocumentUploadOperation.workspace_id == workspace_id,
                    KnowledgeDocumentUploadOperation.document_id
                    == response.document_id,
                )
            )
            assert op is not None
            assert op.status == KnowledgeDocumentUploadOperationStatus.COMPLETED
            assert op.upload_lease_token is None
            assert op.upload_lease_expires_at is None
            assert op.recovery_lease_token is None
            assert op.recovery_lease_expires_at is None
            assert await real_storage.exists(op.storage_key)
    finally:
        await _cleanup_workspace(session_factory, workspace_id)


@pytest.mark.asyncio
async def test_postgres_dry_run_preview_performs_no_mutations_or_deletions(
    test_engine: AsyncEngine,
    tmp_path,
) -> None:
    """Verify dry-run SQL preview summarizes accurately without DB writes or deletions."""

    session_factory = async_sessionmaker(bind=test_engine, expire_on_commit=False)
    suffix = uuid4().hex[:12]
    workspace_id, kb_id = await _seed_workspace_and_kb(session_factory, suffix=suffix)
    real_storage = LocalStorage(root=tmp_path / "private-documents")
    storage_proxy = AsyncMock(wraps=real_storage)
    storage_proxy.exists = real_storage.exists
    storage_proxy.delete = AsyncMock()

    t0 = datetime.now(UTC)
    stale_at = t0 - timedelta(minutes=20)
    body = b"%PDF-1.4\nDry run preview integration test\n"

    op_delete_id = uuid4()
    op_missing_id = uuid4()
    op_ref_id = uuid4()
    op_backoff_id = uuid4()
    op_active_id = uuid4()
    op_manual_id = uuid4()

    key_delete = f"knowledge-documents/{op_delete_id.hex}"
    key_missing = f"knowledge-documents/{op_missing_id.hex}"
    key_ref = f"knowledge-documents/{op_ref_id.hex}"
    key_backoff = f"knowledge-documents/{op_backoff_id.hex}"
    key_active = f"knowledge-documents/{op_active_id.hex}"
    key_manual = f"knowledge-documents/{op_manual_id.hex}"

    await _put_dummy_file(real_storage, key=key_delete, body=body)
    ref_sha = await _put_dummy_file(real_storage, key=key_ref, body=body)
    await _put_dummy_file(real_storage, key=key_active, body=body)

    try:
        async with session_factory() as session:
            doc = KnowledgeDocument(
                workspace_id=workspace_id,
                knowledge_base_id=kb_id,
                display_id=f"DOC-DRY-{suffix[:6]}",
                title="Preview Referenced Doc",
                slug=f"preview-ref-{suffix}",
                category="Support",
                status=KnowledgeDocumentStatus.DRAFT,
                tags=[],
            )
            session.add(doc)
            await session.flush()

            ver = KnowledgeDocumentVersion(
                workspace_id=workspace_id,
                document_id=doc.id,
                version_number=1,
                version_label="v1.0",
                source_type=KnowledgeSourceType.UPLOAD,
                storage_key=key_ref,
                original_filename="preview-ref.pdf",
                mime_type="application/pdf",
                size_bytes=len(body),
                source_file_sha256=ref_sha,
                processing_status=KnowledgeProcessingStatus.PENDING,
            )
            session.add(ver)
            await session.flush()

            session.add_all(
                [
                    KnowledgeDocumentUploadOperation(
                        id=op_delete_id,
                        workspace_id=workspace_id,
                        knowledge_base_id=kb_id,
                        storage_key=key_delete,
                        original_filename="delete.pdf",
                        mime_type="application/pdf",
                        size_bytes=len(body),
                        status=KnowledgeDocumentUploadOperationStatus.PREPARED,
                        created_at=stale_at,
                        updated_at=stale_at,
                    ),
                    KnowledgeDocumentUploadOperation(
                        id=op_missing_id,
                        workspace_id=workspace_id,
                        knowledge_base_id=kb_id,
                        storage_key=key_missing,
                        original_filename="missing.pdf",
                        mime_type="application/pdf",
                        size_bytes=len(body),
                        status=KnowledgeDocumentUploadOperationStatus.CLEANUP_PENDING,
                        attempt_count=1,
                        last_error_code="StorageOperationError",
                        created_at=stale_at,
                        updated_at=stale_at,
                    ),
                    KnowledgeDocumentUploadOperation(
                        id=op_ref_id,
                        workspace_id=workspace_id,
                        knowledge_base_id=kb_id,
                        storage_key=key_ref,
                        original_filename="ref.pdf",
                        mime_type="application/pdf",
                        size_bytes=len(body),
                        source_file_sha256=ref_sha,
                        status=KnowledgeDocumentUploadOperationStatus.STORED,
                        created_at=stale_at,
                        updated_at=stale_at,
                    ),
                    KnowledgeDocumentUploadOperation(
                        id=op_backoff_id,
                        workspace_id=workspace_id,
                        knowledge_base_id=kb_id,
                        storage_key=key_backoff,
                        original_filename="backoff.pdf",
                        mime_type="application/pdf",
                        size_bytes=len(body),
                        status=KnowledgeDocumentUploadOperationStatus.CLEANUP_PENDING,
                        attempt_count=2,
                        next_attempt_at=t0 + timedelta(minutes=10),
                        last_error_code="StorageOperationError",
                        created_at=stale_at,
                        updated_at=stale_at,
                    ),
                    KnowledgeDocumentUploadOperation(
                        id=op_active_id,
                        workspace_id=workspace_id,
                        knowledge_base_id=kb_id,
                        storage_key=key_active,
                        original_filename="active.pdf",
                        mime_type="application/pdf",
                        size_bytes=len(body),
                        status=KnowledgeDocumentUploadOperationStatus.PREPARED,
                        upload_lease_token=uuid4(),
                        upload_lease_expires_at=t0 + timedelta(minutes=5),
                        created_at=stale_at,
                        updated_at=stale_at,
                    ),
                    KnowledgeDocumentUploadOperation(
                        id=op_manual_id,
                        workspace_id=workspace_id,
                        knowledge_base_id=kb_id,
                        storage_key=key_manual,
                        original_filename="manual.pdf",
                        mime_type="application/pdf",
                        size_bytes=len(body),
                        status=KnowledgeDocumentUploadOperationStatus.MANUAL_REVIEW,
                        attempt_count=1,
                        last_error_code=REFERENCED_ERROR_CODE,
                        created_at=stale_at,
                        updated_at=stale_at,
                    ),
                ]
            )
            await session.commit()

        preview = await preview_upload_recovery_batch(
            session_factory=session_factory,
            storage=storage_proxy,
            config=_test_config(prepared_grace_seconds=60, stored_grace_seconds=60),
            now=lambda: t0,
        )

        assert preview.eligible_count == 2
        assert preview.delete_planned_count == 1
        assert preview.missing_count == 1
        assert preview.referenced_count == 1
        assert preview.retry_blocked_count == 1
        storage_proxy.delete.assert_not_awaited()

        by_id = {item.operation_id: item for item in preview.items}
        assert (
            by_id[op_delete_id].intended_action
            == RecoveryPreviewAction.DELETE_AND_MARK_CLEANED
        )
        assert (
            by_id[op_missing_id].intended_action
            == RecoveryPreviewAction.MARK_CLEANED_MISSING
        )
        assert (
            by_id[op_ref_id].intended_action
            == RecoveryPreviewAction.MOVE_TO_MANUAL_REVIEW
        )
        assert (
            by_id[op_backoff_id].intended_action
            == RecoveryPreviewAction.SKIP_BACKOFF_PENDING
        )
        assert op_active_id not in by_id
        assert op_manual_id not in by_id

        # Confirm zero DB changes and files remain intact.
        assert await real_storage.exists(key_delete)
        assert await real_storage.exists(key_ref)
        assert await real_storage.exists(key_active)

        async with session_factory() as verify_session:
            for check_id, expected_status, expected_attempts in (
                (op_delete_id, KnowledgeDocumentUploadOperationStatus.PREPARED, 0),
                (
                    op_missing_id,
                    KnowledgeDocumentUploadOperationStatus.CLEANUP_PENDING,
                    1,
                ),
                (op_ref_id, KnowledgeDocumentUploadOperationStatus.STORED, 0),
            ):
                row = await verify_session.scalar(
                    select(KnowledgeDocumentUploadOperation).where(
                        KnowledgeDocumentUploadOperation.id == check_id
                    )
                )
                assert row is not None
                assert row.status == expected_status
                assert row.attempt_count == expected_attempts
                assert row.recovery_lease_token is None
    finally:
        await _cleanup_workspace(session_factory, workspace_id)


@pytest.mark.asyncio
async def test_postgres_manual_review_inspect_and_safe_requeue_lifecycle(
    test_engine: AsyncEngine,
    tmp_path,
) -> None:
    """Verify MANUAL_REVIEW inspection, reference rejection, requeue, and recovery cleanup."""

    session_factory = async_sessionmaker(bind=test_engine, expire_on_commit=False)
    suffix = uuid4().hex[:12]
    workspace_id, kb_id = await _seed_workspace_and_kb(session_factory, suffix=suffix)
    storage = LocalStorage(root=tmp_path / "private-documents")

    body = b"%PDF-1.4\nManual review requeue integration test\n"
    op_ref_id = uuid4()
    op_orphan_id = uuid4()
    key_ref = f"knowledge-documents/{op_ref_id.hex}"
    key_orphan = f"knowledge-documents/{op_orphan_id.hex}"

    ref_sha = await _put_dummy_file(storage, key=key_ref, body=body)
    await _put_dummy_file(storage, key=key_orphan, body=body)
    t0 = datetime.now(UTC)

    try:
        async with session_factory() as session:
            doc = KnowledgeDocument(
                workspace_id=workspace_id,
                knowledge_base_id=kb_id,
                display_id=f"DOC-MRQ-{suffix[:6]}",
                title="Manual Review Protected Doc",
                slug=f"manual-review-protected-{suffix}",
                category="Support",
                status=KnowledgeDocumentStatus.DRAFT,
                tags=[],
            )
            session.add(doc)
            await session.flush()

            ver = KnowledgeDocumentVersion(
                workspace_id=workspace_id,
                document_id=doc.id,
                version_number=1,
                version_label="v1.0",
                source_type=KnowledgeSourceType.UPLOAD,
                storage_key=key_ref,
                original_filename="protected.pdf",
                mime_type="application/pdf",
                size_bytes=len(body),
                source_file_sha256=ref_sha,
                processing_status=KnowledgeProcessingStatus.PENDING,
            )
            session.add(ver)
            await session.flush()

            session.add_all(
                [
                    KnowledgeDocumentUploadOperation(
                        id=op_ref_id,
                        workspace_id=workspace_id,
                        knowledge_base_id=kb_id,
                        storage_key=key_ref,
                        original_filename="protected.pdf",
                        mime_type="application/pdf",
                        size_bytes=len(body),
                        status=KnowledgeDocumentUploadOperationStatus.MANUAL_REVIEW,
                        attempt_count=1,
                        last_attempt_at=t0 - timedelta(minutes=10),
                        last_error_code=REFERENCED_ERROR_CODE,
                        created_at=t0 - timedelta(minutes=30),
                        updated_at=t0 - timedelta(minutes=10),
                    ),
                    KnowledgeDocumentUploadOperation(
                        id=op_orphan_id,
                        workspace_id=workspace_id,
                        knowledge_base_id=kb_id,
                        storage_key=key_orphan,
                        original_filename="orphan.pdf",
                        mime_type="application/pdf",
                        size_bytes=len(body),
                        status=KnowledgeDocumentUploadOperationStatus.MANUAL_REVIEW,
                        attempt_count=1,
                        last_attempt_at=t0 - timedelta(minutes=5),
                        last_error_code=REFERENCED_ERROR_CODE,
                        created_at=t0 - timedelta(minutes=25),
                        updated_at=t0 - timedelta(minutes=5),
                    ),
                ]
            )
            await session.commit()

        inspected = await inspect_manual_review_operations(
            session_factory=session_factory,
            limit=50,
        )
        inspected_by_id = {rec.operation_id: rec for rec in inspected}
        assert op_ref_id in inspected_by_id
        assert op_orphan_id in inspected_by_id
        assert inspected_by_id[op_ref_id].referenced_by_version is True
        assert inspected_by_id[op_orphan_id].referenced_by_version is False
        assert "..." in inspected_by_id[op_ref_id].redacted_storage_key

        # Referenced operation must be rejected cleanly.
        rejected = await requeue_manual_review_operation(
            session_factory=session_factory,
            storage=storage,
            operation_id=op_ref_id,
            reason="Operator test",
            operator="ops-admin",
            now=lambda: t0,
        )
        assert rejected.outcome == RequeueManualReviewOutcome.REJECTED_REFERENCED
        assert await storage.exists(key_ref)

        # Unreferenced operation transitions to CLEANUP_PENDING without deleting object yet.
        requeued = await requeue_manual_review_operation(
            session_factory=session_factory,
            storage=storage,
            operation_id=op_orphan_id,
            reason="Orphan confirmed",
            operator="ops-admin",
            now=lambda: t0,
        )
        assert requeued.outcome == RequeueManualReviewOutcome.REQUEUED
        assert requeued.object_exists is True
        assert await storage.exists(key_orphan)

        async with session_factory() as verify_session:
            orphan_row = await verify_session.scalar(
                select(KnowledgeDocumentUploadOperation).where(
                    KnowledgeDocumentUploadOperation.id == op_orphan_id
                )
            )
            assert orphan_row is not None
            assert (
                orphan_row.status
                == KnowledgeDocumentUploadOperationStatus.CLEANUP_PENDING
            )
            assert orphan_row.next_attempt_at == t0
            assert orphan_row.upload_lease_token is None
            assert orphan_row.recovery_lease_token is None
            assert orphan_row.last_error_code == REFERENCED_ERROR_CODE

        # Normal fenced recovery worker picks up the requeued operation and cleans it.
        batch = await run_upload_recovery_batch(
            session_factory=session_factory,
            storage=storage,
            config=_test_config(),
            now=lambda: t0 + timedelta(seconds=1),
        )
        assert batch.claimed_count == 1
        assert batch.cleaned_deleted_count == 1
        assert not await storage.exists(key_orphan)
        assert await storage.exists(key_ref)
    finally:
        await _cleanup_workspace(session_factory, workspace_id)
