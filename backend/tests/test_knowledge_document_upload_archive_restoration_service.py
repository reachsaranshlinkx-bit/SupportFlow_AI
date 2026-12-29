"""Unit tests for the database archive restoration service."""

from __future__ import annotations

from collections.abc import AsyncIterable, AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy.exc import IntegrityError

from app.models.knowledge import KnowledgeSourceType
from app.models.knowledge_upload import (
    KnowledgeDocumentUploadOperation,
    KnowledgeDocumentUploadOperationStatus,
)
from app.models.knowledge_upload_archive import (
    KnowledgeDocumentUploadArchiveBatchStatus,
    KnowledgeDocumentUploadArchiveEvent,
    KnowledgeDocumentUploadArchiveEventType,
    KnowledgeDocumentUploadArchiveItem,
)
from app.services import knowledge_document_upload_archive_restoration_service as svc
from app.services.knowledge_document_upload_archive_format import (
    ARCHIVE_FORMAT_VERSION,
    build_upload_operation_snapshot,
    calculate_snapshot_sha256,
    canonical_json_bytes,
    serialize_archive_batch,
)
from app.services.storage.base import StorageBackend, StoredObjectMetadata
from app.services.storage.exceptions import ObjectNotFoundError

pytestmark = pytest.mark.unit

FIXED_NOW = datetime(2026, 12, 7, 11, 0, 0, tzinfo=UTC)


class FakeStorage(StorageBackend):
    """In-memory StorageBackend for unit testing bounded reads."""

    def __init__(self, objects: dict[str, bytes] | None = None) -> None:
        self.objects: dict[str, bytes] = dict(objects or {})

    async def put(
        self,
        chunks: AsyncIterable[bytes],
        *,
        namespace: str,
        storage_key: str | None = None,
        max_bytes: int | None = None,
    ) -> StoredObjectMetadata:
        raise NotImplementedError

    def open_read(
        self,
        storage_key: str,
        *,
        chunk_size: int = 1024 * 1024,
    ) -> AsyncIterator[bytes]:
        async def _iter() -> AsyncIterator[bytes]:
            if storage_key not in self.objects:
                raise ObjectNotFoundError("Missing object.")
            payload = self.objects[storage_key]
            for offset in range(0, len(payload), chunk_size):
                yield payload[offset : offset + chunk_size]

        return _iter()

    async def delete(self, storage_key: str) -> None:
        raise NotImplementedError

    async def exists(self, storage_key: str) -> bool:
        return storage_key in self.objects


@dataclass
class FakeDBState:
    batches: dict[UUID, Any] = field(default_factory=dict)
    items: list[KnowledgeDocumentUploadArchiveItem] = field(default_factory=list)
    events: list[KnowledgeDocumentUploadArchiveEvent] = field(default_factory=list)
    workspaces: set[UUID] = field(default_factory=set)
    kbs: dict[UUID, UUID] = field(default_factory=dict)
    docs: dict[UUID, tuple[UUID, UUID]] = field(default_factory=dict)
    versions: dict[UUID, Any] = field(default_factory=dict)
    users: set[UUID] = field(default_factory=set)
    operations: dict[UUID, KnowledgeDocumentUploadOperation] = field(
        default_factory=dict
    )
    fail_on_event_flush: bool = False
    fail_on_integrity_flush: bool = False
    on_batch_lock: Any = None


class _ScalarResult:
    def __init__(self, values: list[Any]) -> None:
        self._values = values

    def all(self) -> list[Any]:
        return list(self._values)


class _ExecuteResult:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def all(self) -> list[Any]:
        return list(self._rows)


