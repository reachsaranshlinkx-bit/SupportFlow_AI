"""PostgreSQL integration tests for durable document upload operations."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from alembic.config import Config
from sqlalchemy import delete, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from alembic import command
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
from app.models.user import User
from app.models.workspace import Workspace

pytestmark = pytest.mark.integration

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
ALEMBIC_INI_PATH = BACKEND_DIR / "alembic.ini"
PREVIOUS_REVISION = "0bf299112fa2"
NEW_REVISION = "b0fe967a6e3e"


async def create_workspace_and_kb(
    db: AsyncSession,
    suffix: str,
) -> tuple[Workspace, KnowledgeBase]:
    """Create an isolated workspace and Knowledge Base."""

    workspace = Workspace(
        name="Upload Operation Integration Workspace",
        slug=f"upload-op-ws-{suffix}",
    )
    db.add(workspace)
    await db.flush()

    knowledge_base = KnowledgeBase(
        workspace_id=workspace.id,
        name="Upload Operation Integration KB",
        slug=f"upload-op-kb-{suffix}",
    )
    db.add(knowledge_base)
    await db.flush()

    return workspace, knowledge_base


def make_operation(
    *,
    workspace_id,
    knowledge_base_id,
    status: KnowledgeDocumentUploadOperationStatus = KnowledgeDocumentUploadOperationStatus.PREPARED,
    upload_lease_token=None,
    upload_lease_expires_at=None,
    recovery_lease_token=None,
    recovery_lease_expires_at=None,
) -> KnowledgeDocumentUploadOperation:
    """Build a valid upload operation."""

    sha = (
        "a" * 64
        if status
        in (
            KnowledgeDocumentUploadOperationStatus.STORED,
            KnowledgeDocumentUploadOperationStatus.COMPLETED,
        )
        else None
    )
    return KnowledgeDocumentUploadOperation(
        workspace_id=workspace_id,
        knowledge_base_id=knowledge_base_id,
        storage_key=f"knowledge-documents/{uuid4().hex}",
        original_filename="returns-policy.pdf",
        mime_type="application/pdf",
        size_bytes=1024,
        source_file_sha256=sha,
        status=status,
        upload_lease_token=upload_lease_token,
        upload_lease_expires_at=upload_lease_expires_at,
        recovery_lease_token=recovery_lease_token,
        recovery_lease_expires_at=recovery_lease_expires_at,
    )


@pytest.mark.asyncio
async def test_prepared_upload_operation_persists_with_null_leases(
    db_session: AsyncSession,
) -> None:
    """Verify backward-compatible PREPARED persistence when lease fields are NULL."""

    suffix = uuid4().hex[:12]

    workspace, knowledge_base = await create_workspace_and_kb(
        db_session,
        suffix,
    )

    operation = make_operation(
        workspace_id=workspace.id,
        knowledge_base_id=knowledge_base.id,
    )

    db_session.add(operation)
    await db_session.flush()

    result = await db_session.execute(
        select(KnowledgeDocumentUploadOperation).where(
            KnowledgeDocumentUploadOperation.id == operation.id
        )
    )
    persisted = result.scalar_one()

    assert persisted.workspace_id == workspace.id
    assert persisted.knowledge_base_id == knowledge_base.id
    assert persisted.status == KnowledgeDocumentUploadOperationStatus.PREPARED
    assert persisted.storage_key == operation.storage_key
    assert persisted.size_bytes == 1024
    assert persisted.attempt_count == 0
    assert persisted.document_id is None
    assert persisted.version_id is None
    assert persisted.upload_lease_token is None
    assert persisted.upload_lease_expires_at is None
    assert persisted.recovery_lease_token is None
    assert persisted.recovery_lease_expires_at is None


@pytest.mark.asyncio
async def test_lease_columns_and_manual_review_persist_correctly(
    db_session: AsyncSession,
) -> None:
    """Verify upload lease, recovery lease, and MANUAL_REVIEW persistence."""

    suffix = uuid4().hex[:12]
    workspace, knowledge_base = await create_workspace_and_kb(db_session, suffix)
    now = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)

    upload_token = uuid4()
    upload_expiry = now + timedelta(minutes=2)
    op_upload = make_operation(
        workspace_id=workspace.id,
        knowledge_base_id=knowledge_base.id,
        status=KnowledgeDocumentUploadOperationStatus.PREPARED,
        upload_lease_token=upload_token,
        upload_lease_expires_at=upload_expiry,
    )

    recovery_token = uuid4()
    recovery_expiry = now + timedelta(minutes=2)
    op_recovery = make_operation(
        workspace_id=workspace.id,
        knowledge_base_id=knowledge_base.id,
        status=KnowledgeDocumentUploadOperationStatus.CLEANUP_PENDING,
        recovery_lease_token=recovery_token,
        recovery_lease_expires_at=recovery_expiry,
    )

    op_manual = make_operation(
        workspace_id=workspace.id,
        knowledge_base_id=knowledge_base.id,
        status=KnowledgeDocumentUploadOperationStatus.MANUAL_REVIEW,
    )

    db_session.add_all([op_upload, op_recovery, op_manual])
    await db_session.flush()

    persisted_upload = await db_session.scalar(
        select(KnowledgeDocumentUploadOperation).where(
            KnowledgeDocumentUploadOperation.id == op_upload.id
        )
    )
    persisted_recovery = await db_session.scalar(
        select(KnowledgeDocumentUploadOperation).where(
            KnowledgeDocumentUploadOperation.id == op_recovery.id
        )
    )
    persisted_manual = await db_session.scalar(
        select(KnowledgeDocumentUploadOperation).where(
            KnowledgeDocumentUploadOperation.id == op_manual.id
        )
    )

    assert persisted_upload is not None
    assert persisted_upload.upload_lease_token == upload_token
    assert persisted_upload.upload_lease_expires_at == upload_expiry

    assert persisted_recovery is not None
    assert persisted_recovery.recovery_lease_token == recovery_token
    assert persisted_recovery.recovery_lease_expires_at == recovery_expiry

    assert persisted_manual is not None
    assert (
        persisted_manual.status == KnowledgeDocumentUploadOperationStatus.MANUAL_REVIEW
    )
    assert persisted_manual.next_attempt_at is None


@pytest.mark.asyncio
async def test_manual_review_rejects_scheduled_retry(
    db_session: AsyncSession,
) -> None:
    """Verify MANUAL_REVIEW operations cannot have next_attempt_at set."""

    suffix = uuid4().hex[:12]
    workspace, knowledge_base = await create_workspace_and_kb(db_session, suffix)
    op = make_operation(
        workspace_id=workspace.id,
        knowledge_base_id=knowledge_base.id,
        status=KnowledgeDocumentUploadOperationStatus.MANUAL_REVIEW,
    )
    op.next_attempt_at = datetime.now(UTC) + timedelta(minutes=5)

    with pytest.raises(IntegrityError):
        async with db_session.begin_nested():
            db_session.add(op)
            await db_session.flush()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("upload_token", "upload_exp"),
    [
        (uuid4(), None),
        (None, datetime(2026, 12, 2, 12, 0, tzinfo=UTC)),
    ],
)
async def test_invalid_upload_lease_pairs_are_rejected(
    db_session: AsyncSession,
    upload_token,
    upload_exp,
) -> None:
    """Verify upload_lease_token and upload_lease_expires_at must pair cleanly."""

    suffix = uuid4().hex[:12]
    workspace, knowledge_base = await create_workspace_and_kb(db_session, suffix)
    op = make_operation(
        workspace_id=workspace.id,
        knowledge_base_id=knowledge_base.id,
        upload_lease_token=upload_token,
        upload_lease_expires_at=upload_exp,
    )

    with pytest.raises(IntegrityError):
        async with db_session.begin_nested():
            db_session.add(op)
            await db_session.flush()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("recovery_token", "recovery_exp"),
    [
        (uuid4(), None),
        (None, datetime(2026, 12, 2, 12, 0, tzinfo=UTC)),
    ],
)
async def test_invalid_recovery_lease_pairs_are_rejected(
    db_session: AsyncSession,
    recovery_token,
    recovery_exp,
) -> None:
    """Verify recovery_lease_token and recovery_lease_expires_at must pair cleanly."""

    suffix = uuid4().hex[:12]
    workspace, knowledge_base = await create_workspace_and_kb(db_session, suffix)
    op = make_operation(
        workspace_id=workspace.id,
        knowledge_base_id=knowledge_base.id,
        recovery_lease_token=recovery_token,
        recovery_lease_expires_at=recovery_exp,
    )

    with pytest.raises(IntegrityError):
        async with db_session.begin_nested():
            db_session.add(op)
            await db_session.flush()


@pytest.mark.asyncio
async def test_simultaneous_upload_and_recovery_leases_are_rejected(
    db_session: AsyncSession,
) -> None:
    """Verify upload and recovery leases cannot both be active concurrently."""

    suffix = uuid4().hex[:12]
    workspace, knowledge_base = await create_workspace_and_kb(db_session, suffix)
    now = datetime.now(UTC)

    op = make_operation(
        workspace_id=workspace.id,
        knowledge_base_id=knowledge_base.id,
        upload_lease_token=uuid4(),
        upload_lease_expires_at=now + timedelta(minutes=2),
        recovery_lease_token=uuid4(),
        recovery_lease_expires_at=now + timedelta(minutes=2),
    )

    with pytest.raises(IntegrityError):
        async with db_session.begin_nested():
            db_session.add(op)
            await db_session.flush()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "terminal_status",
    [
        KnowledgeDocumentUploadOperationStatus.COMPLETED,
        KnowledgeDocumentUploadOperationStatus.CLEANED,
        KnowledgeDocumentUploadOperationStatus.MANUAL_REVIEW,
    ],
)
@pytest.mark.parametrize("lease_kind", ["upload", "recovery"])
async def test_terminal_states_cannot_retain_lease_ownership(
    db_session: AsyncSession,
    terminal_status: KnowledgeDocumentUploadOperationStatus,
    lease_kind: str,
) -> None:
    """Verify COMPLETED, CLEANED, and MANUAL_REVIEW forbid lingering lease tokens."""

    suffix = uuid4().hex[:12]
    workspace, knowledge_base = await create_workspace_and_kb(db_session, suffix)
    now = datetime.now(UTC)

    doc_id = None
    ver_id = None
    if terminal_status == KnowledgeDocumentUploadOperationStatus.COMPLETED:
        doc = KnowledgeDocument(
            workspace_id=workspace.id,
            knowledge_base_id=knowledge_base.id,
            display_id=f"DOC-{uuid4().hex[:8].upper()}",
            title="Terminal Doc",
            slug=f"term-{suffix}",
            category="Support",
            status=KnowledgeDocumentStatus.DRAFT,
        )
        db_session.add(doc)
        await db_session.flush()

        ver = KnowledgeDocumentVersion(
            workspace_id=workspace.id,
            document_id=doc.id,
            version_number=1,
            version_label="v1.0",
            source_type=KnowledgeSourceType.UPLOAD,
            storage_key=f"knowledge-documents/{uuid4().hex}",
            original_filename="term.pdf",
            mime_type="application/pdf",
            size_bytes=512,
            source_file_sha256="a" * 64,
            processing_status=KnowledgeProcessingStatus.PENDING,
        )
        db_session.add(ver)
        await db_session.flush()
        doc_id = doc.id
        ver_id = ver.id

    op = make_operation(
        workspace_id=workspace.id,
        knowledge_base_id=knowledge_base.id,
        status=terminal_status,
        upload_lease_token=uuid4() if lease_kind == "upload" else None,
        upload_lease_expires_at=now + timedelta(minutes=1)
        if lease_kind == "upload"
        else None,
        recovery_lease_token=uuid4() if lease_kind == "recovery" else None,
        recovery_lease_expires_at=now + timedelta(minutes=1)
        if lease_kind == "recovery"
        else None,
    )
    op.document_id = doc_id
    op.version_id = ver_id
    if terminal_status == KnowledgeDocumentUploadOperationStatus.COMPLETED:
        op.completed_at = now
    elif terminal_status == KnowledgeDocumentUploadOperationStatus.CLEANED:
        op.cleaned_at = now

    with pytest.raises(IntegrityError):
        async with db_session.begin_nested():
            db_session.add(op)
            await db_session.flush()


@pytest.mark.asyncio
async def test_foreign_key_restrict_blocks_parent_deletion_until_operation_removed(
    db_session: AsyncSession,
) -> None:
    """Verify RESTRICT blocks Workspace/KB/Document/Version delete while operation exists."""

    suffix = uuid4().hex[:12]
    workspace, knowledge_base = await create_workspace_and_kb(db_session, suffix)

    actor = User(
        email=f"restrict-{suffix}@example.com",
        full_name="Restrict User",
        is_active=True,
        is_verified=True,
    )
    db_session.add(actor)
    await db_session.flush()

    doc = KnowledgeDocument(
        workspace_id=workspace.id,
        knowledge_base_id=knowledge_base.id,
        display_id=f"DOC-{uuid4().hex[:8].upper()}",
        title="Restrict Doc",
        slug=f"restrict-{suffix}",
        category="Support",
        status=KnowledgeDocumentStatus.DRAFT,
    )
    db_session.add(doc)
    await db_session.flush()

    storage_key = f"knowledge-documents/{uuid4().hex}"
    ver = KnowledgeDocumentVersion(
        workspace_id=workspace.id,
        document_id=doc.id,
        version_number=1,
        version_label="v1.0",
        source_type=KnowledgeSourceType.UPLOAD,
        storage_key=storage_key,
        original_filename="restrict.pdf",
        mime_type="application/pdf",
        size_bytes=1024,
        source_file_sha256="a" * 64,
        processing_status=KnowledgeProcessingStatus.PENDING,
    )
    db_session.add(ver)
    await db_session.flush()

    op = make_operation(
        workspace_id=workspace.id,
        knowledge_base_id=knowledge_base.id,
        status=KnowledgeDocumentUploadOperationStatus.COMPLETED,
    )
    op.actor_user_id = actor.id
    op.document_id = doc.id
    op.version_id = ver.id
    op.storage_key = storage_key
    op.completed_at = datetime.now(UTC)
    db_session.add(op)
    await db_session.flush()

    # Verify actor_user_id ON DELETE SET NULL is preserved.
    await db_session.execute(delete(User).where(User.id == actor.id))
    await db_session.flush()
    await db_session.refresh(op)
    assert op.actor_user_id is None

    # Physical deletes of Version, Document, KnowledgeBase, and Workspace are all RESTRICTED.
    for delete_stmt in (
        delete(KnowledgeDocumentVersion).where(KnowledgeDocumentVersion.id == ver.id),
        delete(KnowledgeDocument).where(KnowledgeDocument.id == doc.id),
        delete(KnowledgeBase).where(KnowledgeBase.id == knowledge_base.id),
        delete(Workspace).where(Workspace.id == workspace.id),
    ):
        with pytest.raises(IntegrityError):
            async with db_session.begin_nested():
                await db_session.execute(delete_stmt)
                await db_session.flush()

    # Once operation is explicitly removed, workspace physical delete succeeds.
    await db_session.execute(
        delete(KnowledgeDocumentUploadOperation).where(
            KnowledgeDocumentUploadOperation.id == op.id
        )
    )
    await db_session.execute(delete(Workspace).where(Workspace.id == workspace.id))
    await db_session.flush()


@pytest.mark.asyncio
async def test_upload_operation_rejects_foreign_workspace_kb(
    db_session: AsyncSession,
) -> None:
    """Verify an operation cannot reference another workspace's KB."""

    suffix_a = uuid4().hex[:12]
    suffix_b = uuid4().hex[:12]

    workspace_a, _ = await create_workspace_and_kb(db_session, suffix_a)
    workspace_b, knowledge_base_b = await create_workspace_and_kb(db_session, suffix_b)

    operation = make_operation(
        workspace_id=workspace_a.id,
        knowledge_base_id=knowledge_base_b.id,
    )

    with pytest.raises(IntegrityError):
        async with db_session.begin_nested():
            db_session.add(operation)
            await db_session.flush()

    assert workspace_a.id != workspace_b.id


