"""PostgreSQL integration tests for Batch 6C-3 publishing API endpoints."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.api.deps import get_current_user
from app.api.knowledge_documents import router as knowledge_documents_router
from app.core.permissions import WorkspaceRole
from app.db.session import get_db_session
from app.models.knowledge import (
    KnowledgeBase,
    KnowledgeDocument,
    KnowledgeDocumentPublicationEvent,
    KnowledgeDocumentStatus,
    KnowledgeDocumentVersion,
    KnowledgeProcessingStatus,
)
from app.models.membership import MembershipStatus, WorkspaceMembership
from app.models.user import User
from app.models.workspace import Workspace
from tests.db_utils import get_validated_test_database_url

pytestmark = pytest.mark.integration


@pytest_asyncio.fixture
async def pg_session_factory() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    database_url = get_validated_test_database_url(
        "SUPPORTFLOW_MIGRATION_DATABASE_URL",
        expected_db="supportflow_migration_test",
    )
    engine = create_async_engine(database_url, echo=False, poolclass=NullPool)
    cleanup_ws_ids: list[UUID] = []
    cleanup_user_ids: list[UUID] = []

    try:
        async with engine.connect() as conn:
            db_name = await conn.scalar(text("SELECT current_database()"))
            assert db_name == "supportflow_migration_test"
            revisions = (
                (await conn.execute(text("SELECT version_num FROM alembic_version")))
                .scalars()
                .all()
            )
            assert revisions == ["c3e8a1b4d9f2"]

        factory = async_sessionmaker(engine, expire_on_commit=False)
        factory._cleanup_ws_ids = cleanup_ws_ids  # type: ignore[attr-defined]
        factory._cleanup_user_ids = cleanup_user_ids  # type: ignore[attr-defined]

        try:
            yield factory
        finally:
            async with factory() as s:
                cleanup_db_name = await s.scalar(text("SELECT current_database()"))
                if cleanup_db_name != "supportflow_migration_test":
                    raise RuntimeError(
                        f"CRITICAL SAFETY VIOLATION: Refusing cleanup on '{cleanup_db_name}' "
                        "instead of 'supportflow_migration_test'."
                    )

                for ws_id in cleanup_ws_ids:
                    await s.execute(
                        text(
                            "UPDATE knowledge_documents SET status='archived', "
                            "published_version_id=NULL, current_version_id=NULL, "
                            "published_at=NULL, published_by_user_id=NULL "
                            "WHERE workspace_id=:ws_id"
                        ),
                        {"ws_id": ws_id},
                    )
                    await s.execute(
                        text(
                            "DELETE FROM knowledge_document_versions WHERE workspace_id=:ws_id"
                        ),
                        {"ws_id": ws_id},
                    )
                    await s.execute(
                        text(
                            "DELETE FROM knowledge_documents WHERE workspace_id=:ws_id"
                        ),
                        {"ws_id": ws_id},
                    )
                    await s.execute(
                        text("DELETE FROM knowledge_bases WHERE workspace_id=:ws_id"),
                        {"ws_id": ws_id},
                    )
                    await s.execute(
                        text(
                            "DELETE FROM workspace_memberships WHERE workspace_id=:ws_id"
                        ),
                        {"ws_id": ws_id},
                    )
                    await s.execute(
                        text("DELETE FROM workspaces WHERE id=:ws_id"),
                        {"ws_id": ws_id},
                    )
                for uid in cleanup_user_ids:
                    await s.execute(
                        text("DELETE FROM users WHERE id=:uid"),
                        {"uid": uid},
                    )
                await s.commit()
    finally:
        await engine.dispose()


async def _seed_workspace_with_roles(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> dict[str, Any]:
    ws_id = uuid4()
    kb_id = uuid4()
    doc_id = uuid4()
    ver_id = uuid4()

    owner_id, admin_id, agent_id, viewer_id = uuid4(), uuid4(), uuid4(), uuid4()
    if hasattr(pg_session_factory, "_cleanup_ws_ids"):
        pg_session_factory._cleanup_ws_ids.append(ws_id)  # type: ignore[attr-defined]
    if hasattr(pg_session_factory, "_cleanup_user_ids"):
        pg_session_factory._cleanup_user_ids.extend(
            [owner_id, admin_id, agent_id, viewer_id]
        )  # type: ignore[attr-defined]

    async with pg_session_factory() as session:
        users = {}
        for role_name, uid in (
            ("owner", owner_id),
            ("admin", admin_id),
            ("agent", agent_id),
            ("viewer", viewer_id),
        ):
            u = User(
                id=uid,
                email=f"pub-api-{role_name}-{uid}@example.com",
                hashed_password="x",
                full_name=role_name.title(),
                is_active=True,
                is_verified=True,
            )
            users[role_name] = u
            session.add(u)

        ws = Workspace(id=ws_id, name="Pub API WS", slug=f"pub-api-ws-{ws_id}")
        kb = KnowledgeBase(
            id=kb_id, workspace_id=ws_id, name="Pub API KB", slug=f"pub-api-kb-{kb_id}"
        )
        doc = KnowledgeDocument(
            id=doc_id,
            workspace_id=ws_id,
            knowledge_base_id=kb_id,
            display_id="PAPI-1",
            title="Pub API Doc",
            slug=f"pub-api-doc-{uuid4().hex[:8]}",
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
            storage_key=f"k/{ver_id}",
            original_filename="papi.txt",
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

        for role_enum, uid in (
            (WorkspaceRole.OWNER, owner_id),
            (WorkspaceRole.ADMIN, admin_id),
            (WorkspaceRole.AGENT, agent_id),
            (WorkspaceRole.VIEWER, viewer_id),
        ):
            session.add(
                WorkspaceMembership(
                    workspace_id=ws_id,
                    user_id=uid,
                    role=role_enum,
                    status=MembershipStatus.ACTIVE,
                )
            )
        await session.commit()

    return {
        "ws_id": ws_id,
        "kb_id": kb_id,
        "doc_id": doc_id,
        "ver_id": ver_id,
        "users": users,
    }


@pytest.mark.asyncio
async def test_publishing_api_lifecycle_and_rbac_in_postgres(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    seeded = await _seed_workspace_with_roles(pg_session_factory)
    ws_id = seeded["ws_id"]
    kb_id = seeded["kb_id"]
    doc_id = seeded["doc_id"]
    ver_id = seeded["ver_id"]
    users = seeded["users"]

    app = FastAPI()
    app.state.session_factory = pg_session_factory
    app.include_router(knowledge_documents_router, prefix="/api/v1/workspaces")

    async def _override_get_db() -> AsyncIterator[AsyncSession]:
        async with pg_session_factory() as s:
            yield s

    active_user = users["viewer"]
    app.dependency_overrides[get_db_session] = _override_get_db
    app.dependency_overrides[get_current_user] = lambda: active_user

    base = f"/api/v1/workspaces/{ws_id}/knowledge-bases/{kb_id}/documents/{doc_id}"
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        # 1. VIEWER and AGENT cannot publish (403)
        for role_name in ("viewer", "agent"):
            active_user = users[role_name]
            res_forbid = await client.post(
                f"{base}/publish",
                json={"expected_version_id": str(ver_id), "expected_revision": 1},
            )
            assert res_forbid.status_code == 403

        # 1b. Verify detail endpoint exposes initial revision=1 and null publishing metadata
        res_detail_draft = await client.get(base)
        assert res_detail_draft.status_code == 200
        assert res_detail_draft.json()["revision"] == 1
        assert res_detail_draft.json()["published_version_id"] is None
        assert res_detail_draft.json()["published_at"] is None
        assert res_detail_draft.json()["published_by_user_id"] is None

        # 2. ADMIN publishes (200)
        active_user = users["admin"]
        res_pub = await client.post(
            f"{base}/publish",
            json={"expected_version_id": str(ver_id), "expected_revision": 1},
        )
        assert res_pub.status_code == 200, res_pub.text
        assert res_pub.json()["status"] == "published"
        assert res_pub.json()["published_version_id"] == str(ver_id)
        assert res_pub.json()["revision"] == 2

        # 2b. Verify detail endpoint exposes updated revision, published_version_id, published_at, published_by_user_id
        res_detail_pub = await client.get(base)
        assert res_detail_pub.status_code == 200
        assert res_detail_pub.json()["revision"] == 2
        assert res_detail_pub.json()["published_version_id"] == str(ver_id)
        assert res_detail_pub.json()["published_at"] is not None
        assert res_detail_pub.json()["published_by_user_id"] == str(users["admin"].id)

        # 3. Stale revision -> 409
        res_stale = await client.post(
            f"{base}/unpublish",
            json={"expected_revision": 1},
        )
        assert res_stale.status_code == 409

        # 4. OWNER unpublishes (200)
        active_user = users["owner"]
        res_unpub = await client.post(
            f"{base}/unpublish",
            json={"expected_revision": 2},
        )
        assert res_unpub.status_code == 200
        assert res_unpub.json()["status"] == "draft"
        assert res_unpub.json()["published_version_id"] is None
        assert res_unpub.json()["revision"] == 3

        # 5. Wrong document -> 404
        res_404 = await client.post(
            f"/api/v1/workspaces/{ws_id}/knowledge-bases/{kb_id}/documents/{uuid4()}/archive",
            json={"expected_revision": 3},
        )
        assert res_404.status_code == 404

        # 6. Archive (200), then cannot publish from ARCHIVED (409)
        res_arch = await client.post(
            f"{base}/archive",
            json={"expected_revision": 3},
        )
        assert res_arch.status_code == 200
        assert res_arch.json()["status"] == "archived"
        assert res_arch.json()["revision"] == 4

        res_invalid = await client.post(
            f"{base}/publish",
            json={"expected_version_id": str(ver_id), "expected_revision": 4},
        )
        assert res_invalid.status_code == 409

    # 7. Verify durable audit events
    async with pg_session_factory() as session:
        events = (
            await session.scalars(
                select(KnowledgeDocumentPublicationEvent)
                .where(KnowledgeDocumentPublicationEvent.document_id == doc_id)
                .order_by(KnowledgeDocumentPublicationEvent.created_at.asc())
            )
        ).all()
        assert [e.event_type for e in events] == [
            "published",
            "unpublished",
            "archived",
        ]
        assert events[0].actor_user_id == users["admin"].id
        assert events[1].actor_user_id == users["owner"].id
        assert events[2].actor_user_id == users["owner"].id


@pytest.mark.asyncio
async def test_return_to_draft_and_failed_transition_atomicity_in_postgres(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    seeded = await _seed_workspace_with_roles(pg_session_factory)
    ws_id = seeded["ws_id"]
    kb_id = seeded["kb_id"]
    doc_id = seeded["doc_id"]
    users = seeded["users"]

    async with pg_session_factory() as session:
        doc = await session.get(KnowledgeDocument, doc_id)
        assert doc is not None
        doc.status = KnowledgeDocumentStatus.UNDER_REVIEW
        await session.commit()

    app = FastAPI()
    app.state.session_factory = pg_session_factory
    app.include_router(knowledge_documents_router, prefix="/api/v1/workspaces")

    async def _override_get_db() -> AsyncIterator[AsyncSession]:
        async with pg_session_factory() as s:
            yield s

    active_user = users["admin"]
    app.dependency_overrides[get_db_session] = _override_get_db
    app.dependency_overrides[get_current_user] = lambda: active_user

    base = f"/api/v1/workspaces/{ws_id}/knowledge-bases/{kb_id}/documents/{doc_id}"
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        # 1. Incorrect expected_version_id -> 409, state and audit count unchanged
        res_bad_ver = await client.post(
            f"{base}/publish",
            json={"expected_version_id": str(uuid4()), "expected_revision": 1},
        )
        assert res_bad_ver.status_code == 409

        async with pg_session_factory() as session:
            doc = await session.get(KnowledgeDocument, doc_id)
            assert doc is not None
            assert doc.status == KnowledgeDocumentStatus.UNDER_REVIEW
            assert doc.revision == 1
            assert doc.published_version_id is None
            events = (
                await session.scalars(
                    select(KnowledgeDocumentPublicationEvent).where(
                        KnowledgeDocumentPublicationEvent.document_id == doc_id
                    )
                )
            ).all()
            assert events == []

        # 2. Invalid transition (unpublish from UNDER_REVIEW) -> 409, no new event
        res_invalid = await client.post(
            f"{base}/unpublish",
            json={"expected_revision": 1},
        )
        assert res_invalid.status_code == 409

        # 3. Successful return-to-draft -> 200, DRAFT, revision=2, returned_to_draft event
        res_ret = await client.post(
            f"{base}/return-to-draft",
            json={"expected_revision": 1},
        )
        assert res_ret.status_code == 200, res_ret.text
        assert res_ret.json()["status"] == "draft"
        assert res_ret.json()["revision"] == 2

    async with pg_session_factory() as session:
        doc = await session.get(KnowledgeDocument, doc_id)
        assert doc is not None
        assert doc.status == KnowledgeDocumentStatus.DRAFT
        assert doc.revision == 2
        events = (
            await session.scalars(
                select(KnowledgeDocumentPublicationEvent).where(
                    KnowledgeDocumentPublicationEvent.document_id == doc_id
                )
            )
        ).all()
        assert len(events) == 1
        assert events[0].event_type == "returned_to_draft"
        assert events[0].actor_user_id == users["admin"].id


@pytest.mark.asyncio
async def test_cross_workspace_publishing_isolation_in_postgres(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    seeded_a = await _seed_workspace_with_roles(pg_session_factory)
    seeded_b = await _seed_workspace_with_roles(pg_session_factory)

    app = FastAPI()
    app.state.session_factory = pg_session_factory
    app.include_router(knowledge_documents_router, prefix="/api/v1/workspaces")

    async def _override_get_db() -> AsyncIterator[AsyncSession]:
        async with pg_session_factory() as s:
            yield s

    app.dependency_overrides[get_db_session] = _override_get_db
    app.dependency_overrides[get_current_user] = lambda: seeded_b["users"]["owner"]

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        res = await client.post(
            f"/api/v1/workspaces/{seeded_a['ws_id']}/knowledge-bases/{seeded_a['kb_id']}"
            f"/documents/{seeded_a['doc_id']}/publish",
            json={
                "expected_version_id": str(seeded_a["ver_id"]),
                "expected_revision": 1,
            },
        )
        assert res.status_code == 404

    async with pg_session_factory() as session:
        doc_a = await session.get(KnowledgeDocument, seeded_a["doc_id"])
        assert doc_a is not None
        assert doc_a.status == KnowledgeDocumentStatus.DRAFT
        assert doc_a.revision == 1
        events = (
            await session.scalars(
                select(KnowledgeDocumentPublicationEvent).where(
                    KnowledgeDocumentPublicationEvent.document_id == seeded_a["doc_id"]
                )
            )
        ).all()
        assert events == []