class FakeAsyncSession:
    """Minimal AsyncSession double simulating transactional rollback."""

    def __init__(self, state: FakeDBState) -> None:
        self.state = state
        self._pending_ops: list[KnowledgeDocumentUploadOperation] = []
        self._pending_events: list[KnowledgeDocumentUploadArchiveEvent] = []
        self._in_tx = False

    @asynccontextmanager
    async def begin(self) -> AsyncIterator[FakeAsyncSession]:
        self._in_tx = True
        try:
            yield self
            for op in self._pending_ops:
                self.state.operations[op.id] = op
            self.state.events.extend(self._pending_events)
        except Exception:
            self._pending_ops.clear()
            self._pending_events.clear()
            raise
        finally:
            self._in_tx = False

    def add(self, obj: Any) -> None:
        if isinstance(obj, KnowledgeDocumentUploadOperation):
            self._pending_ops.append(obj)
        elif isinstance(obj, KnowledgeDocumentUploadArchiveEvent):
            self._pending_events.append(obj)

    def add_all(self, objs: list[Any]) -> None:
        for obj in objs:
            self.add(obj)

    async def flush(self) -> None:
        if self._pending_events and self.state.fail_on_event_flush:
            raise RuntimeError("Simulated audit event insert failure.")
        if self._pending_ops and self.state.fail_on_integrity_flush:
            raise IntegrityError("INSERT", {}, Exception("duplicate key"))

    async def scalar(self, stmt: Any) -> Any:
        sql = str(stmt)
        params = stmt.compile().params
        if "SELECT now()" in sql:
            return FIXED_NOW
        if "FROM knowledge_document_upload_archive_batches" in sql:
            batch_id = next(iter(params.values()))
            if "FOR UPDATE" in sql and self.state.on_batch_lock is not None:
                callback = self.state.on_batch_lock
                self.state.on_batch_lock = None
                callback(self.state)
            return _ScalarResult([self.state.batches.get(batch_id)])._values[0]
        raise AssertionError(f"Unexpected scalar query: {sql}")

    async def scalars(self, stmt: Any) -> _ScalarResult:
        sql = str(stmt)
        params = stmt.compile().params
        if "FROM knowledge_document_upload_archive_items" in sql:
            batch_id = next(iter(params.values()))
            items = [i for i in self.state.items if i.batch_id == batch_id]
            items.sort(key=lambda i: i.operation_id)
            return _ScalarResult(items)
        if "FROM workspaces" in sql:
            ids = set(next(iter(params.values())))
            return _ScalarResult([wid for wid in self.state.workspaces if wid in ids])
        if "FROM knowledge_document_versions" in sql:
            ids = set(next(iter(params.values())))
            return _ScalarResult(
                [ver for vid, ver in self.state.versions.items() if vid in ids]
            )
        if "FROM users" in sql:
            ids = set(next(iter(params.values())))
            return _ScalarResult([uid for uid in self.state.users if uid in ids])
        if "FROM knowledge_document_upload_operations" in sql:
            param_values = list(params.values())
            ids = set(param_values[0])
            keys = set(param_values[1])
            matches = [
                op
                for op in self.state.operations.values()
                if op.id in ids or op.storage_key in keys
            ]
            return _ScalarResult(matches)
        raise AssertionError(f"Unexpected scalars query: {sql}")

    async def execute(self, stmt: Any) -> _ExecuteResult:
        sql = str(stmt)
        params = stmt.compile().params
        if "FROM knowledge_bases" in sql:
            ids = set(next(iter(params.values())))
            rows = [
                SimpleNamespace(id=kb_id, workspace_id=ws_id)
                for kb_id, ws_id in self.state.kbs.items()
                if kb_id in ids
            ]
            return _ExecuteResult(rows)
        if "FROM knowledge_documents" in sql:
            ids = set(next(iter(params.values())))
            rows = [
                SimpleNamespace(id=doc_id, workspace_id=ws_id, knowledge_base_id=kb_id)
                for doc_id, (ws_id, kb_id) in self.state.docs.items()
                if doc_id in ids
            ]
            return _ExecuteResult(rows)
        raise AssertionError(f"Unexpected execute query: {sql}")


class FakeSessionFactory:
    def __init__(self, state: FakeDBState) -> None:
        self.state = state

    @asynccontextmanager
    async def __call__(self) -> AsyncIterator[FakeAsyncSession]:
        yield FakeAsyncSession(self.state)


