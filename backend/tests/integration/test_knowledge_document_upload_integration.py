"""PostgreSQL integration tests for durable Knowledge Base document uploads."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta
from io import BytesIO
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

import app.services.knowledge_document_upload as upload_service
from app.models.knowledge import (
    KnowledgeBase,
    KnowledgeDocument,
    KnowledgeDocumentVersion,
    KnowledgeProcessingStatus,
    KnowledgeSourceType,
)
from app.models.knowledge_ingestion import (
    KnowledgeIngestionJob,
    KnowledgeIngestionJobStatus,
)
from app.models.knowledge_upload import (
    KnowledgeDocumentUploadOperation,
    KnowledgeDocumentUploadOperationStatus,
)
from app.models.user import User
from app.models.workspace import Workspace
from app.schemas.knowledge import KnowledgeDocumentUploadForm
from app.services.knowledge_document_upload import (
    DuplicateDocumentSlugError,
    KnowledgeBaseNotFoundError,
    UploadLeaseLostError,
    create_uploaded_knowledge_document,
)
from app.services.storage import LocalStorage

pytestmark = pytest.mark.integration

PDF_BYTES = b"%PDF-1.4\nSupportFlow integration test\n"
PDF_SHA256 = hashlib.sha256(PDF_BYTES).hexdigest()


async def create_test_records(
    db: AsyncSession,
) -> tuple[Workspace, User, KnowledgeBase]:
    """Create an isolated workspace, user and Knowledge Base."""

    suffix = uuid4().hex[:12]

    workspace = Workspace(
        name="Upload Integration Workspace",
        slug=f"upload-ws-{suffix}",
    )
    db.add(workspace)
    await db.flush()

    user = User(
        email=f"upload-{suffix}@example.com",
        full_name="Upload Integration User",
        is_active=True,
        is_verified=True,
    )
    db.add(user)
    await db.flush()

    knowledge_base = KnowledgeBase(
        workspace_id=workspace.id,
        name="Upload Integration KB",
        slug=f"upload-kb-{suffix}",
    )
    db.add(knowledge_base)
    await db.flush()

    return workspace, user, knowledge_base


def create_upload_form(slug: str) -> KnowledgeDocumentUploadForm:
    return KnowledgeDocumentUploadForm(
        title="Returns Policy",
        slug=slug,
        category="Returns",
        version_label="v1.0",
        summary="Integration test document",
        tags="returns,shipping",
        change_summary="Initial upload",
    )


@pytest.mark.asyncio
async def test_upload_persists_operation_document_version_and_private_file(
    db_session: AsyncSession,
    tmp_path,
) -> None:
    """Verify a complete upload using PostgreSQL and real private storage."""

    workspace, user, knowledge_base = await create_test_records(db_session)

    storage = LocalStorage(root=tmp_path / "private-documents")
    slug = f"returns-policy-{uuid4().hex[:12]}"

    response = await create_uploaded_knowledge_document(
        db=db_session,
        storage=storage,
        workspace_id=workspace.id,
        knowledge_base_id=knowledge_base.id,
        actor_user_id=user.id,
        upload_stream=BytesIO(PDF_BYTES),
        original_filename="returns-policy.pdf",
        form=create_upload_form(slug),
        max_file_bytes=25 * 1024 * 1024,
    )

    # Verify the parent document was persisted.
    document_result = await db_session.execute(
        select(KnowledgeDocument).where(
            KnowledgeDocument.id == response.document_id,
            KnowledgeDocument.workspace_id == workspace.id,
        )
    )
    document = document_result.scalar_one()

    # Verify its first version was persisted.
    version_result = await db_session.execute(
        select(KnowledgeDocumentVersion).where(
            KnowledgeDocumentVersion.workspace_id == workspace.id,
            KnowledgeDocumentVersion.document_id == document.id,
        )
    )
    version = version_result.scalar_one()

    # Verify the durable upload operation was persisted and completed.
    operation_result = await db_session.execute(
        select(KnowledgeDocumentUploadOperation).where(
            KnowledgeDocumentUploadOperation.workspace_id == workspace.id,
            KnowledgeDocumentUploadOperation.document_id == document.id,
        )
    )
    operation = operation_result.scalar_one()

    assert document.knowledge_base_id == knowledge_base.id
    assert document.current_version_id == version.id
    assert document.title == "Returns Policy"

    assert version.version_number == 1
    assert version.source_type == KnowledgeSourceType.UPLOAD
    assert version.processing_status == KnowledgeProcessingStatus.PENDING
    assert version.size_bytes == len(PDF_BYTES)
    assert version.original_filename == "returns-policy.pdf"
    assert version.source_file_sha256 == PDF_SHA256

    assert operation.knowledge_base_id == knowledge_base.id
    assert operation.actor_user_id == user.id
    assert operation.document_id == document.id
    assert operation.version_id == version.id
    assert operation.status == KnowledgeDocumentUploadOperationStatus.COMPLETED
    assert operation.completed_at is not None
    assert operation.storage_key == version.storage_key
    assert operation.storage_key == f"knowledge-documents/{operation.id.hex}"
    assert operation.size_bytes == len(PDF_BYTES)
    assert operation.source_file_sha256 == PDF_SHA256
    assert operation.original_filename == "returns-policy.pdf"
    assert operation.mime_type == "application/pdf"
    assert operation.upload_lease_token is None
    assert operation.upload_lease_expires_at is None
    assert operation.recovery_lease_token is None
    assert operation.recovery_lease_expires_at is None

    # Verify the real private file exists and contains the uploaded bytes.
    assert await storage.exists(version.storage_key)

    # Verify exactly one durable ingestion job was persisted atomically.
    jobs = list(
        await db_session.scalars(
            select(KnowledgeIngestionJob).where(
                KnowledgeIngestionJob.workspace_id == workspace.id,
                KnowledgeIngestionJob.version_id == version.id,
            )
        )
    )
    assert len(jobs) == 1
    job = jobs[0]
    assert job.workspace_id == workspace.id
    assert job.document_id == document.id
    assert job.version_id == version.id
    assert job.status == KnowledgeIngestionJobStatus.PENDING
    assert job.attempt_count == 0
    assert job.last_attempt_at is None
    assert job.next_attempt_at is None
    assert job.lease_token is None
    assert job.lease_expires_at is None
    assert job.started_at is None
    assert job.completed_at is None
    assert job.dead_lettered_at is None
    assert job.last_error_code is None
    assert job.created_at is not None
    assert job.updated_at is not None

    stored_chunks = [chunk async for chunk in storage.open_read(version.storage_key)]
    assert b"".join(stored_chunks) == PDF_BYTES

    # Internal storage details must not appear in the API response.
    response_data = response.model_dump()
    assert "storage_key" not in response_data
    assert "source_file_sha256" not in response_data["version"]


@pytest.mark.asyncio
async def test_cross_workspace_knowledge_base_is_rejected_before_storage(
    db_session: AsyncSession,
    tmp_path,
) -> None:
    """Verify a workspace cannot upload into another workspace's KB."""

    workspace_a, user_a, _ = await create_test_records(db_session)
    workspace_b, _, knowledge_base_b = await create_test_records(db_session)

    storage = LocalStorage(root=tmp_path / "private-documents")

    with pytest.raises(KnowledgeBaseNotFoundError):
        await create_uploaded_knowledge_document(
            db=db_session,
            storage=storage,
            workspace_id=workspace_a.id,
            knowledge_base_id=knowledge_base_b.id,
            actor_user_id=user_a.id,
            upload_stream=BytesIO(PDF_BYTES),
            original_filename="returns-policy.pdf",
            form=create_upload_form(f"returns-policy-{uuid4().hex[:12]}"),
            max_file_bytes=25 * 1024 * 1024,
        )

    # The foreign workspace's file must never be stored.
    namespace = tmp_path / "private-documents" / "knowledge-documents"
    assert not namespace.exists()

    # No upload operation may be recorded for workspace A.
    op_result = await db_session.scalars(
        select(KnowledgeDocumentUploadOperation).where(
            KnowledgeDocumentUploadOperation.workspace_id == workspace_a.id,
        )
    )
    assert op_result.all() == []

    # Confirm the requested KB really belongs to the other workspace.
    assert knowledge_base_b.workspace_id == workspace_b.id


