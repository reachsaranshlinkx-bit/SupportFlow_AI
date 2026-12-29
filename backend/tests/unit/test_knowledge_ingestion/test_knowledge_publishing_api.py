"""Unit tests for Batch 6C-3 publishing API schemas and error mapping."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.api.knowledge_documents import (
    archive_knowledge_document_endpoint,
    publish_knowledge_document_endpoint,
    return_knowledge_document_to_draft_endpoint,
    unpublish_knowledge_document_endpoint,
)
from app.schemas.knowledge import (
    KnowledgeDocumentPublishRequest,
    KnowledgeDocumentTransitionRequest,
)
from app.services.knowledge_publishing import (
    InvalidPublishingTransitionError,
    PublishingConflictError,
    PublishingTargetNotFoundError,
    PublishingTransitionResult,
)


def test_publishing_request_schemas_strict_validation() -> None:
    vid = uuid4()
    req_pub = KnowledgeDocumentPublishRequest(
        expected_version_id=vid, expected_revision=1
    )
    assert req_pub.expected_version_id == vid
    assert req_pub.expected_revision == 1

    with pytest.raises(ValidationError):
        KnowledgeDocumentPublishRequest(expected_version_id=vid, expected_revision=True)  # type: ignore[arg-type]

    with pytest.raises(ValidationError):
        KnowledgeDocumentPublishRequest(
            expected_version_id=vid,
            expected_revision=1,
            extra_field="x",  # type: ignore[call-arg]
        )

    with pytest.raises(ValidationError):
        KnowledgeDocumentTransitionRequest(expected_revision=0)

    with pytest.raises(ValidationError):
        KnowledgeDocumentTransitionRequest(expected_revision=False)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_publishing_endpoints_derive_actor_from_context_and_map_errors() -> None:
    ws_id = uuid4()
    kb_id = uuid4()
    doc_id = uuid4()
    ver_id = uuid4()
    actor_id = uuid4()

    req = MagicMock()
    req.app.state = SimpleNamespace(session_factory=MagicMock())
    ctx = SimpleNamespace(
        workspace=SimpleNamespace(id=ws_id),
        user=SimpleNamespace(id=actor_id),
    )

    expected_res = PublishingTransitionResult(
        document_id=doc_id,
        workspace_id=ws_id,
        knowledge_base_id=kb_id,
        status="published",
        current_version_id=ver_id,
        published_version_id=ver_id,
        revision=2,
        idempotent=False,
    )

    with patch(
        "app.api.knowledge_documents.publish_knowledge_document",
        new=AsyncMock(return_value=expected_res),
    ) as mock_pub:
        resp = await publish_knowledge_document_endpoint(
            request=req,
            kb_id=kb_id,
            document_id=doc_id,
            payload=KnowledgeDocumentPublishRequest(
                expected_version_id=ver_id, expected_revision=1
            ),
            context=ctx,  # type: ignore[arg-type]
        )
    assert resp.status == "published"
    assert mock_pub.await_args is not None
    assert mock_pub.await_args.kwargs["actor_user_id"] == actor_id

    for err, expected_code in (
        (PublishingTargetNotFoundError("not found"), 404),
        (PublishingConflictError("stale"), 409),
        (InvalidPublishingTransitionError("invalid"), 409),
    ):
        with (
            patch(
                "app.api.knowledge_documents.unpublish_knowledge_document",
                new=AsyncMock(side_effect=err),
            ),
            pytest.raises(HTTPException) as exc_info,
        ):
            await unpublish_knowledge_document_endpoint(
                request=req,
                kb_id=kb_id,
                document_id=doc_id,
                payload=KnowledgeDocumentTransitionRequest(expected_revision=1),
                context=ctx,  # type: ignore[arg-type]
            )
        assert exc_info.value.status_code == expected_code

    with (
        patch(
            "app.api.knowledge_documents.archive_knowledge_document",
            new=AsyncMock(side_effect=PublishingConflictError("stale")),
        ),
        pytest.raises(HTTPException) as exc_arch,
    ):
        await archive_knowledge_document_endpoint(
            request=req,
            kb_id=kb_id,
            document_id=doc_id,
            payload=KnowledgeDocumentTransitionRequest(expected_revision=1),
            context=ctx,  # type: ignore[arg-type]
        )
    assert exc_arch.value.status_code == 409

    with (
        patch(
            "app.api.knowledge_documents.return_knowledge_document_to_draft",
            new=AsyncMock(side_effect=InvalidPublishingTransitionError("bad")),
        ),
        pytest.raises(HTTPException) as exc_ret,
    ):
        await return_knowledge_document_to_draft_endpoint(
            request=req,
            kb_id=kb_id,
            document_id=doc_id,
            payload=KnowledgeDocumentTransitionRequest(expected_revision=1),
            context=ctx,  # type: ignore[arg-type]
        )
    assert exc_ret.value.status_code == 409