def _seed_purged_fixture(
    *,
    status: str = KnowledgeDocumentUploadArchiveBatchStatus.PURGED.value,
    include_actor: bool = True,
) -> tuple[UUID, FakeDBState, FakeStorage, list[KnowledgeDocumentUploadOperation]]:
    ws_id = uuid4()
    kb_id = uuid4()
    actor_id = uuid4()
    doc_id = uuid4()
    ver_id = uuid4()
    batch_id = uuid4()

    op1_id = uuid4()
    op1_key = f"workspaces/{ws_id}/kb/{kb_id}/{op1_id}/guide.pdf"
    op1 = KnowledgeDocumentUploadOperation(
        id=op1_id,
        workspace_id=ws_id,
        knowledge_base_id=kb_id,
        actor_user_id=actor_id,
        document_id=doc_id,
        version_id=ver_id,
        storage_key=op1_key,
        original_filename="guide.pdf",
        mime_type="application/pdf",
        size_bytes=2048,
        source_file_sha256="a" * 64,
        status=KnowledgeDocumentUploadOperationStatus.COMPLETED.value,
        attempt_count=1,
        last_attempt_at=FIXED_NOW - timedelta(minutes=10),
        next_attempt_at=None,
        last_error_code=None,
        upload_lease_token=None,
        upload_lease_expires_at=None,
        recovery_lease_token=None,
        recovery_lease_expires_at=None,
        completed_at=FIXED_NOW - timedelta(minutes=9),
        cleaned_at=None,
        created_at=FIXED_NOW - timedelta(minutes=12),
        updated_at=FIXED_NOW - timedelta(minutes=9),
    )

    op2_id = uuid4()
    op2_key = f"workspaces/{ws_id}/kb/{kb_id}/{op2_id}/failed.pdf"
    op2 = KnowledgeDocumentUploadOperation(
        id=op2_id,
        workspace_id=ws_id,
        knowledge_base_id=kb_id,
        actor_user_id=None,
        document_id=None,
        version_id=None,
        storage_key=op2_key,
        original_filename="failed.pdf",
        mime_type="application/pdf",
        size_bytes=512,
        source_file_sha256=None,
        status=KnowledgeDocumentUploadOperationStatus.CLEANED.value,
        attempt_count=5,
        last_attempt_at=FIXED_NOW - timedelta(minutes=15),
        next_attempt_at=None,
        last_error_code="StorageOperationError",
        upload_lease_token=None,
        upload_lease_expires_at=None,
        recovery_lease_token=None,
        recovery_lease_expires_at=None,
        completed_at=None,
        cleaned_at=FIXED_NOW - timedelta(minutes=14),
        created_at=FIXED_NOW - timedelta(minutes=20),
        updated_at=FIXED_NOW - timedelta(minutes=14),
    )

    snap1 = build_upload_operation_snapshot(op1)
    snap2 = build_upload_operation_snapshot(op2)
    serialized = serialize_archive_batch(
        archive_batch_id=batch_id, snapshots=[snap1, snap2]
    )

    archive_key = f"knowledge-upload-archives/{batch_id.hex}"
    batch = SimpleNamespace(
        id=batch_id,
        status=status,
        archive_key=archive_key,
        format_version=ARCHIVE_FORMAT_VERSION,
        item_count=2,
        archive_size_bytes=serialized.archive_size_bytes,
        records_sha256=serialized.records_sha256,
        manifest_sha256=serialized.manifest_sha256,
        archive_sha256=serialized.archive_sha256,
    )
    items = [
        KnowledgeDocumentUploadArchiveItem(
            id=uuid4(),
            batch_id=batch_id,
            operation_id=op1_id,
            snapshot_sha256=calculate_snapshot_sha256(snap1),
            snapshot=snap1,
        ),
        KnowledgeDocumentUploadArchiveItem(
            id=uuid4(),
            batch_id=batch_id,
            operation_id=op2_id,
            snapshot_sha256=calculate_snapshot_sha256(snap2),
            snapshot=snap2,
        ),
    ]

    state = FakeDBState(
        batches={batch_id: batch},
        items=items,
        workspaces={ws_id},
        kbs={kb_id: ws_id},
        docs={doc_id: (ws_id, kb_id)},
        versions={
            ver_id: SimpleNamespace(
                id=ver_id,
                workspace_id=ws_id,
                document_id=doc_id,
                source_type=KnowledgeSourceType.UPLOAD.value,
                storage_key=op1_key,
                original_filename="guide.pdf",
                mime_type="application/pdf",
                size_bytes=2048,
                source_file_sha256="a" * 64,
            )
        },
        users={actor_id} if include_actor else set(),
    )
    storage = FakeStorage({archive_key: serialized.archive_bytes})
    return batch_id, state, storage, [op1, op2]


