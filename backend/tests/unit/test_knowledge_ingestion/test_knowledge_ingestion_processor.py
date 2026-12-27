"""Offline unit tests for the real knowledge ingestion processor."""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest

import app.services.knowledge_ingestion_processor as proc_mod
from app.models.knowledge import (
    KnowledgeDocumentVersion,
    KnowledgeProcessingStatus,
    KnowledgeSourceType,
)
from app.services.embeddings import PermanentEmbeddingError, TransientEmbeddingError
from app.services.knowledge_extraction import (
    EmptyExtractedTextError,
    UnsupportedDocumentFormatError,
)
from app.services.knowledge_ingestion_processor import (
    _VersionSourceMetadata,
    process_knowledge_ingestion_job,
)
from app.services.knowledge_ingestion_worker import (
    ClaimedKnowledgeIngestionJob,
    PermanentIngestionError,
)
from app.services.storage.base import StorageBackend

pytestmark = pytest.mark.unit


def _make_claimed(
    *,
    workspace_id: UUID | None = None,
    document_id: UUID | None = None,
    version_id: UUID | None = None,
) -> ClaimedKnowledgeIngestionJob:
    return ClaimedKnowledgeIngestionJob(
        job_id=uuid4(),
        workspace_id=workspace_id or uuid4(),
        document_id=document_id or uuid4(),
        version_id=version_id or uuid4(),
        attempt_count=1,
        lease_token=uuid4(),
    )


class _FakeStorage(StorageBackend):
    def __init__(self, files: dict[str, bytes]) -> None:
        self._files = files

    async def put(self, chunks, *, namespace: str, storage_key=None, max_bytes=None):
        raise NotImplementedError

    async def open_read(
        self, storage_key: str, *, chunk_size: int = 1024 * 1024
    ) -> AsyncIterator[bytes]:
        data = self._files[storage_key]
        yield data

    async def delete(self, storage_key: str) -> None:
        self._files.pop(storage_key, None)

    async def exists(self, storage_key: str) -> bool:
        return storage_key in self._files


class _FakeEmbeddingProvider:
    def __init__(
        self,
        *,
        model: str = "text-embedding-3-small",
        dimensions: int = 1536,
        side_effect: Exception | None = None,
    ) -> None:
        self._model = model
        self._dimensions = dimensions
        self._side_effect = side_effect
        self.calls: list[list[str]] = []

    @property
    def model(self) -> str:
        return self._model

    @property
    def dimensions(self) -> int:
        return self._dimensions

    async def embed_texts(self, texts) -> list[list[float]]:
        self.calls.append(list(texts))
        if self._side_effect is not None:
            raise self._side_effect
        return [[0.01 * (i + 1)] * self._dimensions for i in range(len(texts))]

    async def aclose(self) -> None:
        return None


def _fake_session_factory_with_version(
    version: KnowledgeDocumentVersion | None,
):
    from datetime import UTC, datetime, timedelta
    from types import SimpleNamespace

    class _BeginCtx:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

    class _Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        def begin(self):
            return _BeginCtx()

        async def scalar(self, stmt):
            sql = str(stmt)
            if "clock_timestamp" in sql.lower():
                return datetime.now(UTC)
            if "knowledge_ingestion_jobs" in sql:
                return SimpleNamespace(
                    lease_expires_at=datetime.now(UTC) + timedelta(minutes=5)
                )
            return version

        async def execute(self, _stmt):
            return None

    return lambda: _Session()


