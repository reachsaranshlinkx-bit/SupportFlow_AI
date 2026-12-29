"""Offline unit tests for upload and recovery metrics, structured logs, and redaction."""

from __future__ import annotations

import logging
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from io import BytesIO
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

import app.services.knowledge_document_upload as upload_service
import app.services.knowledge_document_upload_recovery as recovery_service
import app.services.knowledge_upload_metrics as metrics_module
from app.models.knowledge import KnowledgeBase
from app.models.knowledge_upload import (
    KnowledgeDocumentUploadOperationStatus,
)
from app.schemas.knowledge import KnowledgeDocumentUploadForm
from app.services.document_validation import ValidatedFileMetadata
from app.services.knowledge_document_upload import create_uploaded_knowledge_document
from app.services.knowledge_document_upload_recovery import (
    UploadRecoveryConfig,
    requeue_manual_review_operation,
    run_upload_recovery_batch,
)
from app.services.knowledge_upload_metrics import (
    build_structured_log_extra,
    metrics_registry,
    redact_storage_key,
    sanitize_log_text,
)
from app.services.storage import StorageBackend, StoredObjectMetadata
from app.services.storage.exceptions import ObjectNotFoundError, StorageOperationError
from tests.test_knowledge_document_upload import _FakeUploadDatabase
from tests.test_knowledge_document_upload_recovery import _FakeDatabase
from tests.test_recover_knowledge_uploads_cli import (
    _make_operation,
    _make_version_for_op,
)

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _reset_metrics_registry():
    metrics_registry.reset()
    yield
    metrics_registry.reset()


