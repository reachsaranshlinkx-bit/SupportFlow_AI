"""PostgreSQL integration tests for Batch 6C-1 publishing schema & migration."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from pathlib import Path
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.models.knowledge import (
    KnowledgeBase,
    KnowledgeDocument,
    KnowledgeDocumentPublicationEvent,
    KnowledgeDocumentStatus,
    KnowledgeDocumentVersion,
    KnowledgeProcessingStatus,
)
from app.models.workspace import Workspace
from tests.db_utils import get_validated_test_database_url

BACKEND_DIR = Path(__file__).resolve().parents[2]


def _get_migration_url() -> str | None:
    val = os.environ.get("SUPPORTFLOW_MIGRATION_DATABASE_URL") or os.environ.get(
        "SUPPORTFLOW_MIGRATION_TEST_DATABASE_URL"
    )
    return val.strip() if val else None


@pytest_asyncio.fixture
async def pg_session_factory() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    if not os.environ.get("SUPPORTFLOW_TEST_DATABASE_URL", "").strip():
        pytest.skip("SUPPORTFLOW_TEST_DATABASE_URL is not set")

    db_url = get_validated_test_database_url(
        "SUPPORTFLOW_TEST_DATABASE_URL",
        expected_db="supportflow_test",
    )

    engine = create_async_engine(db_url, echo=False)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        yield factory
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_published_version_constraints_and_audit_immutability_in_postgres(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    ws_id = uuid4()
    kb_id = uuid4()
    doc_id = uuid4()
    ver_id = uuid4()
    event_id = uuid4()

    async with pg_session_factory() as session:
        ws = Workspace(id=ws_id, name="Pub WS", slug=f"pub-ws-{ws_id}")
        kb = KnowledgeBase(
            id=kb_id, workspace_id=ws_id, name="Pub KB", slug=f"pub-kb-{kb_id}"
        )
        doc = KnowledgeDocument(
            id=doc_id,
            workspace_id=ws_id,
            knowledge_base_id=kb_id,
            display_id="PUB-1",
            title="Pub Doc",
            slug=f"pub-doc-{uuid4().hex[:8]}",
            category="general",
            status=KnowledgeDocumentStatus.DRAFT,
        )
        session.add_all([ws, kb, doc])
        await session.flush()

        ver = KnowledgeDocumentVersion(
            id=ver_id,
            workspace_id=ws_id,
            document_id=doc_id,
            version_number=1,
            version_label="v1",
            storage_key=f"k/{uuid4()}",
            original_filename="pub.txt",
            mime_type="text/plain",
            size_bytes=10,
            source_file_sha256="a" * 64,
            processing_status=KnowledgeProcessingStatus.INDEXED,
            extracted_text="text",
            extracted_text_sha256="b" * 64,
        )
        session.add(ver)
        await session.flush()

        doc.current_version_id = ver_id
        doc.status = KnowledgeDocumentStatus.PUBLISHED
        doc.published_version_id = ver_id

        event = KnowledgeDocumentPublicationEvent(
            id=event_id,
            workspace_id=ws_id,
            knowledge_base_id=kb_id,
            document_id=doc_id,
            version_id=ver_id,
            actor_user_id=None,
            event_type="published",
            previous_status="draft",
            new_status="published",
        )
        session.add(event)
        await session.commit()

    # 1. Published version cannot be hard-deleted while referenced (RESTRICT)
    async with pg_session_factory() as session:
        ver_row = await session.get(KnowledgeDocumentVersion, ver_id)
        assert ver_row is not None
        await session.delete(ver_row)
        with pytest.raises(IntegrityError):
            await session.commit()
        await session.rollback()

    # 2. PUBLISHED status with NULL published_version_id is rejected
    async with pg_session_factory() as session:
        doc_row = await session.get(KnowledgeDocument, doc_id)
        assert doc_row is not None
        doc_row.published_version_id = None
        with pytest.raises(IntegrityError):
            await session.commit()
        await session.rollback()

    # 3. Audit event cannot be updated or deleted (append-only trigger)
    async with pg_session_factory() as session:
        with pytest.raises(DBAPIError):
            await session.execute(
                text(
                    "UPDATE knowledge_document_publication_events "
                    "SET event_type = 'archived' WHERE id = :id"
                ),
                {"id": event_id},
            )
        await session.rollback()

    async with pg_session_factory() as session:
        with pytest.raises(DBAPIError):
            await session.execute(
                text(
                    "DELETE FROM knowledge_document_publication_events WHERE id = :id"
                ),
                {"id": event_id},
            )
        await session.rollback()

    # 4. Audit event survives source workspace deletion
    async with pg_session_factory() as session:
        doc_row = await session.get(KnowledgeDocument, doc_id)
        assert doc_row is not None
        doc_row.status = KnowledgeDocumentStatus.ARCHIVED
        doc_row.published_version_id = None
        await session.commit()

    async with pg_session_factory() as session:
        ws_row = await session.get(Workspace, ws_id)
        assert ws_row is not None
        await session.delete(ws_row)
        await session.commit()

    async with pg_session_factory() as session:
        surviving = await session.get(KnowledgeDocumentPublicationEvent, event_id)
        assert surviving is not None
        assert surviving.document_id == doc_id


@pytest.mark.migration
def test_migration_upgrade_downgrade_and_preflight_on_migration_db() -> None:
    import asyncio
    import subprocess
    import sys

    mig_url = _get_migration_url()
    if not mig_url:
        pytest.skip("SUPPORTFLOW_MIGRATION_DATABASE_URL is not set")

    env = os.environ.copy()
    env["DATABASE_URL"] = mig_url
    env["MIGRATION_DATABASE_URL"] = mig_url

    async def _assert_migration_db_identity() -> None:
        engine = create_async_engine(mig_url, echo=False)
        try:
            async with engine.connect() as conn:
                db_name = await conn.scalar(text("SELECT current_database()"))
                assert db_name == "supportflow_migration_test", (
                    f"Refusing destructive migration on {db_name!r}"
                )
        finally:
            await engine.dispose()

    def _run_alembic(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "alembic", *args],
            cwd=BACKEND_DIR,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

    asyncio.run(_assert_migration_db_identity())

    try:
        # 1. Downgrade to parent 8a3c1f4e9b2d and verify objects removed
        res_down = _run_alembic("downgrade", "8a3c1f4e9b2d")
        assert res_down.returncode == 0, res_down.stderr

        async def _verify_downgraded() -> None:
            engine = create_async_engine(mig_url, echo=False)
            try:
                async with engine.connect() as conn:
                    cols = {
                        r[0]
                        for r in (
                            await conn.execute(
                                text(
                                    "SELECT column_name FROM information_schema.columns "
                                    "WHERE table_name = 'knowledge_documents'"
                                )
                            )
                        ).all()
                    }
                    assert "published_version_id" not in cols
                    assert "revision" not in cols
                    tbl = await conn.scalar(
                        text(
                            "SELECT to_regclass('public.knowledge_document_publication_events')"
                        )
                    )
                    assert tbl is None
            finally:
                await engine.dispose()

        asyncio.run(_verify_downgraded())

        # 2. Seed valid legacy PUBLISHED doc + exceptional PUBLISHED doc, verify fail-closed preflight
        ws_id = uuid4()
        kb_id = uuid4()
        doc_valid_id = uuid4()
        ver_valid_id = uuid4()
        doc_bad_id = uuid4()
        ver_bad_id = uuid4()

        async def _seed_legacy_rows() -> None:
            engine = create_async_engine(mig_url, echo=False)
            try:
                async with engine.begin() as conn:
                    await conn.execute(
                        text(
                            "INSERT INTO workspaces (id, name, slug) VALUES (:id, :name, :slug)"
                        ),
                        {"id": ws_id, "name": "Mig WS", "slug": f"mig-ws-{ws_id}"},
                    )
                    await conn.execute(
                        text(
                            "INSERT INTO knowledge_bases (id, workspace_id, name, slug, is_default) "
                            "VALUES (:id, :ws, :name, :slug, false)"
                        ),
                        {
                            "id": kb_id,
                            "ws": ws_id,
                            "name": "Mig KB",
                            "slug": f"mig-kb-{kb_id}",
                        },
                    )
                    await conn.execute(
                        text(
                            "INSERT INTO knowledge_documents "
                            "(id, workspace_id, knowledge_base_id, display_id, title, slug, category, status) "
                            "VALUES (:id, :ws, :kb, :did, :title, :slug, 'general', 'published')"
                        ),
                        {
                            "id": doc_valid_id,
                            "ws": ws_id,
                            "kb": kb_id,
                            "did": "MIG-1",
                            "title": "Valid Legacy",
                            "slug": f"mig-1-{doc_valid_id}",
                        },
                    )
                    await conn.execute(
                        text(
                            "INSERT INTO knowledge_document_versions "
                            "(id, workspace_id, document_id, version_number, version_label, source_type, "
                            "storage_key, original_filename, mime_type, size_bytes, source_file_sha256, "
                            "extracted_text, extracted_text_sha256, processing_status) "
                            "VALUES (:id, :ws, :doc, 1, 'v1', 'editor', :sk, 'a.txt', 'text/plain', 10, "
                            ":s1, 'text', :s2, 'indexed')"
                        ),
                        {
                            "id": ver_valid_id,
                            "ws": ws_id,
                            "doc": doc_valid_id,
                            "sk": f"k/{ver_valid_id}",
                            "s1": "a" * 64,
                            "s2": "b" * 64,
                        },
                    )
                    await conn.execute(
                        text(
                            "UPDATE knowledge_documents SET current_version_id = :ver WHERE id = :doc"
                        ),
                        {"ver": ver_valid_id, "doc": doc_valid_id},
                    )
                    await conn.execute(
                        text(
                            "INSERT INTO knowledge_documents "
                            "(id, workspace_id, knowledge_base_id, display_id, title, slug, category, status) "
                            "VALUES (:id, :ws, :kb, :did, :title, :slug, 'general', 'published')"
                        ),
                        {
                            "id": doc_bad_id,
                            "ws": ws_id,
                            "kb": kb_id,
                            "did": "MIG-2",
                            "title": "Bad Legacy",
                            "slug": f"mig-2-{doc_bad_id}",
                        },
                    )
                    await conn.execute(
                        text(
                            "INSERT INTO knowledge_document_versions "
                            "(id, workspace_id, document_id, version_number, version_label, source_type, "
                            "storage_key, original_filename, mime_type, size_bytes, source_file_sha256, "
                            "extracted_text, extracted_text_sha256, processing_status) "
                            "VALUES (:id, :ws, :doc, 1, 'v1', 'editor', :sk, 'b.txt', 'text/plain', 10, "
                            ":s1, 'text', :s2, 'pending')"
                        ),
                        {
                            "id": ver_bad_id,
                            "ws": ws_id,
                            "doc": doc_bad_id,
                            "sk": f"k/{ver_bad_id}",
                            "s1": "a" * 64,
                            "s2": "b" * 64,
                        },
                    )
                    await conn.execute(
                        text(
                            "UPDATE knowledge_documents SET current_version_id = :ver WHERE id = :doc"
                        ),
                        {"ver": ver_bad_id, "doc": doc_bad_id},
                    )
            finally:
                await engine.dispose()

        asyncio.run(_seed_legacy_rows())

        # Preflight must fail closed on doc_bad_id
        res_fail = _run_alembic("upgrade", "9b4d2e7a1c3f")
        assert res_fail.returncode != 0
        assert str(doc_bad_id) in (res_fail.stderr + res_fail.stdout)

        # Remove exceptional row, then upgrade must succeed and backfill doc_valid_id
        async def _remove_bad_row() -> None:
            engine = create_async_engine(mig_url, echo=False)
            try:
                async with engine.begin() as conn:
                    await conn.execute(
                        text("DELETE FROM knowledge_documents WHERE id = :doc"),
                        {"doc": doc_bad_id},
                    )
            finally:
                await engine.dispose()

        asyncio.run(_remove_bad_row())

        res_up = _run_alembic("upgrade", "9b4d2e7a1c3f")
        assert res_up.returncode == 0, res_up.stderr

        async def _verify_upgraded_and_backfill() -> None:
            engine = create_async_engine(mig_url, echo=False)
            try:
                async with engine.begin() as conn:
                    row = (
                        await conn.execute(
                            text(
                                "SELECT published_version_id, published_at, published_by_user_id, revision "
                                "FROM knowledge_documents WHERE id = :doc"
                            ),
                            {"doc": doc_valid_id},
                        )
                    ).one()
                    assert row.published_version_id == ver_valid_id
                    assert row.published_at is None
                    assert row.published_by_user_id is None
                    assert row.revision == 1
                    await conn.execute(
                        text(
                            "UPDATE knowledge_documents SET status = 'archived', published_version_id = NULL "
                            "WHERE id = :doc"
                        ),
                        {"doc": doc_valid_id},
                    )
                    await conn.execute(
                        text("DELETE FROM workspaces WHERE id = :ws"),
                        {"ws": ws_id},
                    )
            finally:
                await engine.dispose()

        asyncio.run(_verify_upgraded_and_backfill())
    finally:
        _restore_migration_db_to_head(mig_url, _run_alembic)


def _restore_migration_db_to_head(mig_url: str, run_alembic) -> None:
    """Restore supportflow_migration_test to head and verify revision and privileges."""
    import asyncio

    async def _verify_final_state() -> None:
        engine = create_async_engine(mig_url, echo=False)
        try:
            async with engine.connect() as conn:
                db_name = await conn.scalar(text("SELECT current_database()"))
                assert db_name == "supportflow_migration_test", (
                    f"Refusing destructive migration on {db_name!r}"
                )
                version_num = await conn.scalar(
                    text("SELECT version_num FROM alembic_version")
                )
                assert version_num == "c3e8a1b4d9f2", (
                    f"Expected final Alembic revision 'c3e8a1b4d9f2', got {version_num!r}"
                )
                row = (
                    await conn.execute(
                        text(
                            "SELECT "
                            "has_table_privilege('supportflow_app', 'public.knowledge_document_publication_events', 'SELECT') AS can_select, "
                            "has_table_privilege('supportflow_app', 'public.knowledge_document_publication_events', 'INSERT') AS can_insert, "
                            "has_table_privilege('supportflow_app', 'public.knowledge_document_publication_events', 'UPDATE') AS can_update, "
                            "has_table_privilege('supportflow_app', 'public.knowledge_document_publication_events', 'DELETE') AS can_delete, "
                            "has_table_privilege('supportflow_app', 'public.knowledge_document_publication_events', 'TRUNCATE') AS can_truncate"
                        )
                    )
                ).one()
                assert (
                    bool(row.can_select),
                    bool(row.can_insert),
                    bool(row.can_update),
                    bool(row.can_delete),
                    bool(row.can_truncate),
                ) == (True, True, False, False, False), (
                    "Unexpected final privileges on public.knowledge_document_publication_events"
                )
        finally:
            await engine.dispose()

    res_restore = run_alembic("upgrade", "head")
    assert res_restore.returncode == 0, (
        f"Failed to restore migration DB to head: {res_restore.stderr or res_restore.stdout}"
    )
    asyncio.run(_verify_final_state())


@pytest.mark.migration
def test_publication_audit_privilege_hardening_upgrade_and_downgrade() -> None:
    """Verify c3e8a1b4d9f2 revokes UPDATE/DELETE/TRUNCATE on upgrade and restores UPDATE/DELETE on downgrade."""
    import asyncio
    import subprocess
    import sys

    mig_url = _get_migration_url()
    if not mig_url:
        pytest.skip("SUPPORTFLOW_MIGRATION_DATABASE_URL is not set")

    env = os.environ.copy()
    env["DATABASE_URL"] = mig_url
    env["MIGRATION_DATABASE_URL"] = mig_url

    async def _assert_migration_db_identity() -> None:
        engine = create_async_engine(mig_url, echo=False)
        try:
            async with engine.connect() as conn:
                db_name = await conn.scalar(text("SELECT current_database()"))
                assert db_name == "supportflow_migration_test", (
                    f"Refusing destructive migration on {db_name!r}"
                )
        finally:
            await engine.dispose()

    def _run_alembic(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "alembic", *args],
            cwd=BACKEND_DIR,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

    async def _fetch_app_privileges() -> dict[str, bool]:
        engine = create_async_engine(mig_url, echo=False)
        try:
            async with engine.connect() as conn:
                row = (
                    await conn.execute(
                        text(
                            "SELECT "
                            "has_table_privilege('supportflow_app', 'public.knowledge_document_publication_events', 'SELECT') AS can_select, "
                            "has_table_privilege('supportflow_app', 'public.knowledge_document_publication_events', 'INSERT') AS can_insert, "
                            "has_table_privilege('supportflow_app', 'public.knowledge_document_publication_events', 'UPDATE') AS can_update, "
                            "has_table_privilege('supportflow_app', 'public.knowledge_document_publication_events', 'DELETE') AS can_delete, "
                            "has_table_privilege('supportflow_app', 'public.knowledge_document_publication_events', 'TRUNCATE') AS can_truncate"
                        )
                    )
                ).one()
                return {
                    "SELECT": bool(row.can_select),
                    "INSERT": bool(row.can_insert),
                    "UPDATE": bool(row.can_update),
                    "DELETE": bool(row.can_delete),
                    "TRUNCATE": bool(row.can_truncate),
                }
        finally:
            await engine.dispose()

    asyncio.run(_assert_migration_db_identity())

    try:
        res_up = _run_alembic("upgrade", "c3e8a1b4d9f2")
        assert res_up.returncode == 0, res_up.stderr
        assert asyncio.run(_fetch_app_privileges()) == {
            "SELECT": True,
            "INSERT": True,
            "UPDATE": False,
            "DELETE": False,
            "TRUNCATE": False,
        }

        res_down = _run_alembic("downgrade", "9b4d2e7a1c3f")
        assert res_down.returncode == 0, res_down.stderr
        assert asyncio.run(_fetch_app_privileges()) == {
            "SELECT": True,
            "INSERT": True,
            "UPDATE": True,
            "DELETE": True,
            "TRUNCATE": False,
        }
    finally:
        _restore_migration_db_to_head(mig_url, _run_alembic)