class TestKnowledgeIngestionProcessorUnit:
    @pytest.mark.asyncio
    async def test_successful_extraction_chunking_embedding_and_atomic_persist(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        content = b"SupportFlow return policy allows returns within 30 days."
        sha = hashlib.sha256(content).hexdigest()
        claimed = _make_claimed()
        version = KnowledgeDocumentVersion(
            id=claimed.version_id,
            workspace_id=claimed.workspace_id,
            document_id=claimed.document_id,
            version_number=1,
            version_label="v1.0",
            source_type=KnowledgeSourceType.UPLOAD.value,
            storage_key="knowledge-documents/abc",
            original_filename="policy.txt",
            mime_type="text/plain",
            size_bytes=len(content),
            source_file_sha256=sha,
            processing_status=KnowledgeProcessingStatus.PENDING.value,
        )

        persisted: list[dict[str, object]] = []

        async def fake_persist(**kwargs: object) -> None:
            persisted.append(kwargs)

        monkeypatch.setattr(
            proc_mod, "_persist_ingestion_results_atomically", fake_persist
        )

        storage = _FakeStorage({"knowledge-documents/abc": content})
        provider = _FakeEmbeddingProvider()

        await process_knowledge_ingestion_job(
            claimed=claimed,
            session_factory=_fake_session_factory_with_version(version),  # type: ignore[arg-type]
            storage=storage,
            embedding_provider=provider,
            now=lambda: datetime(2026, 12, 24, 10, 0, tzinfo=UTC),
        )

        assert len(persisted) == 1
        call = persisted[0]
        chunks = call["chunks"]
        embeddings = call["embeddings"]
        assert len(chunks) == len(embeddings) == 1
        assert provider.calls == [[chunks[0].content]]
        assert call["embedding_model"] == "text-embedding-3-small"

    @pytest.mark.asyncio
    async def test_missing_version_or_ownership_mismatch_raises_permanent_error(
        self,
    ) -> None:
        claimed = _make_claimed()
        storage = _FakeStorage({})
        provider = _FakeEmbeddingProvider()

        with pytest.raises(PermanentIngestionError) as exc_info:
            await process_knowledge_ingestion_job(
                claimed=claimed,
                session_factory=_fake_session_factory_with_version(None),  # type: ignore[arg-type]
                storage=storage,
                embedding_provider=provider,
            )
        assert exc_info.value.error_code == "DocumentVersionNotFound"

    @pytest.mark.asyncio
    async def test_missing_source_file_raises_permanent_error(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        claimed = _make_claimed()
        meta = _VersionSourceMetadata(
            workspace_id=claimed.workspace_id,
            document_id=claimed.document_id,
            version_id=claimed.version_id,
            storage_key="knowledge-documents/missing",
            mime_type="text/plain",
            expected_sha256=None,
            expected_size_bytes=None,
        )
        monkeypatch.setattr(
            proc_mod, "_load_version_metadata", AsyncMock(return_value=meta)
        )

        with pytest.raises(PermanentIngestionError) as exc_info:
            await process_knowledge_ingestion_job(
                claimed=claimed,
                session_factory=_fake_session_factory_with_version(None),  # type: ignore[arg-type]
                storage=_FakeStorage({}),
                embedding_provider=_FakeEmbeddingProvider(),
            )
        assert exc_info.value.error_code == "SourceDocumentMissing"

    @pytest.mark.asyncio
    async def test_unsupported_legacy_doc_and_empty_text_propagate_permanent_errors(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        claimed = _make_claimed()
        doc_bytes = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
        meta_doc = _VersionSourceMetadata(
            workspace_id=claimed.workspace_id,
            document_id=claimed.document_id,
            version_id=claimed.version_id,
            storage_key="knowledge-documents/legacy",
            mime_type="application/msword",
            expected_sha256=hashlib.sha256(doc_bytes).hexdigest(),
            expected_size_bytes=len(doc_bytes),
        )
        monkeypatch.setattr(
            proc_mod, "_load_version_metadata", AsyncMock(return_value=meta_doc)
        )

        with pytest.raises(UnsupportedDocumentFormatError):
            await process_knowledge_ingestion_job(
                claimed=claimed,
                session_factory=_fake_session_factory_with_version(None),  # type: ignore[arg-type]
                storage=_FakeStorage({"knowledge-documents/legacy": doc_bytes}),
                embedding_provider=_FakeEmbeddingProvider(),
            )

        empty_bytes = b"   \n\t  "
        meta_empty = _VersionSourceMetadata(
            workspace_id=claimed.workspace_id,
            document_id=claimed.document_id,
            version_id=claimed.version_id,
            storage_key="knowledge-documents/empty",
            mime_type="text/plain",
            expected_sha256=hashlib.sha256(empty_bytes).hexdigest(),
            expected_size_bytes=len(empty_bytes),
        )
        monkeypatch.setattr(
            proc_mod, "_load_version_metadata", AsyncMock(return_value=meta_empty)
        )

        with pytest.raises(EmptyExtractedTextError):
            await process_knowledge_ingestion_job(
                claimed=claimed,
                session_factory=_fake_session_factory_with_version(None),  # type: ignore[arg-type]
                storage=_FakeStorage({"knowledge-documents/empty": empty_bytes}),
                embedding_provider=_FakeEmbeddingProvider(),
            )

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "exc",
        [
            PermanentEmbeddingError(
                "auth failed", error_code="OpenAIAuthenticationError"
            ),
            TransientEmbeddingError(
                "rate limit", error_code="OpenAIEmbeddingRateLimit"
            ),
            asyncio.CancelledError(),
        ],
    )
    async def test_embedding_errors_and_cancellation_propagate_cleanly(
        self,
        monkeypatch: pytest.MonkeyPatch,
        exc: BaseException,
    ) -> None:
        claimed = _make_claimed()
        txt_bytes = b"Valid content for embedding"
        meta = _VersionSourceMetadata(
            workspace_id=claimed.workspace_id,
            document_id=claimed.document_id,
            version_id=claimed.version_id,
            storage_key="knowledge-documents/ok",
            mime_type="text/plain",
            expected_sha256=hashlib.sha256(txt_bytes).hexdigest(),
            expected_size_bytes=len(txt_bytes),
        )
        monkeypatch.setattr(
            proc_mod, "_load_version_metadata", AsyncMock(return_value=meta)
        )

        with pytest.raises(type(exc)):
            await process_knowledge_ingestion_job(
                claimed=claimed,
                session_factory=_fake_session_factory_with_version(None),  # type: ignore[arg-type]
                storage=_FakeStorage({"knowledge-documents/ok": txt_bytes}),
                embedding_provider=_FakeEmbeddingProvider(side_effect=exc),  # type: ignore[arg-type]
            )


class TestAtomicPersistenceFencingAndOwnershipUnit:
    @pytest.mark.asyncio
    async def test_lease_expired_after_lock_acquired_raises_lease_lost_before_delete(
        self,
    ) -> None:
        from datetime import timedelta

        from app.models.knowledge_ingestion import (
            KnowledgeIngestionJob,
            KnowledgeIngestionJobStatus,
        )
        from app.services.knowledge_chunking import DocumentChunkData
        from app.services.knowledge_extraction import ExtractedDocumentResult
        from app.services.knowledge_ingestion_processor import (
            _persist_ingestion_results_atomically,
        )
        from app.services.knowledge_ingestion_worker import IngestionLeaseLostError

        claimed = _make_claimed()
        t0 = datetime(2026, 12, 24, 10, 0, tzinfo=UTC)
        job = KnowledgeIngestionJob(
            id=claimed.job_id,
            workspace_id=claimed.workspace_id,
            document_id=claimed.document_id,
            version_id=claimed.version_id,
            status=KnowledgeIngestionJobStatus.PROCESSING.value,
            attempt_count=1,
            lease_token=claimed.lease_token,
            lease_expires_at=t0 + timedelta(seconds=30),
            started_at=t0,
        )

        executed_stmts: list[object] = []

        class _FakeSession:
            def begin(self):
                return self

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return False

            async def scalar(self, stmt):
                executed_stmts.append(stmt)
                return job

            async def execute(self, stmt):
                executed_stmts.append(stmt)

        # Fresh clock after lock acquisition is past lease_expires_at
        expired_now = t0 + timedelta(seconds=31)
        extracted = ExtractedDocumentResult(
            raw_text="hi",
            normalized_text="hi",
            sha256="a" * 64,
            mime_type="text/plain",
            char_count=2,
        )
        chunks = [DocumentChunkData(0, "hi", 1, 2)]

        with pytest.raises(IngestionLeaseLostError, match="expired"):
            await _persist_ingestion_results_atomically(
                session_factory=lambda: _FakeSession(),  # type: ignore[arg-type]
                claimed=claimed,
                extracted=extracted,
                chunks=chunks,
                embeddings=[[0.1] * 1536],
                embedding_model="text-embedding-3-small",
                now=lambda: expired_now,
            )

        # Only the job lock SELECT ran; no DELETE or UPDATE occurred.
        assert len(executed_stmts) == 1

    @pytest.mark.asyncio
    async def test_soft_deleted_document_aborts_before_chunk_delete(self) -> None:
        from datetime import timedelta

        from app.models.knowledge_ingestion import (
            KnowledgeIngestionJob,
            KnowledgeIngestionJobStatus,
        )
        from app.services.knowledge_chunking import DocumentChunkData
        from app.services.knowledge_extraction import ExtractedDocumentResult
        from app.services.knowledge_ingestion_processor import (
            _persist_ingestion_results_atomically,
        )

        claimed = _make_claimed()
        t0 = datetime(2026, 12, 24, 10, 0, tzinfo=UTC)
        job = KnowledgeIngestionJob(
            id=claimed.job_id,
            workspace_id=claimed.workspace_id,
            document_id=claimed.document_id,
            version_id=claimed.version_id,
            status=KnowledgeIngestionJobStatus.PROCESSING.value,
            attempt_count=1,
            lease_token=claimed.lease_token,
            lease_expires_at=t0 + timedelta(seconds=60),
            started_at=t0,
        )
        scalar_calls = 0
        execute_calls = 0

        class _FakeSession:
            def begin(self):
                return self

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return False

            async def scalar(self, _stmt):
                nonlocal scalar_calls
                scalar_calls += 1
                if scalar_calls == 1:
                    return job
                return None  # KnowledgeDocument deleted

            async def execute(self, _stmt):
                nonlocal execute_calls
                execute_calls += 1

        extracted = ExtractedDocumentResult(
            raw_text="hi",
            normalized_text="hi",
            sha256="a" * 64,
            mime_type="text/plain",
            char_count=2,
        )
        with pytest.raises(PermanentIngestionError) as exc_info:
            await _persist_ingestion_results_atomically(
                session_factory=lambda: _FakeSession(),  # type: ignore[arg-type]
                claimed=claimed,
                extracted=extracted,
                chunks=[DocumentChunkData(0, "hi", 1, 2)],
                embeddings=[[0.1] * 1536],
                embedding_model="text-embedding-3-small",
                now=lambda: t0,
            )

        assert exc_info.value.error_code == "DocumentDeletedOrNotFound"
        assert execute_calls == 0

    @pytest.mark.asyncio
    async def test_oversized_storage_object_and_expected_size_mismatch_stop_streaming(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from app.services.knowledge_ingestion_processor import (
            _read_stored_document_bytes,
        )

        chunks_yielded = 0

        class _ChunkedStorage(_FakeStorage):
            async def open_read(
                self, storage_key: str, *, chunk_size: int = 1024 * 1024
            ) -> AsyncIterator[bytes]:
                nonlocal chunks_yielded
                for _ in range(5):
                    chunks_yielded += 1
                    yield b"x" * 100

        monkeypatch.setattr(proc_mod.settings, "DOCUMENT_STORAGE_MAX_FILE_BYTES", 150)
        meta_too_large = _VersionSourceMetadata(
            workspace_id=uuid4(),
            document_id=uuid4(),
            version_id=uuid4(),
            storage_key="knowledge-documents/big",
            mime_type="text/plain",
            expected_sha256=None,
            expected_size_bytes=None,
        )
        with pytest.raises(PermanentIngestionError) as exc_info:
            await _read_stored_document_bytes(
                storage=_ChunkedStorage({"knowledge-documents/big": b""}),
                metadata=meta_too_large,
            )
        assert exc_info.value.error_code == "SourceFileTooLarge"
        assert chunks_yielded == 2  # Stopped immediately on 2nd chunk (200 > 150)

        # Expected size mismatch
        chunks_yielded = 0
        monkeypatch.setattr(
            proc_mod.settings, "DOCUMENT_STORAGE_MAX_FILE_BYTES", 10_000
        )
        meta_mismatch = _VersionSourceMetadata(
            workspace_id=uuid4(),
            document_id=uuid4(),
            version_id=uuid4(),
            storage_key="knowledge-documents/mismatch",
            mime_type="text/plain",
            expected_sha256=None,
            expected_size_bytes=150,
        )
        with pytest.raises(PermanentIngestionError) as exc_info2:
            await _read_stored_document_bytes(
                storage=_ChunkedStorage({"knowledge-documents/mismatch": b""}),
                metadata=meta_mismatch,
            )
        assert exc_info2.value.error_code == "SourceFileSizeMismatch"
        assert chunks_yielded == 2

    @pytest.mark.asyncio
    async def test_missing_version_or_zero_row_update_raises_permanent_error(
        self,
    ) -> None:
        from datetime import timedelta

        from app.models.knowledge import KnowledgeDocument
        from app.models.knowledge_ingestion import (
            KnowledgeIngestionJob,
            KnowledgeIngestionJobStatus,
        )
        from app.services.knowledge_chunking import DocumentChunkData
        from app.services.knowledge_extraction import ExtractedDocumentResult
        from app.services.knowledge_ingestion_processor import (
            _persist_ingestion_results_atomically,
        )

        claimed = _make_claimed()
        t0 = datetime(2026, 12, 24, 10, 0, tzinfo=UTC)
        job = KnowledgeIngestionJob(
            id=claimed.job_id,
            workspace_id=claimed.workspace_id,
            document_id=claimed.document_id,
            version_id=claimed.version_id,
            status=KnowledgeIngestionJobStatus.PROCESSING.value,
            attempt_count=1,
            lease_token=claimed.lease_token,
            lease_expires_at=t0 + timedelta(seconds=60),
            started_at=t0,
        )
        doc = KnowledgeDocument(
            id=claimed.document_id,
            workspace_id=claimed.workspace_id,
            knowledge_base_id=uuid4(),
            display_id="DOC-1",
            title="T",
            slug="t",
            category="G",
        )
        extracted = ExtractedDocumentResult(
            raw_text="hi",
            normalized_text="hi",
            sha256="a" * 64,
            mime_type="text/plain",
            char_count=2,
        )

        # Case 1: Version missing during final persistence
        scalar_calls = 0

        class _MissingVerSession:
            def begin(self):
                return self

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return False

            async def scalar(self, _stmt):
                nonlocal scalar_calls
                scalar_calls += 1
                if scalar_calls == 1:
                    return job
                if scalar_calls == 2:
                    return doc
                return None

            async def execute(self, _stmt):
                return None

        with pytest.raises(PermanentIngestionError) as exc_info:
            await _persist_ingestion_results_atomically(
                session_factory=lambda: _MissingVerSession(),  # type: ignore[arg-type]
                claimed=claimed,
                extracted=extracted,
                chunks=[DocumentChunkData(0, "hi", 1, 2)],
                embeddings=[[0.1] * 1536],
                embedding_model="text-embedding-3-small",
                now=lambda: t0,
            )
        assert exc_info.value.error_code == "DocumentVersionNotFound"

        # Case 2: Version UPDATE ... RETURNING returns None (0 rows)
        scalar_calls = 0
        ver = KnowledgeDocumentVersion(
            id=claimed.version_id,
            workspace_id=claimed.workspace_id,
            document_id=claimed.document_id,
            version_number=1,
            version_label="v1",
            source_type=KnowledgeSourceType.UPLOAD.value,
            storage_key="knowledge-documents/k",
            original_filename="f.txt",
            mime_type="text/plain",
            size_bytes=2,
            source_file_sha256="a" * 64,
        )

        class _ZeroUpdateSession:
            def begin(self):
                return self

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return False

            def add_all(self, _objs):
                return None

            async def scalar(self, _stmt):
                nonlocal scalar_calls
                scalar_calls += 1
                if scalar_calls == 1:
                    return job
                if scalar_calls == 2:
                    return doc
                if scalar_calls == 3:
                    return ver
                return None  # UPDATE ... RETURNING returns None

            async def execute(self, _stmt):
                return None

        with pytest.raises(PermanentIngestionError) as exc_info2:
            await _persist_ingestion_results_atomically(
                session_factory=lambda: _ZeroUpdateSession(),  # type: ignore[arg-type]
                claimed=claimed,
                extracted=extracted,
                chunks=[DocumentChunkData(0, "hi", 1, 2)],
                embeddings=[[0.1] * 1536],
                embedding_model="text-embedding-3-small",
                now=lambda: t0,
            )
        assert exc_info2.value.error_code == "DocumentVersionUpdateFailed"

    @pytest.mark.asyncio
    @pytest.mark.parametrize("mismatch_field", ["workspace_id", "document_id"])
    async def test_mismatched_version_workspace_or_document_ownership_rejected(
        self,
        mismatch_field: str,
    ) -> None:
        from datetime import timedelta

        from sqlalchemy.dialects import postgresql

        from app.models.knowledge import KnowledgeDocument
        from app.models.knowledge_ingestion import (
            KnowledgeIngestionJob,
            KnowledgeIngestionJobStatus,
        )
        from app.services.knowledge_chunking import DocumentChunkData
        from app.services.knowledge_extraction import ExtractedDocumentResult
        from app.services.knowledge_ingestion_processor import (
            _persist_ingestion_results_atomically,
        )

        claimed = _make_claimed()
        t0 = datetime(2026, 12, 24, 10, 0, tzinfo=UTC)
        job = KnowledgeIngestionJob(
            id=claimed.job_id,
            workspace_id=claimed.workspace_id,
            document_id=claimed.document_id,
            version_id=claimed.version_id,
            status=KnowledgeIngestionJobStatus.PROCESSING.value,
            attempt_count=1,
            lease_token=claimed.lease_token,
            lease_expires_at=t0 + timedelta(seconds=60),
            started_at=t0,
        )
        doc = KnowledgeDocument(
            id=claimed.document_id,
            workspace_id=claimed.workspace_id,
            knowledge_base_id=uuid4(),
            display_id="DOC-1",
            title="T",
            slug="t",
            category="G",
        )
        # Mismatch only workspace_id OR only document_id independently.
        wrong_ver = KnowledgeDocumentVersion(
            id=claimed.version_id,
            workspace_id=(
                uuid4() if mismatch_field == "workspace_id" else claimed.workspace_id
            ),
            document_id=(
                uuid4() if mismatch_field == "document_id" else claimed.document_id
            ),
            version_number=1,
            version_label="v1",
            source_type=KnowledgeSourceType.UPLOAD.value,
            storage_key="knowledge-documents/k",
            original_filename="f.txt",
            mime_type="text/plain",
            size_bytes=2,
            source_file_sha256="a" * 64,
        )

        scalar_calls = 0
        execute_calls = 0
        add_all_calls = 0

        class _OwnershipCheckSession:
            def begin(self):
                return self

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return False

            def add_all(self, _objs):
                nonlocal add_all_calls
                add_all_calls += 1

            async def scalar(self, stmt):
                nonlocal scalar_calls
                scalar_calls += 1
                if scalar_calls == 1:
                    return job
                if scalar_calls == 2:
                    return doc
                compiled = stmt.compile(dialect=postgresql.dialect())
                params = compiled.params
                if (
                    wrong_ver.id == params["id_1"]
                    and wrong_ver.document_id == params["document_id_1"]
                    and wrong_ver.workspace_id == params["workspace_id_1"]
                ):
                    return wrong_ver
                return None

            async def execute(self, _stmt):
                nonlocal execute_calls
                execute_calls += 1

        extracted = ExtractedDocumentResult(
            raw_text="hi",
            normalized_text="hi",
            sha256="a" * 64,
            mime_type="text/plain",
            char_count=2,
        )
        with pytest.raises(PermanentIngestionError) as exc_info:
            await _persist_ingestion_results_atomically(
                session_factory=lambda: _OwnershipCheckSession(),  # type: ignore[arg-type]
                claimed=claimed,
                extracted=extracted,
                chunks=[DocumentChunkData(0, "hi", 1, 2)],
                embeddings=[[0.1] * 1536],
                embedding_model="text-embedding-3-small",
                now=lambda: t0,
            )

        assert exc_info.value.error_code == "DocumentVersionNotFound"
        assert execute_calls == 0
        assert add_all_calls == 0
        assert job.status == KnowledgeIngestionJobStatus.PROCESSING.value


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("bad_vector", "expected_code"),
    [
        ([0.1, 0.2], "InvalidEmbeddingDimensions"),
        ([True, 0.2, 0.3], "InvalidEmbeddingValues"),
        (["0.1", 0.2, 0.3], "InvalidEmbeddingValues"),
        ([float("nan"), 0.2, 0.3], "InvalidEmbeddingValues"),
        ([float("inf"), 0.2, 0.3], "InvalidEmbeddingValues"),
        ([float("-inf"), 0.2, 0.3], "InvalidEmbeddingValues"),
    ],
)
async def test_process_job_rejects_invalid_custom_provider_vectors(
    bad_vector: list[object],
    expected_code: str,
) -> None:
    """Processor must reject invalid vectors from custom/mock providers before persistence."""
    from datetime import UTC, datetime, timedelta
    from uuid import uuid4

    from app.models.knowledge import KnowledgeDocumentVersion, KnowledgeProcessingStatus
    from app.services.embeddings import PermanentEmbeddingError
    from app.services.knowledge_ingestion_processor import (
        process_knowledge_ingestion_job,
    )
    from app.services.knowledge_ingestion_worker import ClaimedKnowledgeIngestionJob

    class _CustomBadProvider:
        model = "custom-embed"
        dimensions = 3

        async def embed_texts(self, texts: list[str]) -> list[list[object]]:
            return [bad_vector for _ in texts]

    content = b"Hello world from SupportFlow."
    storage = _FakeStorage({"docs/test.txt": content})

    now = datetime(2026, 12, 27, 8, 0, tzinfo=UTC)
    ws_id = uuid4()
    doc_id = uuid4()
    ver_id = uuid4()
    job_id = uuid4()
    lease_token = uuid4()

    version = KnowledgeDocumentVersion(
        id=ver_id,
        workspace_id=ws_id,
        document_id=doc_id,
        version_number=1,
        version_label="v1",
        source_type="upload",
        storage_key="docs/test.txt",
        original_filename="test.txt",
        mime_type="text/plain",
        size_bytes=len(content),
        source_file_sha256=hashlib.sha256(content).hexdigest(),
        extracted_text="",
        extracted_text_sha256="b" * 64,
        processing_status=KnowledgeProcessingStatus.PENDING.value,
    )

    from types import SimpleNamespace

    fake_job = SimpleNamespace(
        id=job_id,
        workspace_id=ws_id,
        document_id=doc_id,
        version_id=ver_id,
        status="processing",
        lease_token=lease_token,
        lease_expires_at=now + timedelta(seconds=60),
    )

    class _FakeSession:
        async def scalar(self, stmt):
            sql = str(stmt)
            if "knowledge_ingestion_jobs" in sql:
                return fake_job
            return version

        async def execute(self, stmt):
            return None

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        def begin(self):
            return self

    claimed = ClaimedKnowledgeIngestionJob(
        job_id=job_id,
        workspace_id=ws_id,
        document_id=doc_id,
        version_id=ver_id,
        lease_token=lease_token,
        attempt_count=1,
    )

    with pytest.raises(PermanentEmbeddingError) as exc_info:
        await process_knowledge_ingestion_job(
            claimed=claimed,
            session_factory=lambda: _FakeSession(),  # type: ignore[arg-type]
            storage=storage,
            embedding_provider=_CustomBadProvider(),  # type: ignore[arg-type]
            now=lambda: now,
        )

    assert exc_info.value.error_code == expected_code