@pytest.mark.asyncio
async def test_restore_purged_batch_success_and_idempotent_repeat() -> None:
    batch_id, state, storage, ops = _seed_purged_fixture()
    factory = FakeSessionFactory(state)

    result = await svc.restore_purged_archive_batch(
        session_factory=factory,  # type: ignore[arg-type]
        storage=storage,
        batch_id=batch_id,
        now=lambda: FIXED_NOW,
    )

    assert result.outcome == svc.UploadArchiveRestorationOutcome.RESTORED
    assert result.status == "purged"
    assert result.total_item_count == 2
    assert result.restored_count == 2
    assert result.already_restored_count == 0
    assert result.actor_references_cleared_count == 0
    assert len(state.operations) == 2
    assert state.operations[ops[0].id].status == "completed"
    assert state.operations[ops[1].id].status == "cleaned"
    assert len(state.events) == 1
    assert (
        state.events[0].event_type
        == KnowledgeDocumentUploadArchiveEventType.RESTORE_COMPLETED.value
    )
    assert state.events[0].details == {
        "total_item_count": 2,
        "restored_count": 2,
        "already_restored_count": 0,
        "actor_references_cleared_count": 0,
        "archive_format_version": ARCHIVE_FORMAT_VERSION,
        "restored_at": FIXED_NOW.isoformat(),
    }

    repeat = await svc.restore_purged_archive_batch(
        session_factory=factory,  # type: ignore[arg-type]
        storage=storage,
        batch_id=batch_id,
        now=lambda: FIXED_NOW,
    )
    assert repeat.outcome == svc.UploadArchiveRestorationOutcome.ALREADY_RESTORED
    assert repeat.restored_count == 0
    assert repeat.already_restored_count == 2
    assert len(state.events) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status",
    [
        KnowledgeDocumentUploadArchiveBatchStatus.PREPARED.value,
        KnowledgeDocumentUploadArchiveBatchStatus.ARCHIVE_WRITTEN.value,
        KnowledgeDocumentUploadArchiveBatchStatus.VERIFIED.value,
        KnowledgeDocumentUploadArchiveBatchStatus.MANUAL_REVIEW.value,
    ],
)
async def test_restore_rejects_non_purged_status(status: str) -> None:
    batch_id, state, storage, _ = _seed_purged_fixture(status=status)
    result = await svc.restore_purged_archive_batch(
        session_factory=FakeSessionFactory(state),  # type: ignore[arg-type]
        storage=storage,
        batch_id=batch_id,
    )
    assert result.outcome == svc.UploadArchiveRestorationOutcome.INELIGIBLE_STATUS
    assert state.operations == {}