@pytest.mark.asyncio
async def test_upload_operation_rejects_unpaired_document_version(
    db_session: AsyncSession,
) -> None:
    """Verify document_id and version_id must be supplied together."""

    suffix = uuid4().hex[:12]
    workspace, knowledge_base = await create_workspace_and_kb(db_session, suffix)

    operation = make_operation(
        workspace_id=workspace.id,
        knowledge_base_id=knowledge_base.id,
    )
    operation.document_id = uuid4()
    operation.version_id = None

    with pytest.raises(IntegrityError):
        async with db_session.begin_nested():
            db_session.add(operation)
            await db_session.flush()


@pytest.mark.asyncio
async def test_partial_indexes_exist_in_postgres(db_session: AsyncSession) -> None:
    """Verify storage_key and recovery_claim partial indexes exist in PostgreSQL."""

    rows = (
        await db_session.execute(
            text(
                """
                SELECT indexname, indexdef
                FROM pg_indexes
                WHERE schemaname = 'public'
                  AND indexname IN (
                      'ix_kdoc_versions_storage_key',
                      'ix_kdoc_upload_ops_recovery_claim'
                  )
                """
            )
        )
    ).all()
    index_defs = {row[0]: row[1] for row in rows}

    assert "ix_kdoc_versions_storage_key" in index_defs
    assert (
        "WHERE (storage_key IS NOT NULL)" in index_defs["ix_kdoc_versions_storage_key"]
    )

    assert "ix_kdoc_upload_ops_recovery_claim" in index_defs
    assert (
        "'prepared'" in index_defs["ix_kdoc_upload_ops_recovery_claim"]
        and "'stored'" in index_defs["ix_kdoc_upload_ops_recovery_claim"]
        and "'cleanup_pending'" in index_defs["ix_kdoc_upload_ops_recovery_claim"]
    )