@pytest.mark.asyncio
async def test_duplicate_slug_marks_operation_cleanup_pending_in_postgres(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    """Verify duplicate slug translates cleanly and marks CLEANUP_PENDING."""

    workspace, user, knowledge_base = await create_test_records(db_session)
    workspace_id = workspace.id
    knowledge_base_id = knowledge_base.id
    user_id = user.id
    storage = LocalStorage(root=tmp_path / "private-documents")
    shared_slug = f"duplicate-slug-{uuid4().hex[:12]}"

    # Bind the fresh session factory to the isolated supportflow_test connection.
    test_session_factory = async_sessionmaker(
        bind=db_session.bind,
        class_=AsyncSession,
        join_transaction_mode="create_savepoint",
        expire_on_commit=False,
        autoflush=False,
    )
    monkeypatch.setattr(upload_service, "async_session_factory", test_session_factory)

    first_response = await create_uploaded_knowledge_document(
        db=db_session,
        storage=storage,
        workspace_id=workspace_id,
        knowledge_base_id=knowledge_base_id,
        actor_user_id=user_id,
        upload_stream=BytesIO(PDF_BYTES),
        original_filename="returns-policy.pdf",
        form=create_upload_form(shared_slug),
        max_file_bytes=25 * 1024 * 1024,
    )

    with pytest.raises(DuplicateDocumentSlugError):
        await create_uploaded_knowledge_document(
            db=db_session,
            storage=storage,
            workspace_id=workspace_id,
            knowledge_base_id=knowledge_base_id,
            actor_user_id=user_id,
            upload_stream=BytesIO(PDF_BYTES),
            original_filename="returns-policy-2.pdf",
            form=create_upload_form(shared_slug),
            max_file_bytes=25 * 1024 * 1024,
        )

    operations = list(
        await db_session.scalars(
            select(KnowledgeDocumentUploadOperation)
            .where(KnowledgeDocumentUploadOperation.workspace_id == workspace_id)
            .order_by(KnowledgeDocumentUploadOperation.created_at.asc())
        )
    )
    assert len(operations) == 2

    completed_op, cleanup_op = operations
    assert completed_op.status == KnowledgeDocumentUploadOperationStatus.COMPLETED
    assert completed_op.document_id == first_response.document_id
    assert completed_op.upload_lease_token is None
    assert completed_op.upload_lease_expires_at is None
    assert completed_op.recovery_lease_token is None
    assert completed_op.recovery_lease_expires_at is None

    assert cleanup_op.status == KnowledgeDocumentUploadOperationStatus.CLEANUP_PENDING
    assert cleanup_op.last_error_code == "IntegrityError"
    assert cleanup_op.source_file_sha256 == PDF_SHA256
    assert cleanup_op.document_id is None
    assert cleanup_op.version_id is None
    assert cleanup_op.upload_lease_token is None
    assert cleanup_op.upload_lease_expires_at is None
    assert cleanup_op.recovery_lease_token is None
    assert cleanup_op.recovery_lease_expires_at is None
    assert await storage.exists(cleanup_op.storage_key)


@pytest.mark.asyncio
async def test_upload_lease_loss_fences_completion_in_postgres(
    test_engine: AsyncEngine,
    tmp_path,
) -> None:
    """Verify losing the upload lease in PostgreSQL prevents STORED/COMPLETED and document writes."""

    session_factory = async_sessionmaker(bind=test_engine, expire_on_commit=False)
    suffix = uuid4().hex[:12]

    async with session_factory() as seed_session:
        workspace, user, knowledge_base = await create_test_records(seed_session)
        workspace_id = workspace.id
        kb_id = knowledge_base.id
        user_id = user.id
        await seed_session.commit()

    real_storage = LocalStorage(root=tmp_path / "private-documents")
    orig_put = real_storage.put
    recovery_token = uuid4()

    async def hijack_lease_during_put(
        chunks,
        *,
        namespace: str,
        storage_key: str,
        max_bytes=None,
    ):
        stored = await orig_put(
            chunks,
            namespace=namespace,
            storage_key=storage_key,
            max_bytes=max_bytes,
        )
        async with session_factory() as reclaim_session:
            op = await reclaim_session.scalar(
                select(KnowledgeDocumentUploadOperation).where(
                    KnowledgeDocumentUploadOperation.workspace_id == workspace_id,
                    KnowledgeDocumentUploadOperation.storage_key == storage_key,
                )
            )
            assert op is not None
            op.upload_lease_token = None
            op.upload_lease_expires_at = None
            op.recovery_lease_token = recovery_token
            op.recovery_lease_expires_at = datetime.now(UTC) + timedelta(minutes=2)
            await reclaim_session.commit()
        return stored

    storage_proxy = AsyncMock(wraps=real_storage)
    storage_proxy.put = AsyncMock(side_effect=hijack_lease_during_put)

    try:
        async with session_factory() as upload_session:
            with pytest.raises(UploadLeaseLostError):
                await create_uploaded_knowledge_document(
                    db=upload_session,
                    storage=storage_proxy,
                    workspace_id=workspace_id,
                    knowledge_base_id=kb_id,
                    actor_user_id=user_id,
                    upload_stream=BytesIO(PDF_BYTES),
                    original_filename="fenced-upload.pdf",
                    form=create_upload_form(f"fenced-upload-{suffix}"),
                    max_file_bytes=25 * 1024 * 1024,
                    session_factory=session_factory,
                )

        async with session_factory() as verify_session:
            docs = (
                await verify_session.scalars(
                    select(KnowledgeDocument).where(
                        KnowledgeDocument.workspace_id == workspace_id
                    )
                )
            ).all()
            versions = (
                await verify_session.scalars(
                    select(KnowledgeDocumentVersion).where(
                        KnowledgeDocumentVersion.workspace_id == workspace_id
                    )
                )
            ).all()
            op = await verify_session.scalar(
                select(KnowledgeDocumentUploadOperation).where(
                    KnowledgeDocumentUploadOperation.workspace_id == workspace_id
                )
            )
            assert docs == []
            assert versions == []
            assert op is not None
            assert op.status == KnowledgeDocumentUploadOperationStatus.PREPARED
            assert op.recovery_lease_token == recovery_token
    finally:
        async with session_factory() as cleanup_session:
            await cleanup_session.execute(
                delete(KnowledgeDocumentUploadOperation).where(
                    KnowledgeDocumentUploadOperation.workspace_id == workspace_id
                )
            )
            await cleanup_session.execute(
                delete(Workspace).where(Workspace.id == workspace_id)
            )
            await cleanup_session.commit()


@pytest.mark.asyncio
async def test_initial_prepared_upload_lease_uses_postgres_clock_and_is_tz_aware(
    test_engine: AsyncEngine,
    tmp_path,
) -> None:
    """Verify initial PREPARED upload_lease_expires_at is DB-clock derived and tz-aware."""

    session_factory = async_sessionmaker(bind=test_engine, expire_on_commit=False)
    suffix = uuid4().hex[:12]

    async with session_factory() as seed_session:
        workspace, user, knowledge_base = await create_test_records(seed_session)
        workspace_id = workspace.id
        kb_id = knowledge_base.id
        user_id = user.id
        db_now_before = await seed_session.scalar(select(func.now()))
        await seed_session.commit()

    assert db_now_before is not None
    real_storage = LocalStorage(root=tmp_path / "private-documents")
    orig_put = real_storage.put
    observed_lease_expiry: list[datetime | None] = []
    observed_db_now_after: list[datetime | None] = []

    async def inspect_prepared_lease_during_put(
        chunks,
        *,
        namespace: str,
        storage_key: str,
        max_bytes=None,
    ):
        async with session_factory() as inspect_session:
            op = await inspect_session.scalar(
                select(KnowledgeDocumentUploadOperation).where(
                    KnowledgeDocumentUploadOperation.workspace_id == workspace_id,
                    KnowledgeDocumentUploadOperation.storage_key == storage_key,
                )
            )
            db_now_during = await inspect_session.scalar(select(func.now()))
            assert op is not None
            observed_lease_expiry.append(op.upload_lease_expires_at)
            observed_db_now_after.append(db_now_during)
        return await orig_put(
            chunks,
            namespace=namespace,
            storage_key=storage_key,
            max_bytes=max_bytes,
        )

    storage_proxy = AsyncMock(wraps=real_storage)
    storage_proxy.put = AsyncMock(side_effect=inspect_prepared_lease_during_put)

    try:
        async with session_factory() as upload_session:
            await create_uploaded_knowledge_document(
                db=upload_session,
                storage=storage_proxy,
                workspace_id=workspace_id,
                knowledge_base_id=kb_id,
                actor_user_id=user_id,
                upload_stream=BytesIO(PDF_BYTES),
                original_filename="db-clock-lease.pdf",
                form=create_upload_form(f"db-clock-lease-{suffix}"),
                max_file_bytes=25 * 1024 * 1024,
                upload_lease_seconds=90,
                session_factory=session_factory,
            )

        assert len(observed_lease_expiry) == 1
        lease_expiry = observed_lease_expiry[0]
        db_now_after = observed_db_now_after[0]
        assert lease_expiry is not None
        assert lease_expiry.tzinfo is not None
        assert db_now_after is not None
        assert db_now_before + timedelta(seconds=90) <= lease_expiry
        assert lease_expiry <= db_now_after + timedelta(seconds=90)
    finally:
        async with session_factory() as cleanup_session:
            await cleanup_session.execute(
                delete(KnowledgeDocumentUploadOperation).where(
                    KnowledgeDocumentUploadOperation.workspace_id == workspace_id
                )
            )
            await cleanup_session.execute(
                delete(Workspace).where(Workspace.id == workspace_id)
            )
            await cleanup_session.commit()


@pytest.mark.asyncio
async def test_ingestion_job_constraint_failure_rolls_back_final_transaction_in_postgres(
    test_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    """Verify a PostgreSQL constraint failure on KnowledgeIngestionJob rolls back the entire Step 6 transaction."""

    session_factory = async_sessionmaker(bind=test_engine, expire_on_commit=False)
    suffix = uuid4().hex[:12]

    async with session_factory() as seed_session:
        workspace, user, knowledge_base = await create_test_records(seed_session)
        workspace_id = workspace.id
        kb_id = knowledge_base.id
        user_id = user.id
        await seed_session.commit()

    real_storage = LocalStorage(root=tmp_path / "private-documents")

    def broken_ingestion_job(**kwargs):
        # Force an invalid version_id to trigger fk_kingest_jobs_workspace_document_version.
        kwargs["version_id"] = uuid4()
        return KnowledgeIngestionJob(**kwargs)

    monkeypatch.setattr(upload_service, "KnowledgeIngestionJob", broken_ingestion_job)

    try:
        async with session_factory() as upload_session:
            with pytest.raises(IntegrityError):
                await create_uploaded_knowledge_document(
                    db=upload_session,
                    storage=real_storage,
                    workspace_id=workspace_id,
                    knowledge_base_id=kb_id,
                    actor_user_id=user_id,
                    upload_stream=BytesIO(PDF_BYTES),
                    original_filename="rollback-atomicity.pdf",
                    form=create_upload_form(f"rollback-atomicity-{suffix}"),
                    max_file_bytes=25 * 1024 * 1024,
                    session_factory=session_factory,
                )

        async with session_factory() as verify_session:
            docs = (
                await verify_session.scalars(
                    select(KnowledgeDocument).where(
                        KnowledgeDocument.workspace_id == workspace_id
                    )
                )
            ).all()
            versions = (
                await verify_session.scalars(
                    select(KnowledgeDocumentVersion).where(
                        KnowledgeDocumentVersion.workspace_id == workspace_id
                    )
                )
            ).all()
            jobs = (
                await verify_session.scalars(
                    select(KnowledgeIngestionJob).where(
                        KnowledgeIngestionJob.workspace_id == workspace_id
                    )
                )
            ).all()
            op = await verify_session.scalar(
                select(KnowledgeDocumentUploadOperation).where(
                    KnowledgeDocumentUploadOperation.workspace_id == workspace_id
                )
            )
            assert docs == []
            assert versions == []
            assert jobs == []
            assert op is not None
            assert op.status == KnowledgeDocumentUploadOperationStatus.CLEANUP_PENDING
            assert op.document_id is None
            assert op.version_id is None
            assert op.upload_lease_token is None
            assert op.last_error_code == "IntegrityError"
            assert await real_storage.exists(op.storage_key)
    finally:
        async with session_factory() as cleanup_session:
            await cleanup_session.execute(
                delete(KnowledgeDocumentUploadOperation).where(
                    KnowledgeDocumentUploadOperation.workspace_id == workspace_id
                )
            )
            await cleanup_session.execute(
                delete(Workspace).where(Workspace.id == workspace_id)
            )
            await cleanup_session.commit()