@pytest.mark.asyncio
async def test_restore_rejects_missing_workspace_kb_and_invalid_doc_version() -> None:
    batch_id, state, storage, ops = _seed_purged_fixture()
    state.workspaces.clear()
    res_ws = await svc.restore_purged_archive_batch(
        session_factory=FakeSessionFactory(state),  # type: ignore[arg-type]
        storage=storage,
        batch_id=batch_id,
    )
    assert (
        res_ws.outcome == svc.UploadArchiveRestorationOutcome.REFERENCE_INTEGRITY_ERROR
    )
    assert res_ws.error_code == "MissingWorkspaceReference"

    batch_id, state, storage, ops = _seed_purged_fixture()
    state.kbs.clear()
    res_kb = await svc.restore_purged_archive_batch(
        session_factory=FakeSessionFactory(state),  # type: ignore[arg-type]
        storage=storage,
        batch_id=batch_id,
    )
    assert (
        res_kb.outcome == svc.UploadArchiveRestorationOutcome.REFERENCE_INTEGRITY_ERROR
    )
    assert res_kb.error_code == "MissingKnowledgeBaseReference"

    batch_id, state, storage, ops = _seed_purged_fixture()
    ver_id = ops[0].version_id
    assert ver_id is not None
    state.versions[ver_id].size_bytes = 999999
    res_ver = await svc.restore_purged_archive_batch(
        session_factory=FakeSessionFactory(state),  # type: ignore[arg-type]
        storage=storage,
        batch_id=batch_id,
    )
    assert (
        res_ver.outcome == svc.UploadArchiveRestorationOutcome.REFERENCE_INTEGRITY_ERROR
    )
    assert res_ver.error_code == "VersionMetadataMismatch"
    assert state.operations == {}


@pytest.mark.asyncio
async def test_restore_clears_missing_actor_user_and_reports_count() -> None:
    batch_id, state, storage, ops = _seed_purged_fixture(include_actor=False)
    result = await svc.restore_purged_archive_batch(
        session_factory=FakeSessionFactory(state),  # type: ignore[arg-type]
        storage=storage,
        batch_id=batch_id,
        now=lambda: FIXED_NOW,
    )
    assert result.outcome == svc.UploadArchiveRestorationOutcome.RESTORED
    assert result.actor_references_cleared_count == 1
    assert state.operations[ops[0].id].actor_user_id is None


@pytest.mark.asyncio
async def test_restore_detects_operation_conflict_and_storage_key_conflict() -> None:
    batch_id, state, storage, ops = _seed_purged_fixture()
    conflicting = KnowledgeDocumentUploadOperation(
        id=ops[0].id,
        workspace_id=ops[0].workspace_id,
        knowledge_base_id=ops[0].knowledge_base_id,
        actor_user_id=ops[0].actor_user_id,
        document_id=ops[0].document_id,
        version_id=ops[0].version_id,
        storage_key=ops[0].storage_key,
        original_filename="different.pdf",
        mime_type=ops[0].mime_type,
        size_bytes=ops[0].size_bytes,
        source_file_sha256=ops[0].source_file_sha256,
        status=ops[0].status,
        attempt_count=ops[0].attempt_count,
        completed_at=ops[0].completed_at,
        created_at=ops[0].created_at,
        updated_at=ops[0].updated_at,
    )
    state.operations[ops[0].id] = conflicting

    res_conflict = await svc.restore_purged_archive_batch(
        session_factory=FakeSessionFactory(state),  # type: ignore[arg-type]
        storage=storage,
        batch_id=batch_id,
    )
    assert res_conflict.outcome == svc.UploadArchiveRestorationOutcome.CONFLICT
    assert res_conflict.error_code == "UploadOperationConflict"
    assert ops[1].id not in state.operations
    assert state.events == []

    batch_id2, state2, storage2, ops2 = _seed_purged_fixture()
    other_id = uuid4()
    state2.operations[other_id] = KnowledgeDocumentUploadOperation(
        id=other_id,
        workspace_id=ops2[0].workspace_id,
        knowledge_base_id=ops2[0].knowledge_base_id,
        storage_key=ops2[0].storage_key,
        original_filename="other.pdf",
        mime_type="application/pdf",
        size_bytes=123,
        status=KnowledgeDocumentUploadOperationStatus.CLEANED.value,
        attempt_count=1,
        cleaned_at=FIXED_NOW,
        created_at=FIXED_NOW,
        updated_at=FIXED_NOW,
    )
    res_key = await svc.restore_purged_archive_batch(
        session_factory=FakeSessionFactory(state2),  # type: ignore[arg-type]
        storage=storage2,
        batch_id=batch_id2,
    )
    assert res_key.outcome == svc.UploadArchiveRestorationOutcome.CONFLICT
    assert res_key.error_code == "StorageKeyConflict"
    assert ops2[0].id not in state2.operations


