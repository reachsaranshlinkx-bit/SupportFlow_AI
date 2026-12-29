"""Offline unit tests for durable Knowledge Base document uploads and upload leases."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.dml import Update
from sqlalchemy.sql.elements import BinaryExpression, BindParameter, Null
from sqlalchemy.sql.functions import FunctionElement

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
from app.schemas.knowledge import KnowledgeDocumentUploadForm
from app.services.document_validation import (
    DocumentValidationError,
    ValidatedFileMetadata,
)
from app.services.knowledge_document_upload import (
    DuplicateDocumentSlugError,
    KnowledgeBaseNotFoundError,
    UploadLeaseLostError,
    create_uploaded_knowledge_document,
)
from app.services.storage import StorageBackend, StoredObjectMetadata
from app.services.storage.exceptions import (
    StorageIntegrityError,
    StorageOperationError,
)

pytestmark = pytest.mark.unit

PDF_BYTES = b"%PDF-1.4\nSupportFlow upload test\n"
VALID_SHA256 = "a" * 64


def _eval_sql_value(expr, *, db_now: datetime):
    if isinstance(expr, Null):
        return None
    if isinstance(expr, BindParameter):
        return expr.value
    if isinstance(expr, FunctionElement):
        return db_now
    if isinstance(expr, BinaryExpression) and isinstance(expr.left, FunctionElement):
        return db_now + expr.right.value
    return expr


class _FakeExecuteResult:
    def __init__(self, scalar_val=None) -> None:
        self._scalar_val = scalar_val

    def scalar_one_or_none(self):
        return self._scalar_val


class _FakeUploadDatabase:
    """In-memory transactional store simulating conditional upload-lease SQL."""

    def __init__(self, *, now_fn: Callable[[], datetime] | None = None) -> None:
        self.knowledge_bases: dict[UUID, KnowledgeBase] = {}
        self.operations: dict[UUID, KnowledgeDocumentUploadOperation] = {}
        self.documents: dict[UUID, KnowledgeDocument] = {}
        self.versions: dict[UUID, KnowledgeDocumentVersion] = {}
        self.ingestion_jobs: dict[UUID, KnowledgeIngestionJob] = {}
        self.now_fn = now_fn or (lambda: datetime.now(UTC))

        # Test hooks
        self.commit_side_effects: list[BaseException | None] = []
        self.commit_states: list[
            tuple[str, str | None, UUID | None, UUID | None, object]
        ] = []
        self.flush_side_effects: list[BaseException | None] = []
        self.fresh_execute_error: Exception | None = None
        self.fresh_completed_override: bool = False
        self.on_before_complete_update: Callable[[_FakeUploadDatabase], None] | None = (
            None
        )
        self.on_before_stored_update: Callable[[_FakeUploadDatabase], None] | None = (
            None
        )

        self.flush_count: int = 0
        self.commit_count: int = 0
        self.rollback_count: int = 0
        self.fresh_commit_count: int = 0
        self.fresh_execute_count: int = 0
        self.session_factory_calls: int = 0

    def now(self) -> datetime:
        return self.now_fn()

    def session_factory(self):
        self.session_factory_calls += 1
        return _FakeUploadSessionContext(self, is_fresh=True)

    def make_request_session(self) -> _FakeUploadSession:
        return _FakeUploadSession(self, is_fresh=False)


class _FakeUploadSessionContext:
    def __init__(self, db: _FakeUploadDatabase, *, is_fresh: bool) -> None:
        self._session = _FakeUploadSession(db, is_fresh=is_fresh)

    async def __aenter__(self) -> _FakeUploadSession:
        return self._session

    async def __aexit__(self, exc_type, exc, tb) -> bool:
        if not self._session._committed:
            await self._session.rollback()
        return False


class _FakeUploadSession:
    def __init__(self, db: _FakeUploadDatabase, *, is_fresh: bool) -> None:
        self._db = db
        self._is_fresh = is_fresh
        self._committed = False
        self._staged_ops: dict[UUID, KnowledgeDocumentUploadOperation] = {}
        self._staged_docs: dict[UUID, KnowledgeDocument] = {}
        self._staged_versions: dict[UUID, KnowledgeDocumentVersion] = {}
        self._staged_ingestion_jobs: dict[UUID, KnowledgeIngestionJob] = {}
        self._added_objects: list[object] = []

    def add(self, obj: object) -> None:
        self._added_objects.append(obj)
        if isinstance(obj, KnowledgeDocumentUploadOperation):
            self._staged_ops[obj.id] = obj
        elif isinstance(obj, KnowledgeDocument):
            self._staged_docs[obj.id] = obj
        elif isinstance(obj, KnowledgeDocumentVersion):
            self._staged_versions[obj.id] = obj
        elif isinstance(obj, KnowledgeIngestionJob):
            self._staged_ingestion_jobs[obj.id] = obj

    async def flush(self) -> None:
        self._db.flush_count += 1
        if self._db.flush_side_effects:
            effect = self._db.flush_side_effects.pop(0)
            if effect is not None:
                raise effect

    async def refresh(
        self,
        obj: object,
        attribute_names: list[str] | None = None,
    ) -> None:
        db_now = self._db.now()
        attrs = attribute_names or ["upload_lease_expires_at"]
        for attr in attrs:
            if hasattr(obj, attr):
                setattr(obj, attr, _eval_sql_value(getattr(obj, attr), db_now=db_now))

    async def execute(self, stmt) -> _FakeExecuteResult:
        if self._is_fresh:
            self._db.fresh_execute_count += 1
            if self._db.fresh_execute_error is not None:
                raise self._db.fresh_execute_error

        if isinstance(stmt, Update):
            return self._execute_update(stmt)

        compiled = stmt.compile(dialect=postgresql.dialect())
        params = compiled.params
        entity = stmt.column_descriptions[0]["entity"]

        if entity is KnowledgeBase:
            kb_id = params["id_1"]
            ws_id = params["workspace_id_1"]
            kb = self._db.knowledge_bases.get(kb_id)
            if kb is None or kb.workspace_id != ws_id or kb.deleted_at is not None:
                return _FakeExecuteResult(None)
            return _FakeExecuteResult(kb)

        if entity is KnowledgeDocumentUploadOperation:
            op_id = params["id_1"]
            ws_id = params["workspace_id_1"]
            op = self._staged_ops.get(op_id) or self._db.operations.get(op_id)
            if op is None or op.workspace_id != ws_id:
                return _FakeExecuteResult(None)
            if self._db.fresh_completed_override:
                cloned = deepcopy(op)
                cloned.status = KnowledgeDocumentUploadOperationStatus.COMPLETED
                cloned.document_id = uuid4()
                cloned.version_id = uuid4()
                cloned.completed_at = self._db.now()
                return _FakeExecuteResult(cloned)
            return _FakeExecuteResult(deepcopy(op))

        # Step 6 SELECT KnowledgeDocumentUploadOperation.id ... FOR UPDATE
        if getattr(entity, "key", None) == "id":
            op_id = params["id_1"]
            ws_id = params["workspace_id_1"]
            expected_status = params["status_1"]
            expected_token = params["upload_lease_token_1"]
            db_now = self._db.now()
            op = self._staged_ops.get(op_id) or self._db.operations.get(op_id)
            if op is None:
                return _FakeExecuteResult(None)
            matches = (
                op.workspace_id == ws_id
                and str(op.status) == str(expected_status)
                and op.upload_lease_token == expected_token
                and op.upload_lease_expires_at is not None
                and op.upload_lease_expires_at > db_now
                and op.recovery_lease_token is None
            )
            return _FakeExecuteResult(op.id if matches else None)

        raise AssertionError(f"Unexpected select in fake upload execute: {stmt}")

    def _execute_update(self, stmt: Update) -> _FakeExecuteResult:
        compiled = stmt.compile(dialect=postgresql.dialect())
        params = compiled.params
        db_now = self._db.now()
        where_sql = str(stmt.whereclause)

        op_id = params["id_1"]
        ws_id = params["workspace_id_1"]
        raw_status = params["status_1"]
        allowed_statuses = (
            tuple(raw_status)
            if isinstance(raw_status, (list, tuple, set))
            else (str(raw_status),)
        )
        expected_token = params["upload_lease_token_1"]

        if (
            not self._is_fresh
            and "status" in {c.key for c in stmt._values}
            and _eval_sql_value(
                next(v for c, v in stmt._values.items() if c.key == "status"),
                db_now=db_now,
            )
            == KnowledgeDocumentUploadOperationStatus.STORED
            and self._db.on_before_stored_update is not None
        ):
            hook = self._db.on_before_stored_update
            self._db.on_before_stored_update = None
            hook(self._db)

        if (
            not self._is_fresh
            and "document_id" in {c.key for c in stmt._values}
            and self._db.on_before_complete_update is not None
        ):
            hook = self._db.on_before_complete_update
            self._db.on_before_complete_update = None
            hook(self._db)

        db_now = self._db.now()
        op = self._staged_ops.get(op_id) or self._db.operations.get(op_id)
        if op is None:
            return _FakeExecuteResult(None)

        requires_unexpired = "upload_lease_expires_at >" in where_sql
        matches = (
            op.workspace_id == ws_id
            and str(op.status) in allowed_statuses
            and op.upload_lease_token == expected_token
            and op.recovery_lease_token is None
            and (
                not requires_unexpired
                or (
                    op.upload_lease_expires_at is not None
                    and op.upload_lease_expires_at > db_now
                )
            )
        )
        if not matches:
            return _FakeExecuteResult(None)

        updated = deepcopy(op)
        for col, expr in stmt._values.items():
            setattr(updated, col.key, _eval_sql_value(expr, db_now=db_now))
        self._staged_ops[op_id] = updated
        return _FakeExecuteResult(updated.id)

    async def commit(self) -> None:
        if self._is_fresh:
            self._db.fresh_commit_count += 1
        else:
            self._db.commit_count += 1
            if self._db.commit_side_effects:
                effect = self._db.commit_side_effects.pop(0)
                if effect is not None:
                    raise effect

            # Snapshot operation state at commit time (if present in staged ops).
            if self._staged_ops:
                op = next(iter(self._staged_ops.values()))
                self._db.commit_states.append(
                    (
                        str(op.status),
                        op.source_file_sha256,
                        op.document_id,
                        op.version_id,
                        op.completed_at,
                    )
                )

        for op_id, op in self._staged_ops.items():
            self._db.operations[op_id] = deepcopy(op)
        for doc_id, doc in self._staged_docs.items():
            self._db.documents[doc_id] = deepcopy(doc)
        for ver_id, ver in self._staged_versions.items():
            self._db.versions[ver_id] = deepcopy(ver)
        for job_id, job in self._staged_ingestion_jobs.items():
            self._db.ingestion_jobs[job_id] = deepcopy(job)
        self._staged_ops.clear()
        self._staged_docs.clear()
        self._staged_versions.clear()
        self._staged_ingestion_jobs.clear()
        self._committed = True

    async def rollback(self) -> None:
        if not self._is_fresh:
            self._db.rollback_count += 1
        self._staged_ops.clear()
        self._staged_docs.clear()
        self._staged_versions.clear()
        self._staged_ingestion_jobs.clear()


@pytest.fixture
def workspace_id() -> UUID:
    return uuid4()


@pytest.fixture
def actor_user_id() -> UUID:
    return uuid4()


@pytest.fixture
def sample_knowledge_base(workspace_id: UUID) -> KnowledgeBase:
    return KnowledgeBase(
        workspace_id=workspace_id,
        name="Support Documentation",
        slug="support-documentation",
    )


@pytest.fixture
def upload_form() -> KnowledgeDocumentUploadForm:
    return KnowledgeDocumentUploadForm(
        title="Returns Policy",
        slug="returns-policy",
        category="Returns",
        version_label="v1.0",
        summary="Customer returns policy",
        tags="returns,shipping",
        change_summary="Initial upload",
    )


@pytest.fixture
def validated_metadata() -> ValidatedFileMetadata:
    return ValidatedFileMetadata(
        sanitized_filename="returns-policy.pdf",
        mime_type="application/pdf",
        extension=".pdf",
        size_bytes=len(PDF_BYTES),
    )


@pytest.fixture
def fake_db(
    monkeypatch: pytest.MonkeyPatch,
    sample_knowledge_base: KnowledgeBase,
) -> _FakeUploadDatabase:
    db = _FakeUploadDatabase()
    db.knowledge_bases[sample_knowledge_base.id] = sample_knowledge_base
    monkeypatch.setattr(upload_service, "async_session_factory", db.session_factory)
    return db


@pytest.fixture
def mock_storage() -> AsyncMock:
    storage = AsyncMock(spec=StorageBackend)

    async def fake_put(
        chunks,
        *,
        namespace: str,
        storage_key: str | None = None,
        max_bytes: int | None = None,
    ) -> StoredObjectMetadata:
        resolved_key = storage_key or f"{namespace}/{uuid4().hex}"
        return StoredObjectMetadata(
            storage_key=resolved_key,
            size_bytes=len(PDF_BYTES),
            sha256=VALID_SHA256,
        )

    storage.put = AsyncMock(side_effect=fake_put)
    storage.delete = AsyncMock()
    return storage


def _enable_valid_file_validation(
    monkeypatch: pytest.MonkeyPatch,
    metadata: ValidatedFileMetadata,
) -> None:
    monkeypatch.setattr(
        upload_service,
        "validate_upload",
        lambda *args, **kwargs: metadata,
    )


async def _run_upload(
    *,
    db: AsyncSession,
    storage: StorageBackend,
    workspace_id: UUID,
    knowledge_base_id: UUID,
    actor_user_id: UUID,
    form: KnowledgeDocumentUploadForm,
    upload_lease_seconds: float | None = None,
    upload_heartbeat_interval_seconds: float | None = None,
) -> object:
    return await create_uploaded_knowledge_document(
        db=db,
        storage=storage,
        workspace_id=workspace_id,
        knowledge_base_id=knowledge_base_id,
        actor_user_id=actor_user_id,
        upload_stream=BytesIO(PDF_BYTES),
        original_filename="returns-policy.pdf",
        form=form,
        max_file_bytes=25 * 1024 * 1024,
        upload_lease_seconds=upload_lease_seconds,
        upload_heartbeat_interval_seconds=upload_heartbeat_interval_seconds,
    )


class TestKnowledgeDocumentUpload:
    """Test durable upload workflow and lease ownership without DB connections."""

    @pytest.mark.asyncio
    async def test_successful_upload_creates_prepared_stored_and_completed_states(
        self,
        monkeypatch: pytest.MonkeyPatch,
        fake_db: _FakeUploadDatabase,
        sample_knowledge_base: KnowledgeBase,
        mock_storage: AsyncMock,
        validated_metadata: ValidatedFileMetadata,
        upload_form: KnowledgeDocumentUploadForm,
        workspace_id: UUID,
        actor_user_id: UUID,
    ) -> None:
        _enable_valid_file_validation(monkeypatch, validated_metadata)
        session = fake_db.make_request_session()

        response = await _run_upload(
            db=session,  # type: ignore[arg-type]
            storage=mock_storage,
            workspace_id=workspace_id,
            knowledge_base_id=sample_knowledge_base.id,
            actor_user_id=actor_user_id,
            form=upload_form,
        )

        assert len(fake_db.operations) == 1
        assert len(fake_db.ingestion_jobs) == 1
        operation = next(iter(fake_db.operations.values()))
        document = next(iter(fake_db.documents.values()))
        version = next(iter(fake_db.versions.values()))
        ingestion_job = next(iter(fake_db.ingestion_jobs.values()))

        assert operation.storage_key == f"knowledge-documents/{operation.id.hex}"
        assert len(fake_db.commit_states) == 3

        assert fake_db.commit_states[0] == (
            KnowledgeDocumentUploadOperationStatus.PREPARED,
            None,
            None,
            None,
            None,
        )
        assert fake_db.commit_states[1] == (
            KnowledgeDocumentUploadOperationStatus.STORED,
            VALID_SHA256,
            None,
            None,
            None,
        )
        assert fake_db.commit_states[2][0] == (
            KnowledgeDocumentUploadOperationStatus.COMPLETED
        )
        assert fake_db.commit_states[2][1] == VALID_SHA256
        assert fake_db.commit_states[2][2] == document.id
        assert fake_db.commit_states[2][3] == version.id
        assert fake_db.commit_states[2][4] is not None

        # Terminal COMPLETED state must clear all lease tokens and expiries.
        assert operation.upload_lease_token is None
        assert operation.upload_lease_expires_at is None
        assert operation.recovery_lease_token is None
        assert operation.recovery_lease_expires_at is None

        assert document.workspace_id == workspace_id
        assert document.title == "Returns Policy"
        assert document.slug == "returns-policy"
        assert document.current_version_id == version.id

        assert version.document_id == document.id
        assert version.version_number == 1
        assert version.source_type == KnowledgeSourceType.UPLOAD
        assert version.processing_status == KnowledgeProcessingStatus.PENDING
        assert version.storage_key == operation.storage_key
        assert version.original_filename == "returns-policy.pdf"
        assert version.size_bytes == len(PDF_BYTES)
        assert version.source_file_sha256 == VALID_SHA256

        assert ingestion_job.workspace_id == workspace_id
        assert ingestion_job.document_id == document.id
        assert ingestion_job.version_id == version.id
        assert ingestion_job.status == KnowledgeIngestionJobStatus.PENDING
        assert ingestion_job.attempt_count == 0
        assert ingestion_job.last_attempt_at is None
        assert ingestion_job.next_attempt_at is None
        assert ingestion_job.lease_token is None
        assert ingestion_job.lease_expires_at is None
        assert ingestion_job.started_at is None
        assert ingestion_job.completed_at is None
        assert ingestion_job.dead_lettered_at is None
        assert ingestion_job.last_error_code is None
        assert ingestion_job.created_at is not None
        assert ingestion_job.updated_at is not None

        assert response.document_id == document.id
        assert response.version.id == version.id

        public_version = response.model_dump()["version"]
        assert "storage_key" not in public_version
        assert "source_file_sha256" not in public_version

        mock_storage.put.assert_awaited_once()
        assert mock_storage.put.call_args.kwargs["namespace"] == "knowledge-documents"
        assert mock_storage.put.call_args.kwargs["storage_key"] == operation.storage_key
        assert fake_db.flush_count == 5
        assert fake_db.commit_count == 3
        assert fake_db.rollback_count == 0
        mock_storage.delete.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_initial_prepared_lease_uses_db_clock_expression_not_python_clock(
        self,
        monkeypatch: pytest.MonkeyPatch,
        fake_db: _FakeUploadDatabase,
        sample_knowledge_base: KnowledgeBase,
        mock_storage: AsyncMock,
        validated_metadata: ValidatedFileMetadata,
        upload_form: KnowledgeDocumentUploadForm,
        workspace_id: UUID,
        actor_user_id: UUID,
    ) -> None:
        """Initial PREPARED upload lease expiry must be evaluated by DB clock."""

        _enable_valid_file_validation(monkeypatch, validated_metadata)
        db_clock = datetime(2025, 1, 15, 8, 30, 0, tzinfo=UTC)
        fake_db.now_fn = lambda: db_clock

        observed_initial_expiry: list[datetime | None] = []
        orig_put = mock_storage.put.side_effect

        async def capture_expiry(*args, **kwargs):
            op = next(iter(fake_db.operations.values()))
            observed_initial_expiry.append(op.upload_lease_expires_at)
            return await orig_put(*args, **kwargs)

        mock_storage.put = AsyncMock(side_effect=capture_expiry)
        session = fake_db.make_request_session()

        await _run_upload(
            db=session,  # type: ignore[arg-type]
            storage=mock_storage,
            workspace_id=workspace_id,
            knowledge_base_id=sample_knowledge_base.id,
            actor_user_id=actor_user_id,
            form=upload_form,
            upload_lease_seconds=45,
        )

        assert observed_initial_expiry == [db_clock + timedelta(seconds=45)]
        assert observed_initial_expiry[0] is not None
        assert observed_initial_expiry[0].tzinfo is not None

    @pytest.mark.asyncio
    async def test_upload_heartbeat_renews_lease_during_slow_storage_put(
        self,
        monkeypatch: pytest.MonkeyPatch,
        fake_db: _FakeUploadDatabase,
        sample_knowledge_base: KnowledgeBase,
        mock_storage: AsyncMock,
        validated_metadata: ValidatedFileMetadata,
        upload_form: KnowledgeDocumentUploadForm,
        workspace_id: UUID,
        actor_user_id: UUID,
    ) -> None:
        _enable_valid_file_validation(monkeypatch, validated_metadata)
        t0 = datetime.now(UTC)
        clock_now = t0
        fake_db.now_fn = lambda: clock_now

        observed_expiries: list[datetime | None] = []
        orig_put = mock_storage.put.side_effect

        async def slow_put(*args, **kwargs):
            nonlocal clock_now
            op = next(iter(fake_db.operations.values()))
            observed_expiries.append(op.upload_lease_expires_at)
            # Advance clock inside lease and wait for heartbeat renewal tick.
            clock_now = t0 + timedelta(seconds=5)
            await asyncio.sleep(0.08)
            observed_expiries.append(fake_db.operations[op.id].upload_lease_expires_at)
            return await orig_put(*args, **kwargs)

        mock_storage.put = AsyncMock(side_effect=slow_put)
        session = fake_db.make_request_session()

        await _run_upload(
            db=session,  # type: ignore[arg-type]
            storage=mock_storage,
            workspace_id=workspace_id,
            knowledge_base_id=sample_knowledge_base.id,
            actor_user_id=actor_user_id,
            form=upload_form,
            upload_lease_seconds=10,
            upload_heartbeat_interval_seconds=0.02,
        )

        assert observed_expiries[0] is not None
        assert observed_expiries[1] is not None
        assert observed_expiries[1] > observed_expiries[0]
        op = next(iter(fake_db.operations.values()))
        assert op.status == KnowledgeDocumentUploadOperationStatus.COMPLETED
        assert op.upload_lease_token is None

    @pytest.mark.asyncio
    async def test_upload_detects_lease_ownership_loss_during_heartbeat_and_aborts(
        self,
        monkeypatch: pytest.MonkeyPatch,
        fake_db: _FakeUploadDatabase,
        sample_knowledge_base: KnowledgeBase,
        mock_storage: AsyncMock,
        validated_metadata: ValidatedFileMetadata,
        upload_form: KnowledgeDocumentUploadForm,
        workspace_id: UUID,
        actor_user_id: UUID,
    ) -> None:
        _enable_valid_file_validation(monkeypatch, validated_metadata)
        recovery_token = uuid4()

        async def blocked_put(*args, **kwargs):
            op = next(iter(fake_db.operations.values()))
            # Simulate recovery taking ownership of expired lease while storage put hung.
            stolen = deepcopy(op)
            stolen.upload_lease_token = None
            stolen.upload_lease_expires_at = None
            stolen.recovery_lease_token = recovery_token
            stolen.recovery_lease_expires_at = datetime.now(UTC) + timedelta(minutes=2)
            fake_db.operations[op.id] = stolen
            await asyncio.sleep(5)

        mock_storage.put = AsyncMock(side_effect=blocked_put)
        session = fake_db.make_request_session()

        with pytest.raises(UploadLeaseLostError):
            await _run_upload(
                db=session,  # type: ignore[arg-type]
                storage=mock_storage,
                workspace_id=workspace_id,
                knowledge_base_id=sample_knowledge_base.id,
                actor_user_id=actor_user_id,
                form=upload_form,
                upload_lease_seconds=10,
                upload_heartbeat_interval_seconds=0.02,
            )

        assert fake_db.documents == {}
        assert fake_db.versions == {}
        op = next(iter(fake_db.operations.values()))
        # Recovery's claim must not be clobbered by _mark_cleanup_pending.
        assert op.recovery_lease_token == recovery_token
        assert op.status == KnowledgeDocumentUploadOperationStatus.PREPARED

    @pytest.mark.asyncio
    async def test_upload_cannot_transition_to_stored_after_losing_lease(
        self,
        monkeypatch: pytest.MonkeyPatch,
        fake_db: _FakeUploadDatabase,
        sample_knowledge_base: KnowledgeBase,
        mock_storage: AsyncMock,
        validated_metadata: ValidatedFileMetadata,
        upload_form: KnowledgeDocumentUploadForm,
        workspace_id: UUID,
        actor_user_id: UUID,
    ) -> None:
        _enable_valid_file_validation(monkeypatch, validated_metadata)
        recovery_token = uuid4()

        def steal_before_stored(db: _FakeUploadDatabase) -> None:
            op = next(iter(db.operations.values()))
            stolen = deepcopy(op)
            stolen.upload_lease_token = None
            stolen.upload_lease_expires_at = None
            stolen.recovery_lease_token = recovery_token
            stolen.recovery_lease_expires_at = datetime.now(UTC) + timedelta(minutes=2)
            db.operations[op.id] = stolen

        fake_db.on_before_stored_update = steal_before_stored
        session = fake_db.make_request_session()

        with pytest.raises(UploadLeaseLostError, match="STORED"):
            await _run_upload(
                db=session,  # type: ignore[arg-type]
                storage=mock_storage,
                workspace_id=workspace_id,
                knowledge_base_id=sample_knowledge_base.id,
                actor_user_id=actor_user_id,
                form=upload_form,
            )

        assert fake_db.documents == {}
        assert fake_db.versions == {}
        assert (
            next(iter(fake_db.operations.values())).recovery_lease_token
            == recovery_token
        )

    @pytest.mark.asyncio
    async def test_upload_cannot_complete_after_losing_lease_before_final_update(
        self,
        monkeypatch: pytest.MonkeyPatch,
        fake_db: _FakeUploadDatabase,
        sample_knowledge_base: KnowledgeBase,
        mock_storage: AsyncMock,
        validated_metadata: ValidatedFileMetadata,
        upload_form: KnowledgeDocumentUploadForm,
        workspace_id: UUID,
        actor_user_id: UUID,
    ) -> None:
        _enable_valid_file_validation(monkeypatch, validated_metadata)
        t0 = datetime.now(UTC)
        clock_now = t0
        fake_db.now_fn = lambda: clock_now

        def expire_before_complete(db: _FakeUploadDatabase) -> None:
            nonlocal clock_now
            clock_now = t0 + timedelta(minutes=5)

        fake_db.on_before_complete_update = expire_before_complete
        session = fake_db.make_request_session()

        with pytest.raises(UploadLeaseLostError, match="COMPLETED"):
            await _run_upload(
                db=session,  # type: ignore[arg-type]
                storage=mock_storage,
                workspace_id=workspace_id,
                knowledge_base_id=sample_knowledge_base.id,
                actor_user_id=actor_user_id,
                form=upload_form,
                upload_lease_seconds=60,
                upload_heartbeat_interval_seconds=20,
            )

        # Document and version transaction was rolled back; operation cleanly marked cleanup_pending.
        assert fake_db.documents == {}
        assert fake_db.versions == {}
        op = next(iter(fake_db.operations.values()))
        assert op.status == KnowledgeDocumentUploadOperationStatus.CLEANUP_PENDING
        assert op.upload_lease_token is None
        assert op.last_error_code == "UploadLeaseLostError"

    @pytest.mark.asyncio
    async def test_invalid_file_creates_no_operation(
        self,
        monkeypatch: pytest.MonkeyPatch,
        fake_db: _FakeUploadDatabase,
        sample_knowledge_base: KnowledgeBase,
        mock_storage: AsyncMock,
        upload_form: KnowledgeDocumentUploadForm,
        workspace_id: UUID,
        actor_user_id: UUID,
    ) -> None:
        def reject_file(*args: object, **kwargs: object) -> None:
            raise DocumentValidationError("Invalid document.")

        monkeypatch.setattr(upload_service, "validate_upload", reject_file)
        session = fake_db.make_request_session()

        with pytest.raises(DocumentValidationError):
            await _run_upload(
                db=session,  # type: ignore[arg-type]
                storage=mock_storage,
                workspace_id=workspace_id,
                knowledge_base_id=sample_knowledge_base.id,
                actor_user_id=actor_user_id,
                form=upload_form,
            )

        mock_storage.put.assert_not_awaited()
        assert fake_db.operations == {}
        assert fake_db.commit_count == 0

    @pytest.mark.asyncio
    async def test_missing_knowledge_base_creates_no_operation(
        self,
        monkeypatch: pytest.MonkeyPatch,
        fake_db: _FakeUploadDatabase,
        mock_storage: AsyncMock,
        validated_metadata: ValidatedFileMetadata,
        upload_form: KnowledgeDocumentUploadForm,
        workspace_id: UUID,
        actor_user_id: UUID,
    ) -> None:
        _enable_valid_file_validation(monkeypatch, validated_metadata)
        fake_db.knowledge_bases.clear()
        session = fake_db.make_request_session()

        with pytest.raises(KnowledgeBaseNotFoundError):
            await _run_upload(
                db=session,  # type: ignore[arg-type]
                storage=mock_storage,
                workspace_id=workspace_id,
                knowledge_base_id=uuid4(),
                actor_user_id=actor_user_id,
                form=upload_form,
            )

        mock_storage.put.assert_not_awaited()
        assert fake_db.operations == {}
        assert fake_db.commit_count == 0

    @pytest.mark.asyncio
    async def test_storage_failure_preserves_recoverable_operation(
        self,
        monkeypatch: pytest.MonkeyPatch,
        fake_db: _FakeUploadDatabase,
        sample_knowledge_base: KnowledgeBase,
        mock_storage: AsyncMock,
        validated_metadata: ValidatedFileMetadata,
        upload_form: KnowledgeDocumentUploadForm,
        workspace_id: UUID,
        actor_user_id: UUID,
    ) -> None:
        _enable_valid_file_validation(monkeypatch, validated_metadata)
        mock_storage.put.side_effect = StorageOperationError("Storage unavailable.")
        session = fake_db.make_request_session()

        with pytest.raises(StorageOperationError):
            await _run_upload(
                db=session,  # type: ignore[arg-type]
                storage=mock_storage,
                workspace_id=workspace_id,
                knowledge_base_id=sample_knowledge_base.id,
                actor_user_id=actor_user_id,
                form=upload_form,
            )

        assert len(fake_db.operations) == 1
        assert fake_db.documents == {}
        assert fake_db.versions == {}
        assert fake_db.commit_count == 1
        mock_storage.delete.assert_not_awaited()

        op = next(iter(fake_db.operations.values()))
        assert op.status == KnowledgeDocumentUploadOperationStatus.CLEANUP_PENDING
        assert op.last_error_code == "StorageOperationError"
        assert op.upload_lease_token is None
        assert op.upload_lease_expires_at is None
        assert fake_db.fresh_commit_count == 1

    @pytest.mark.asyncio
    async def test_file_size_mismatch_does_not_result_in_unsafe_deletion(
        self,
        monkeypatch: pytest.MonkeyPatch,
        fake_db: _FakeUploadDatabase,
        sample_knowledge_base: KnowledgeBase,
        mock_storage: AsyncMock,
        validated_metadata: ValidatedFileMetadata,
        upload_form: KnowledgeDocumentUploadForm,
        workspace_id: UUID,
        actor_user_id: UUID,
    ) -> None:
        _enable_valid_file_validation(monkeypatch, validated_metadata)

        async def wrong_size_put(
            chunks,
            *,
            namespace: str,
            storage_key: str | None = None,
            max_bytes: int | None = None,
        ) -> StoredObjectMetadata:
            return StoredObjectMetadata(
                storage_key=storage_key or "",
                size_bytes=1,
                sha256=VALID_SHA256,
            )

        mock_storage.put.side_effect = wrong_size_put
        session = fake_db.make_request_session()

        with pytest.raises(StorageIntegrityError):
            await _run_upload(
                db=session,  # type: ignore[arg-type]
                storage=mock_storage,
                workspace_id=workspace_id,
                knowledge_base_id=sample_knowledge_base.id,
                actor_user_id=actor_user_id,
                form=upload_form,
            )

        mock_storage.delete.assert_not_awaited()
        assert fake_db.documents == {}
        op = next(iter(fake_db.operations.values()))
        assert op.status == KnowledgeDocumentUploadOperationStatus.CLEANUP_PENDING
        assert op.last_error_code == "StorageIntegrityError"
        assert op.upload_lease_token is None
        assert fake_db.fresh_commit_count == 1

    @pytest.mark.asyncio
    async def test_database_flush_failure_marks_cleanup_pending_when_possible(
        self,
        monkeypatch: pytest.MonkeyPatch,
        fake_db: _FakeUploadDatabase,
        sample_knowledge_base: KnowledgeBase,
        mock_storage: AsyncMock,
        validated_metadata: ValidatedFileMetadata,
        upload_form: KnowledgeDocumentUploadForm,
        workspace_id: UUID,
        actor_user_id: UUID,
    ) -> None:
        _enable_valid_file_validation(monkeypatch, validated_metadata)
        fake_db.flush_side_effects = [None, RuntimeError("Database flush failed.")]
        session = fake_db.make_request_session()

        with pytest.raises(RuntimeError, match="Database flush failed"):
            await _run_upload(
                db=session,  # type: ignore[arg-type]
                storage=mock_storage,
                workspace_id=workspace_id,
                knowledge_base_id=sample_knowledge_base.id,
                actor_user_id=actor_user_id,
                form=upload_form,
            )

        assert fake_db.rollback_count == 1
        mock_storage.delete.assert_not_awaited()
        assert fake_db.commit_count == 2
        op = next(iter(fake_db.operations.values()))
        assert op.status == KnowledgeDocumentUploadOperationStatus.CLEANUP_PENDING
        assert op.last_error_code == "RuntimeError"
        assert op.upload_lease_token is None
        assert fake_db.fresh_commit_count == 1

    @pytest.mark.asyncio
    async def test_database_flush_failure_preserves_operation_if_cleanup_update_fails(
        self,
        monkeypatch: pytest.MonkeyPatch,
        fake_db: _FakeUploadDatabase,
        sample_knowledge_base: KnowledgeBase,
        mock_storage: AsyncMock,
        validated_metadata: ValidatedFileMetadata,
        upload_form: KnowledgeDocumentUploadForm,
        workspace_id: UUID,
        actor_user_id: UUID,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        _enable_valid_file_validation(monkeypatch, validated_metadata)
        fake_db.flush_side_effects = [None, RuntimeError("Database flush failed.")]
        fake_db.fresh_execute_error = RuntimeError("Verification database down.")
        session = fake_db.make_request_session()

        with pytest.raises(RuntimeError, match="Database flush failed"):
            await _run_upload(
                db=session,  # type: ignore[arg-type]
                storage=mock_storage,
                workspace_id=workspace_id,
                knowledge_base_id=sample_knowledge_base.id,
                actor_user_id=actor_user_id,
                form=upload_form,
            )

        assert fake_db.rollback_count == 1
        mock_storage.delete.assert_not_awaited()
        op = next(iter(fake_db.operations.values()))
        assert op.status == KnowledgeDocumentUploadOperationStatus.STORED
        assert "preserving durable operation for recovery" in caplog.text

    @pytest.mark.asyncio
    async def test_duplicate_slug_preserves_error_translation(
        self,
        monkeypatch: pytest.MonkeyPatch,
        fake_db: _FakeUploadDatabase,
        sample_knowledge_base: KnowledgeBase,
        mock_storage: AsyncMock,
        validated_metadata: ValidatedFileMetadata,
        upload_form: KnowledgeDocumentUploadForm,
        workspace_id: UUID,
        actor_user_id: UUID,
    ) -> None:
        _enable_valid_file_validation(monkeypatch, validated_metadata)

        original = Exception("duplicate slug")
        original.diag = SimpleNamespace(
            constraint_name=upload_service.SLUG_UNIQUE_CONSTRAINT
        )
        fake_db.flush_side_effects = [None, IntegrityError("INSERT", {}, original)]
        session = fake_db.make_request_session()

        with pytest.raises(DuplicateDocumentSlugError):
            await _run_upload(
                db=session,  # type: ignore[arg-type]
                storage=mock_storage,
                workspace_id=workspace_id,
                knowledge_base_id=sample_knowledge_base.id,
                actor_user_id=actor_user_id,
                form=upload_form,
            )

        assert fake_db.rollback_count == 1
        mock_storage.delete.assert_not_awaited()
        op = next(iter(fake_db.operations.values()))
        assert op.status == KnowledgeDocumentUploadOperationStatus.CLEANUP_PENDING
        assert op.last_error_code == "IntegrityError"
        assert fake_db.fresh_commit_count == 1

    @pytest.mark.asyncio
    async def test_final_commit_error_with_completed_confirmed_returns_success(
        self,
        monkeypatch: pytest.MonkeyPatch,
        fake_db: _FakeUploadDatabase,
        sample_knowledge_base: KnowledgeBase,
        mock_storage: AsyncMock,
        validated_metadata: ValidatedFileMetadata,
        upload_form: KnowledgeDocumentUploadForm,
        workspace_id: UUID,
        actor_user_id: UUID,
    ) -> None:
        _enable_valid_file_validation(monkeypatch, validated_metadata)
        fake_db.commit_side_effects = [
            None,
            None,
            RuntimeError("Commit acknowledgment lost."),
        ]
        fake_db.fresh_completed_override = True
        session = fake_db.make_request_session()

        response = await _run_upload(
            db=session,  # type: ignore[arg-type]
            storage=mock_storage,
            workspace_id=workspace_id,
            knowledge_base_id=sample_knowledge_base.id,
            actor_user_id=actor_user_id,
            form=upload_form,
        )

        assert response.title == "Returns Policy"
        assert fake_db.rollback_count == 1
        mock_storage.delete.assert_not_awaited()
        assert fake_db.fresh_execute_count == 1
        assert fake_db.fresh_commit_count == 0

    @pytest.mark.asyncio
    async def test_uncertain_final_commit_with_stored_state_never_deletes_file(
        self,
        monkeypatch: pytest.MonkeyPatch,
        fake_db: _FakeUploadDatabase,
        sample_knowledge_base: KnowledgeBase,
        mock_storage: AsyncMock,
        validated_metadata: ValidatedFileMetadata,
        upload_form: KnowledgeDocumentUploadForm,
        workspace_id: UUID,
        actor_user_id: UUID,
    ) -> None:
        _enable_valid_file_validation(monkeypatch, validated_metadata)
        fake_db.commit_side_effects = [
            None,
            None,
            RuntimeError("Final commit failed."),
        ]
        session = fake_db.make_request_session()

        with pytest.raises(RuntimeError, match="Final commit failed"):
            await _run_upload(
                db=session,  # type: ignore[arg-type]
                storage=mock_storage,
                workspace_id=workspace_id,
                knowledge_base_id=sample_knowledge_base.id,
                actor_user_id=actor_user_id,
                form=upload_form,
            )

        assert fake_db.rollback_count == 1
        mock_storage.delete.assert_not_awaited()
        assert fake_db.documents == {}
        assert fake_db.versions == {}
        assert fake_db.ingestion_jobs == {}
        op = next(iter(fake_db.operations.values()))
        assert op.status == KnowledgeDocumentUploadOperationStatus.STORED
        assert fake_db.fresh_commit_count == 0

    @pytest.mark.asyncio
    async def test_ingestion_job_flush_failure_rolls_back_and_marks_cleanup_pending(
        self,
        monkeypatch: pytest.MonkeyPatch,
        fake_db: _FakeUploadDatabase,
        sample_knowledge_base: KnowledgeBase,
        mock_storage: AsyncMock,
        validated_metadata: ValidatedFileMetadata,
        upload_form: KnowledgeDocumentUploadForm,
        workspace_id: UUID,
        actor_user_id: UUID,
    ) -> None:
        _enable_valid_file_validation(monkeypatch, validated_metadata)
        # Flushes: 1=PREPARED op, 2=document, 3=version, 4=current_version_id, 5=ingestion_job
        fake_db.flush_side_effects = [
            None,
            None,
            None,
            None,
            RuntimeError("Ingestion job flush failed."),
        ]
        session = fake_db.make_request_session()

        with pytest.raises(RuntimeError, match="Ingestion job flush failed"):
            await _run_upload(
                db=session,  # type: ignore[arg-type]
                storage=mock_storage,
                workspace_id=workspace_id,
                knowledge_base_id=sample_knowledge_base.id,
                actor_user_id=actor_user_id,
                form=upload_form,
            )

        assert fake_db.rollback_count == 1
        assert fake_db.documents == {}
        assert fake_db.versions == {}
        assert fake_db.ingestion_jobs == {}
        assert fake_db.commit_count == 2
        mock_storage.delete.assert_not_awaited()

        op = next(iter(fake_db.operations.values()))
        assert op.status == KnowledgeDocumentUploadOperationStatus.CLEANUP_PENDING
        assert op.document_id is None
        assert op.version_id is None
        assert op.upload_lease_token is None
        assert op.last_error_code == "RuntimeError"
        assert fake_db.fresh_commit_count == 1

    @pytest.mark.asyncio
    async def test_verification_database_unavailable_never_causes_unsafe_cleanup(
        self,
        monkeypatch: pytest.MonkeyPatch,
        fake_db: _FakeUploadDatabase,
        sample_knowledge_base: KnowledgeBase,
        mock_storage: AsyncMock,
        validated_metadata: ValidatedFileMetadata,
        upload_form: KnowledgeDocumentUploadForm,
        workspace_id: UUID,
        actor_user_id: UUID,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        _enable_valid_file_validation(monkeypatch, validated_metadata)
        fake_db.commit_side_effects = [
            None,
            None,
            RuntimeError("Original final commit error."),
        ]
        fake_db.fresh_execute_error = RuntimeError("Verification database unavailable.")
        session = fake_db.make_request_session()

        with pytest.raises(RuntimeError, match="Original final commit error"):
            await _run_upload(
                db=session,  # type: ignore[arg-type]
                storage=mock_storage,
                workspace_id=workspace_id,
                knowledge_base_id=sample_knowledge_base.id,
                actor_user_id=actor_user_id,
                form=upload_form,
            )

        assert fake_db.rollback_count == 1
        mock_storage.delete.assert_not_awaited()
        assert "preserving stored file and durable operation" in caplog.text

    @pytest.mark.asyncio
    async def test_cancellation_propagates_without_cleanup(
        self,
        monkeypatch: pytest.MonkeyPatch,
        fake_db: _FakeUploadDatabase,
        sample_knowledge_base: KnowledgeBase,
        mock_storage: AsyncMock,
        validated_metadata: ValidatedFileMetadata,
        upload_form: KnowledgeDocumentUploadForm,
        workspace_id: UUID,
        actor_user_id: UUID,
    ) -> None:
        _enable_valid_file_validation(monkeypatch, validated_metadata)
        fake_db.commit_side_effects = [
            None,
            None,
            asyncio.CancelledError(),
        ]
        session = fake_db.make_request_session()

        with pytest.raises(asyncio.CancelledError):
            await _run_upload(
                db=session,  # type: ignore[arg-type]
                storage=mock_storage,
                workspace_id=workspace_id,
                knowledge_base_id=sample_knowledge_base.id,
                actor_user_id=actor_user_id,
                form=upload_form,
            )

        mock_storage.delete.assert_not_awaited()
        assert fake_db.session_factory_calls == 0