@pytest.mark.asyncio
async def test_migration_upgrade_downgrade_and_manual_review_guard_on_test_db(
    test_engine: AsyncEngine,
) -> None:
    """Verify downgrade aborts on MANUAL_REVIEW and round-trips safely inside a rolled-back tx."""

    async with test_engine.connect() as conn:
        trans = await conn.begin()
        try:

            def _verify_migration_cycle(sync_conn) -> None:
                current_db = sync_conn.execute(
                    text("SELECT current_database();")
                ).scalar()
                assert current_db == "supportflow_test"

                cfg = Config(str(ALEMBIC_INI_PATH))
                cfg.attributes["connection"] = sync_conn

                head_rev = sync_conn.execute(
                    text("SELECT version_num FROM alembic_version;")
                ).scalar_one()
                assert head_rev == NEW_REVISION

                # Seed a workspace, KB, and MANUAL_REVIEW operation inside a savepoint.
                ws_id = uuid4()
                kb_id = uuid4()
                op_id = uuid4()
                suffix = uuid4().hex[:10]

                sync_conn.execute(
                    text(
                        "INSERT INTO workspaces (id, name, slug) "
                        "VALUES (:id, 'Mig Guard WS', :slug)"
                    ),
                    {"id": ws_id, "slug": f"mig-ws-{suffix}"},
                )
                sync_conn.execute(
                    text(
                        "INSERT INTO knowledge_bases (id, workspace_id, name, slug) "
                        "VALUES (:id, :ws_id, 'Mig Guard KB', :slug)"
                    ),
                    {"id": kb_id, "ws_id": ws_id, "slug": f"mig-kb-{suffix}"},
                )
                sync_conn.execute(
                    text(
                        "INSERT INTO knowledge_document_upload_operations "
                        "(id, workspace_id, knowledge_base_id, storage_key, "
                        "original_filename, mime_type, size_bytes, status) "
                        "VALUES (:id, :ws_id, :kb_id, :key, 'doc.pdf', "
                        "'application/pdf', 128, 'manual_review')"
                    ),
                    {
                        "id": op_id,
                        "ws_id": ws_id,
                        "kb_id": kb_id,
                        "key": f"knowledge-documents/{op_id.hex}",
                    },
                )

                # Downgrade must refuse to discard MANUAL_REVIEW rows.
                sp = sync_conn.begin_nested()
                with pytest.raises(RuntimeError, match="manual_review"):
                    command.downgrade(cfg, PREVIOUS_REVISION)
                sp.rollback()

                # Verify the MANUAL_REVIEW row survived intact.
                status_val = sync_conn.execute(
                    text(
                        "SELECT status FROM knowledge_document_upload_operations "
                        "WHERE id = :id"
                    ),
                    {"id": op_id},
                ).scalar_one()
                assert status_val == "manual_review"

                # Explicitly remove the test MANUAL_REVIEW row, then round-trip downgrade/upgrade.
                sync_conn.execute(
                    text(
                        "DELETE FROM knowledge_document_upload_operations WHERE id = :id"
                    ),
                    {"id": op_id},
                )

                command.downgrade(cfg, PREVIOUS_REVISION)
                downgraded_rev = sync_conn.execute(
                    text("SELECT version_num FROM alembic_version;")
                ).scalar_one()
                assert downgraded_rev == PREVIOUS_REVISION

                cols_after_down = {
                    row[0]
                    for row in sync_conn.execute(
                        text(
                            "SELECT column_name FROM information_schema.columns "
                            "WHERE table_schema = 'public' "
                            "AND table_name = 'knowledge_document_upload_operations'"
                        )
                    ).fetchall()
                }
                assert "upload_lease_token" not in cols_after_down
                assert "recovery_lease_token" not in cols_after_down

                command.upgrade(cfg, NEW_REVISION)
                upgraded_rev = sync_conn.execute(
                    text("SELECT version_num FROM alembic_version;")
                ).scalar_one()
                assert upgraded_rev == NEW_REVISION

                cols_after_up = {
                    row[0]
                    for row in sync_conn.execute(
                        text(
                            "SELECT column_name FROM information_schema.columns "
                            "WHERE table_schema = 'public' "
                            "AND table_name = 'knowledge_document_upload_operations'"
                        )
                    ).fetchall()
                }
                assert {
                    "upload_lease_token",
                    "upload_lease_expires_at",
                    "recovery_lease_token",
                    "recovery_lease_expires_at",
                }.issubset(cols_after_up)

            await conn.run_sync(_verify_migration_cycle)
        finally:
            await trans.rollback()