@pytest.mark.asyncio
async def test_restore_rejects_oversized_corrupted_and_invalid_snapshot() -> None:
    batch_id, state, storage, _ = _seed_purged_fixture()
    res_size = await svc.restore_purged_archive_batch(
        session_factory=FakeSessionFactory(state),  # type: ignore[arg-type]
        storage=storage,
        batch_id=batch_id,
        config=svc.UploadArchiveRestorationConfig(max_archive_bytes=16, chunk_size=8),
    )
    assert res_size.outcome == svc.UploadArchiveRestorationOutcome.VERIFICATION_FAILED
    assert res_size.error_code == "StorageLimitExceededError"

    archive_key = state.batches[batch_id].archive_key
    storage.objects[archive_key] = b"corrupted" + storage.objects[archive_key][9:]
    res_corrupt = await svc.restore_purged_archive_batch(
        session_factory=FakeSessionFactory(state),  # type: ignore[arg-type]
        storage=storage,
        batch_id=batch_id,
    )
    assert (
        res_corrupt.outcome == svc.UploadArchiveRestorationOutcome.VERIFICATION_FAILED
    )
    assert res_corrupt.error_code == "ArchiveChecksumMismatch"


@pytest.mark.asyncio
async def test_restore_snapshot_validation_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    batch_id, state, storage, _ = _seed_purged_fixture()
    monkeypatch.setattr(
        svc,
        "verify_archive_payload",
        lambda **kwargs: None,
    )
    bad_snapshot = dict(state.items[0].snapshot)
    bad_snapshot["snapshot_version"] = 999
    bad_record = canonical_json_bytes(bad_snapshot)
    archive_key = state.batches[batch_id].archive_key
    storage.objects[archive_key] = b'{"manifest":1}\n' + bad_record + b"\n"

    res = await svc.restore_purged_archive_batch(
        session_factory=FakeSessionFactory(state),  # type: ignore[arg-type]
        storage=storage,
        batch_id=batch_id,
    )
    assert res.outcome == svc.UploadArchiveRestorationOutcome.SNAPSHOT_VALIDATION_FAILED
    assert res.error_code == "UnsupportedSnapshotVersion"


@pytest.mark.asyncio
async def test_restore_rolls_back_when_audit_event_flush_fails() -> None:
    batch_id, state, storage, _ = _seed_purged_fixture()
    state.fail_on_event_flush = True

    with pytest.raises(RuntimeError, match="Simulated audit event insert failure"):
        await svc.restore_purged_archive_batch(
            session_factory=FakeSessionFactory(state),  # type: ignore[arg-type]
            storage=storage,
            batch_id=batch_id,
            now=lambda: FIXED_NOW,
        )

    assert state.operations == {}
    assert state.events == []


@pytest.mark.asyncio
async def test_restore_translates_integrity_error_to_conflict() -> None:
    batch_id, state, storage, _ = _seed_purged_fixture()
    state.fail_on_integrity_flush = True

    res = await svc.restore_purged_archive_batch(
        session_factory=FakeSessionFactory(state),  # type: ignore[arg-type]
        storage=storage,
        batch_id=batch_id,
        now=lambda: FIXED_NOW,
    )
    assert res.outcome == svc.UploadArchiveRestorationOutcome.CONFLICT
    assert res.error_code == "DatabaseIntegrityConflict"
    assert state.operations == {}