class TestObservabilityMetricsAndLogging:
    """Verify bounded metrics, structured logs, redaction, and fail-safe monitoring."""

    @pytest.mark.asyncio
    async def test_metrics_increment_on_successful_upload_and_emit_structured_logs(
        self,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        caplog.set_level(logging.INFO)
        fake_db = _FakeUploadDatabase()
        workspace_id = uuid4()
        kb = KnowledgeBase(
            workspace_id=workspace_id,
            name="Docs",
            slug="docs",
        )
        fake_db.knowledge_bases[kb.id] = kb
        monkeypatch.setattr(
            upload_service,
            "async_session_factory",
            fake_db.session_factory,
        )
        monkeypatch.setattr(
            upload_service,
            "validate_upload",
            lambda *args, **kwargs: ValidatedFileMetadata(
                sanitized_filename="guide.pdf",
                mime_type="application/pdf",
                extension=".pdf",
                size_bytes=16,
            ),
        )

        storage = AsyncMock(spec=StorageBackend)

        async def _put(
            chunks, *, namespace: str, storage_key: str | None = None, max_bytes=None
        ):
            return StoredObjectMetadata(
                storage_key=storage_key or f"{namespace}/{'a' * 32}",
                size_bytes=16,
                sha256="a" * 64,
            )

        storage.put = AsyncMock(side_effect=_put)
        form = KnowledgeDocumentUploadForm(
            title="Guide",
            slug="guide",
            category="General",
            version_label="v1.0",
            summary="Summary",
            tags="docs",
            change_summary="Initial",
        )

        await create_uploaded_knowledge_document(
            db=fake_db.make_request_session(),  # type: ignore[arg-type]
            storage=storage,
            workspace_id=workspace_id,
            knowledge_base_id=kb.id,
            actor_user_id=uuid4(),
            upload_stream=BytesIO(b"%PDF-1.4\ntest\n"),
            original_filename="guide.pdf",
            form=form,
            max_file_bytes=1024 * 1024,
        )

        assert (
            metrics_registry.get_counter(
                "knowledge_document_upload_total",
                labels={"outcome": "success"},
            )
            == 1
        )
        dur = metrics_registry.get_duration_summary(
            "knowledge_document_upload_duration_seconds"
        )
        assert dur is not None
        assert dur.count == 1
        assert any(
            getattr(r, "event_name", None) == "upload_completed"
            and getattr(r, "status_transition", None) == "stored->completed"
            and getattr(r, "execution_duration_ms", None) is not None
            for r in caplog.records
        )

    @pytest.mark.asyncio
    async def test_metrics_increment_on_upload_storage_failure(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        fake_db = _FakeUploadDatabase()
        workspace_id = uuid4()
        kb = KnowledgeBase(workspace_id=workspace_id, name="Docs", slug="docs")
        fake_db.knowledge_bases[kb.id] = kb
        monkeypatch.setattr(
            upload_service,
            "async_session_factory",
            fake_db.session_factory,
        )
        monkeypatch.setattr(
            upload_service,
            "validate_upload",
            lambda *args, **kwargs: ValidatedFileMetadata(
                sanitized_filename="guide.pdf",
                mime_type="application/pdf",
                extension=".pdf",
                size_bytes=16,
            ),
        )
        storage = AsyncMock(spec=StorageBackend)
        storage.put = AsyncMock(side_effect=StorageOperationError("disk full"))

        with pytest.raises(StorageOperationError):
            await create_uploaded_knowledge_document(
                db=fake_db.make_request_session(),  # type: ignore[arg-type]
                storage=storage,
                workspace_id=workspace_id,
                knowledge_base_id=kb.id,
                actor_user_id=uuid4(),
                upload_stream=BytesIO(b"%PDF-1.4\ntest\n"),
                original_filename="guide.pdf",
                form=KnowledgeDocumentUploadForm(
                    title="Guide",
                    slug="guide",
                    category="General",
                    version_label="v1.0",
                    summary="Summary",
                    tags="docs",
                    change_summary="Initial",
                ),
                max_file_bytes=1024 * 1024,
            )

        assert (
            metrics_registry.get_counter(
                "knowledge_document_upload_total",
                labels={"outcome": "failure", "error_class": "StorageOperationError"},
            )
            == 1
        )
        assert (
            metrics_registry.get_counter(
                "knowledge_document_errors_total",
                labels={"component": "storage", "error_class": "StorageOperationError"},
            )
            == 1
        )

    @pytest.mark.asyncio
    async def test_recovery_outcomes_retry_lease_loss_manual_review_and_duration_metrics(
        self,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        caplog.set_level(logging.INFO)
        t0 = datetime.now(UTC)
        db = _FakeDatabase()

        op_deleted = _make_operation(
            status=KnowledgeDocumentUploadOperationStatus.PREPARED,
            now=t0,
        )
        op_missing = _make_operation(
            status=KnowledgeDocumentUploadOperationStatus.PREPARED,
            now=t0,
        )
        op_referenced = _make_operation(
            status=KnowledgeDocumentUploadOperationStatus.STORED,
            now=t0,
        )
        op_retry = _make_operation(
            status=KnowledgeDocumentUploadOperationStatus.CLEANUP_PENDING,
            now=t0,
        )
        op_exhausted = _make_operation(
            status=KnowledgeDocumentUploadOperationStatus.CLEANUP_PENDING,
            now=t0,
            attempt_count=2,
        )
        op_lease_lost = _make_operation(
            status=KnowledgeDocumentUploadOperationStatus.CLEANUP_PENDING,
            now=t0,
        )

        for op in (
            op_deleted,
            op_missing,
            op_referenced,
            op_retry,
            op_exhausted,
            op_lease_lost,
        ):
            db.operations[op.id] = deepcopy(op)
        db.versions.append(_make_version_for_op(op_referenced))

        storage = AsyncMock(spec=StorageBackend)

        async def _delete(storage_key: str) -> None:
            if storage_key == op_deleted.storage_key:
                return
            if storage_key == op_missing.storage_key:
                raise ObjectNotFoundError("not found")
            if storage_key in {op_retry.storage_key, op_exhausted.storage_key}:
                raise StorageOperationError("io timeout")
            if storage_key == op_lease_lost.storage_key:
                stolen = deepcopy(db.operations[op_lease_lost.id])
                stolen.recovery_lease_token = uuid4()
                stolen.recovery_lease_expires_at = t0 + timedelta(minutes=2)
                db.operations[op_lease_lost.id] = stolen
                return

        storage.delete = AsyncMock(side_effect=_delete)
        cfg = UploadRecoveryConfig(
            batch_size=10,
            lease_seconds=60,
            prepared_grace_seconds=60,
            stored_grace_seconds=60,
            max_attempts=3,
            base_backoff_seconds=15,
            max_backoff_seconds=120,
        )

        await run_upload_recovery_batch(
            session_factory=db.session_factory,  # type: ignore[arg-type]
            storage=storage,
            config=cfg,
            now=lambda: t0,
        )

        assert (
            metrics_registry.get_counter("knowledge_document_recovery_claims_total")
            == 6
        )
        assert (
            metrics_registry.get_counter(
                "knowledge_document_recovery_outcomes_total",
                labels={"outcome": "cleaned_deleted"},
            )
            == 1
        )
        assert (
            metrics_registry.get_counter(
                "knowledge_document_recovery_outcomes_total",
                labels={"outcome": "cleaned_missing"},
            )
            == 1
        )
        assert (
            metrics_registry.get_counter(
                "knowledge_document_recovery_outcomes_total",
                labels={"outcome": "skipped_referenced"},
            )
            == 1
        )
        assert (
            metrics_registry.get_counter(
                "knowledge_document_recovery_manual_review_total",
                labels={"action": "transitioned"},
            )
            == 1
        )
        assert (
            metrics_registry.get_counter(
                "knowledge_document_recovery_outcomes_total",
                labels={"outcome": "retry_scheduled"},
            )
            == 1
        )
        assert (
            metrics_registry.get_counter(
                "knowledge_document_recovery_outcomes_total",
                labels={"outcome": "max_retries_exceeded"},
            )
            == 1
        )
        assert (
            metrics_registry.get_counter(
                "knowledge_document_lease_loss_total",
                labels={"role": "recovery"},
            )
            == 1
        )
        dur = metrics_registry.get_duration_summary(
            "knowledge_document_recovery_duration_seconds"
        )
        assert dur is not None
        assert dur.count == 1
        assert any(
            getattr(r, "event_name", None) == "recovery_operation_completed"
            and getattr(r, "worker_outcome", None) == "cleaned_deleted"
            for r in caplog.records
        )

    def test_sensitive_data_redaction_and_bounded_labels(self) -> None:
        raw_key = "knowledge-documents/0123456789abcdef0123456789abcdef"
        redacted = redact_storage_key(raw_key)
        assert redacted == "knowledge-documents/012345...cdef"
        assert "0123456789abcdef0123456789abcdef" not in redacted

        scrubbed = sanitize_log_text(
            "Failed postgresql+asyncpg://postgres:secretpw@db:5433/supportflow_dev "
            f"Bearer eyJhbGciOiJIUzI1NiJ9.abc.def password=supersecret {raw_key}"
        )
        assert "secretpw" not in scrubbed
        assert "eyJhbGciOiJIUzI1NiJ9" not in scrubbed
        assert "supersecret" not in scrubbed
        assert "0123456789abcdef0123456789abcdef" not in scrubbed
        assert "[REDACTED_URL]" in scrubbed

        extra = build_structured_log_extra(
            event_name="recovery_test",
            operation_id=str(uuid4()),
            status_transition="prepared->cleaned",
            attempt_count=1,
            retry_reason="StorageOperationError",
            worker_outcome="cleaned_deleted",
            error_classification="None",
            execution_duration_ms=12.345,
            redacted_storage_key=raw_key,
        )
        assert extra["redacted_storage_key"] == redacted

        with pytest.raises(ValueError, match="high-cardinality"):
            metrics_registry.inc(
                "knowledge_document_upload_total",
                labels={"workspace_id": str(uuid4())},
            )

    @pytest.mark.asyncio
    async def test_monitoring_failure_never_breaks_upload_or_recovery(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(
            metrics_module.metrics_registry,
            "inc",
            lambda *args, **kwargs: (_ for _ in ()).throw(
                RuntimeError("Metrics backend down")
            ),
        )
        monkeypatch.setattr(
            metrics_module.metrics_registry,
            "observe",
            lambda *args, **kwargs: (_ for _ in ()).throw(
                RuntimeError("Metrics backend down")
            ),
        )
        monkeypatch.setattr(
            metrics_module.metrics_registry,
            "set_gauge",
            lambda *args, **kwargs: (_ for _ in ()).throw(
                RuntimeError("Metrics backend down")
            ),
        )

        # Upload succeeds despite broken metrics backend.
        fake_db = _FakeUploadDatabase()
        workspace_id = uuid4()
        kb = KnowledgeBase(workspace_id=workspace_id, name="Docs", slug="docs")
        fake_db.knowledge_bases[kb.id] = kb
        monkeypatch.setattr(
            upload_service,
            "async_session_factory",
            fake_db.session_factory,
        )
        monkeypatch.setattr(
            upload_service,
            "validate_upload",
            lambda *args, **kwargs: ValidatedFileMetadata(
                sanitized_filename="guide.pdf",
                mime_type="application/pdf",
                extension=".pdf",
                size_bytes=16,
            ),
        )
        storage = AsyncMock(spec=StorageBackend)

        async def _put(
            chunks, *, namespace: str, storage_key: str | None = None, max_bytes=None
        ):
            return StoredObjectMetadata(
                storage_key=storage_key or f"{namespace}/{'b' * 32}",
                size_bytes=16,
                sha256="b" * 64,
            )

        storage.put = AsyncMock(side_effect=_put)
        response = await create_uploaded_knowledge_document(
            db=fake_db.make_request_session(),  # type: ignore[arg-type]
            storage=storage,
            workspace_id=workspace_id,
            knowledge_base_id=kb.id,
            actor_user_id=uuid4(),
            upload_stream=BytesIO(b"%PDF-1.4\ntest\n"),
            original_filename="guide.pdf",
            form=KnowledgeDocumentUploadForm(
                title="Guide",
                slug="guide",
                category="General",
                version_label="v1.0",
                summary="Summary",
                tags="docs",
                change_summary="Initial",
            ),
            max_file_bytes=1024 * 1024,
        )
        assert response.document_id is not None

        # Recovery batch also succeeds despite broken metrics backend.
        t0 = datetime.now(UTC)
        rec_db = _FakeDatabase()
        op = _make_operation(
            status=KnowledgeDocumentUploadOperationStatus.PREPARED,
            now=t0,
        )
        rec_db.operations[op.id] = op
        rec_storage = AsyncMock(spec=StorageBackend)
        rec_storage.delete = AsyncMock()
        res = await run_upload_recovery_batch(
            session_factory=rec_db.session_factory,  # type: ignore[arg-type]
            storage=rec_storage,
            config=UploadRecoveryConfig(
                batch_size=10,
                lease_seconds=60,
                prepared_grace_seconds=60,
                stored_grace_seconds=60,
                max_attempts=3,
                base_backoff_seconds=15,
                max_backoff_seconds=120,
            ),
            now=lambda: t0,
        )
        assert res.cleaned_deleted_count == 1
        assert callable(requeue_manual_review_operation)
        assert callable(recovery_service.run_upload_recovery_batch)