@pytest.mark.parametrize("bad_val", [True, False, 1.5, "1024", None])
def test_restoration_config_rejects_non_int_types(bad_val: Any) -> None:
    with pytest.raises(TypeError):
        svc.UploadArchiveRestorationConfig(max_archive_bytes=bad_val)
    with pytest.raises(TypeError):
        svc.UploadArchiveRestorationConfig(chunk_size=bad_val)


@pytest.mark.parametrize("bad_val", [0, -1])
def test_restoration_config_rejects_non_positive_ints(bad_val: int) -> None:
    with pytest.raises(ValueError):
        svc.UploadArchiveRestorationConfig(max_archive_bytes=bad_val)
    with pytest.raises(ValueError):
        svc.UploadArchiveRestorationConfig(chunk_size=bad_val)


@pytest.mark.asyncio
async def test_restore_rejects_non_upload_version_source_type() -> None:
    batch_id, state, storage, ops = _seed_purged_fixture()
    ver_id = ops[0].version_id
    assert ver_id is not None
    state.versions[ver_id].source_type = KnowledgeSourceType.EDITOR.value

    res = await svc.restore_purged_archive_batch(
        session_factory=FakeSessionFactory(state),  # type: ignore[arg-type]
        storage=storage,
        batch_id=batch_id,
    )
    assert res.outcome == svc.UploadArchiveRestorationOutcome.REFERENCE_INTEGRITY_ERROR
    assert res.error_code == "VersionMetadataMismatch"
    assert state.operations == {}


@pytest.mark.asyncio
async def test_restore_aborts_if_batch_or_item_mutates_before_lock() -> None:
    batch_id, state, storage, _ = _seed_purged_fixture()
    state.on_batch_lock = lambda st: setattr(
        st.batches[batch_id], "archive_key", "knowledge-upload-archives/mutated"
    )
    res_batch = await svc.restore_purged_archive_batch(
        session_factory=FakeSessionFactory(state),  # type: ignore[arg-type]
        storage=storage,
        batch_id=batch_id,
    )
    assert res_batch.outcome == svc.UploadArchiveRestorationOutcome.VERIFICATION_FAILED
    assert res_batch.error_code == "ArchiveBatchChangedDuringRestore"
    assert state.operations == {}

    batch_id2, state2, storage2, _ = _seed_purged_fixture()

    def _mutate_item_snapshot(st: FakeDBState) -> None:
        mutated = dict(st.items[0].snapshot)
        mutated["original_filename"] = "tampered.pdf"
        st.items[0].snapshot = mutated

    state2.on_batch_lock = _mutate_item_snapshot
    res_item = await svc.restore_purged_archive_batch(
        session_factory=FakeSessionFactory(state2),  # type: ignore[arg-type]
        storage=storage2,
        batch_id=batch_id2,
    )
    assert res_item.outcome == svc.UploadArchiveRestorationOutcome.VERIFICATION_FAILED
    assert res_item.error_code == "ArchiveItemsChangedDuringRestore"
    assert state2.operations == {}


@pytest.mark.asyncio
async def test_restore_datetime_naive_conflict_vs_aware_timezone_match() -> None:
    from datetime import timezone

    batch_id, state, storage, ops = _seed_purged_fixture()
    # Seed matching operations, but op1 has a naive created_at timestamp -> must CONFLICT.
    op1 = ops[0]
    naive_op1 = KnowledgeDocumentUploadOperation(
        id=op1.id,
        workspace_id=op1.workspace_id,
        knowledge_base_id=op1.knowledge_base_id,
        actor_user_id=op1.actor_user_id,
        document_id=op1.document_id,
        version_id=op1.version_id,
        storage_key=op1.storage_key,
        original_filename=op1.original_filename,
        mime_type=op1.mime_type,
        size_bytes=op1.size_bytes,
        source_file_sha256=op1.source_file_sha256,
        status=op1.status,
        attempt_count=op1.attempt_count,
        last_attempt_at=op1.last_attempt_at,
        next_attempt_at=None,
        last_error_code=op1.last_error_code,
        completed_at=op1.completed_at,
        cleaned_at=None,
        created_at=op1.created_at.replace(tzinfo=None),
        updated_at=op1.updated_at,
    )
    state.operations[op1.id] = naive_op1
    res_naive = await svc.restore_purged_archive_batch(
        session_factory=FakeSessionFactory(state),  # type: ignore[arg-type]
        storage=storage,
        batch_id=batch_id,
    )
    assert res_naive.outcome == svc.UploadArchiveRestorationOutcome.CONFLICT
    assert res_naive.error_code == "UploadOperationConflict"

    # Aware non-UTC timestamp equivalent to the UTC value -> ALREADY_RESTORED.
    plus_530 = timezone(timedelta(hours=5, minutes=30))
    aware_op1 = KnowledgeDocumentUploadOperation(
        id=op1.id,
        workspace_id=op1.workspace_id,
        knowledge_base_id=op1.knowledge_base_id,
        actor_user_id=op1.actor_user_id,
        document_id=op1.document_id,
        version_id=op1.version_id,
        storage_key=op1.storage_key,
        original_filename=op1.original_filename,
        mime_type=op1.mime_type,
        size_bytes=op1.size_bytes,
        source_file_sha256=op1.source_file_sha256,
        status=op1.status,
        attempt_count=op1.attempt_count,
        last_attempt_at=op1.last_attempt_at,
        next_attempt_at=None,
        last_error_code=op1.last_error_code,
        completed_at=op1.completed_at,
        cleaned_at=None,
        created_at=op1.created_at.astimezone(plus_530),
        updated_at=op1.updated_at,
    )
    state.operations[op1.id] = aware_op1
    state.operations[ops[1].id] = ops[1]
    res_aware = await svc.restore_purged_archive_batch(
        session_factory=FakeSessionFactory(state),  # type: ignore[arg-type]
        storage=storage,
        batch_id=batch_id,
    )
    assert res_aware.outcome == svc.UploadArchiveRestorationOutcome.ALREADY_RESTORED


@pytest.mark.asyncio
async def test_restore_nulls_non_existent_event_actor_user_id() -> None:
    batch_id, state, storage, _ = _seed_purged_fixture()
    missing_caller_actor = uuid4()

    res = await svc.restore_purged_archive_batch(
        session_factory=FakeSessionFactory(state),  # type: ignore[arg-type]
        storage=storage,
        batch_id=batch_id,
        actor_user_id=missing_caller_actor,
        now=lambda: FIXED_NOW,
    )
    assert res.outcome == svc.UploadArchiveRestorationOutcome.RESTORED
    assert len(state.events) == 1
    assert state.events[0].actor_user_id is None


@pytest.mark.asyncio
async def test_preview_purged_batch_restoration_is_read_only_and_reports_counts() -> (
    None
):
    batch_id, state, storage, ops = _seed_purged_fixture(include_actor=False)
    factory = FakeSessionFactory(state)

    preview = await svc.preview_purged_archive_batch_restoration(
        session_factory=factory,  # type: ignore[arg-type]
        storage=storage,
        batch_id=batch_id,
    )
    assert preview.outcome == svc.UploadArchiveRestorationOutcome.DRY_RUN_READY
    assert preview.total_item_count == 2
    assert preview.restored_count == 2
    assert preview.already_restored_count == 0
    assert preview.actor_references_cleared_count == 1
    assert state.operations == {}
    assert state.events == []

    # When both operations already exist, preview reports ALREADY_RESTORED.
    ops[0].actor_user_id = None
    state.operations[ops[0].id] = ops[0]
    state.operations[ops[1].id] = ops[1]
    preview_done = await svc.preview_purged_archive_batch_restoration(
        session_factory=factory,  # type: ignore[arg-type]
        storage=storage,
        batch_id=batch_id,
    )
    assert preview_done.outcome == svc.UploadArchiveRestorationOutcome.ALREADY_RESTORED
    assert preview_done.restored_count == 0
    assert preview_done.already_restored_count == 2
    assert state.events == []
