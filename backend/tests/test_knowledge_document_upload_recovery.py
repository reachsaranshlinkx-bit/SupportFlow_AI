"""Offline unit tests for durable upload recovery worker and lease fencing."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.sql.dml import Update
from sqlalchemy.sql.elements import BinaryExpression, BindParameter, Null
from sqlalchemy.sql.functions import FunctionElement

from app.cli.recover_knowledge_uploads import build_arg_parser, resolve_recovery_config
from app.core.config import Settings
from app.models.knowledge import KnowledgeDocumentVersion, KnowledgeSourceType
from app.models.knowledge_upload import (
    KnowledgeDocumentUploadOperation,
    KnowledgeDocumentUploadOperationStatus,
)
from app.services.knowledge_document_upload_recovery import (
    REFERENCED_ERROR_CODE,
    UploadRecoveryConfig,
    UploadRecoveryOutcome,
    compute_retry_delay_seconds,
    run_upload_recovery_batch,
)
from app.services.storage import StorageBackend
from app.services.storage.exceptions import ObjectNotFoundError, StorageOperationError

pytestmark = pytest.mark.unit


def _make_config(
    *,
    batch_size: int = 10,
    lease_seconds: float = 60,
    prepared_grace_seconds: int = 300,
    stored_grace_seconds: int = 300,
    max_attempts: int = 3,
    base_backoff_seconds: int = 10,
    max_backoff_seconds: int = 30,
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


def _make_operation(
    *,
    status: KnowledgeDocumentUploadOperationStatus,
    updated_at: datetime,
    created_at: datetime | None = None,
    attempt_count: int = 0,
    next_attempt_at: datetime | None = None,
    document_id: UUID | None = None,
    version_id: UUID | None = None,
    storage_key: str | None = None,
    upload_lease_token: UUID | None = None,
    upload_lease_expires_at: datetime | None = None,
    recovery_lease_token: UUID | None = None,
    recovery_lease_expires_at: datetime | None = None,
) -> KnowledgeDocumentUploadOperation:
    op_id = uuid4()
    resolved_created = created_at or updated_at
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
        id=op_id,
        workspace_id=uuid4(),
        knowledge_base_id=uuid4(),
        actor_user_id=uuid4(),
        document_id=document_id,
        version_id=version_id,
        storage_key=storage_key or f"knowledge-documents/{op_id.hex}",
        original_filename="guide.pdf",
        mime_type="application/pdf",
        size_bytes=128,
        source_file_sha256=sha,
        status=status,
        attempt_count=attempt_count,
        next_attempt_at=next_attempt_at,
        upload_lease_token=upload_lease_token,
        upload_lease_expires_at=upload_lease_expires_at,
        recovery_lease_token=recovery_lease_token,
        recovery_lease_expires_at=recovery_lease_expires_at,
        completed_at=(
            updated_at
            if status == KnowledgeDocumentUploadOperationStatus.COMPLETED
            else None
        ),
        created_at=resolved_created,
        updated_at=updated_at,
    )


class _FakeScalarResult:
    def __init__(self, items: list[KnowledgeDocumentUploadOperation]) -> None:
        self._items = items

    def all(self) -> list[KnowledgeDocumentUploadOperation]:
        return list(self._items)


class _FakeExecuteResult:
    def __init__(self, rows: list[tuple]) -> None:
        self._rows = rows

    def scalar_one_or_none(self):
        if not self._rows:
            return None
        return self._rows[0][0]

    def first(self):
        if not self._rows:
            return None
        return self._rows[0]


def _eval_sql_value(expr, *, db_now: datetime):
    if isinstance(expr, Null):
        return None
    if isinstance(expr, BindParameter):
        return expr.value
    if isinstance(expr, FunctionElement):
        return db_now
    if isinstance(expr, BinaryExpression) and isinstance(expr.left, FunctionElement):
        right_val = expr.right.value
        return db_now + right_val
    return expr


class _FakeDatabase:
    """In-memory transactional fake simulating PostgreSQL row locking & fenced SQL."""

    def __init__(self, *, now_fn: Callable[[], datetime] | None = None) -> None:
        self.operations: dict[UUID, KnowledgeDocumentUploadOperation] = {}
        self.versions: list[KnowledgeDocumentVersion] = []
        self.locked_rows: set[UUID] = set()
        self.active_transactions: int = 0
        self.fail_on_finalize_update: bool = False
        self.now_fn = now_fn or (lambda: datetime.now(UTC))

    def now(self) -> datetime:
        return self.now_fn()

    def add_operation(self, op: KnowledgeDocumentUploadOperation) -> None:
        self.operations[op.id] = op

    def add_version_reference(self, op: KnowledgeDocumentUploadOperation) -> None:
        doc_id = op.document_id or uuid4()
        version_id = op.version_id or uuid4()
        self.versions.append(
            KnowledgeDocumentVersion(
                id=version_id,
                workspace_id=op.workspace_id,
                document_id=doc_id,
                version_number=1,
                version_label="v1.0",
                source_type=KnowledgeSourceType.UPLOAD,
                storage_key=op.storage_key,
                original_filename=op.original_filename,
                mime_type=op.mime_type,
                size_bytes=op.size_bytes,
                source_file_sha256="a" * 64,
            )
        )

    def session_factory(self):
        return _FakeSessionContext(self)


class _FakeSessionContext:
    def __init__(self, db: _FakeDatabase) -> None:
        self._db = db
        self._session = _FakeAsyncSession(db)

    async def __aenter__(self) -> _FakeAsyncSession:
        self._db.active_transactions += 1
        return self._session

    async def __aexit__(self, exc_type, exc, tb) -> bool:
        if not self._session._committed:
            await self._session.rollback()
        self._db.active_transactions -= 1
        return False


class _FakeAsyncSession:
    def __init__(self, db: _FakeDatabase) -> None:
        self._db = db
        self._staged: dict[UUID, KnowledgeDocumentUploadOperation] = {}
        self._held_locks: set[UUID] = set()
        self._committed = False
        self._is_finalize_session = False

    async def scalars(self, stmt) -> _FakeScalarResult:
        compiled = stmt.compile(dialect=postgresql.dialect())
        params = compiled.params
        db_now = self._db.now()

        max_attempts = params["attempt_count_1"]
        claim_time = params.get("next_attempt_at_1", db_now)
        prepared_cutoff = params.get("updated_at_1", claim_time)
        stored_cutoff = params.get("updated_at_2", claim_time)
        limit = params["param_1"]

        skip_locked = bool(
            stmt._for_update_arg is not None and stmt._for_update_arg.skip_locked
        )

        candidates: list[KnowledgeDocumentUploadOperation] = []
        for op in self._db.operations.values():
            if skip_locked and op.id in self._db.locked_rows:
                continue
            if op.attempt_count >= max_attempts:
                continue
            if op.next_attempt_at is not None and op.next_attempt_at > claim_time:
                continue
            if (
                op.upload_lease_expires_at is not None
                and op.upload_lease_expires_at > claim_time
            ):
                continue
            if (
                op.recovery_lease_expires_at is not None
                and op.recovery_lease_expires_at > claim_time
            ):
                continue

            if op.status == KnowledgeDocumentUploadOperationStatus.CLEANUP_PENDING:
                eligible = True
            elif op.status == KnowledgeDocumentUploadOperationStatus.PREPARED:
                if op.upload_lease_expires_at is not None:
                    eligible = op.upload_lease_expires_at <= claim_time
                else:
                    eligible = op.attempt_count > 0 or op.updated_at <= prepared_cutoff
            elif op.status == KnowledgeDocumentUploadOperationStatus.STORED:
                if op.upload_lease_expires_at is not None:
                    eligible = op.upload_lease_expires_at <= claim_time
                else:
                    eligible = op.attempt_count > 0 or op.updated_at <= stored_cutoff
            else:
                eligible = False

            if eligible:
                candidates.append(op)

        candidates.sort(
            key=lambda item: (
                0 if item.next_attempt_at is None else 1,
                item.next_attempt_at or item.created_at,
                item.created_at,
            )
        )
        selected = candidates[:limit]

        result_items: list[KnowledgeDocumentUploadOperation] = []
        for op in selected:
            if skip_locked:
                self._db.locked_rows.add(op.id)
                self._held_locks.add(op.id)
            clone = deepcopy(op)
            self._staged[op.id] = clone
            result_items.append(clone)

        return _FakeScalarResult(result_items)

    async def scalar(self, stmt):
        entity = stmt.column_descriptions[0]["entity"]
        compiled = stmt.compile(dialect=postgresql.dialect())
        params = compiled.params

        if (
            entity is KnowledgeDocumentVersion or getattr(entity, "key", None) == "id"
        ) and "storage_key_1" in params:
            key = params["storage_key_1"]
            for version in self._db.versions:
                if version.storage_key == key:
                    return version.id
            return None

        op_id = params["id_1"]
        for_update = stmt._for_update_arg is not None
        if for_update:
            self._is_finalize_session = True
            if self._db.fail_on_finalize_update:
                raise RuntimeError("Database unavailable during finalization.")

        op = self._db.operations.get(op_id)
        if op is None:
            return None
        if "workspace_id_1" in params and op.workspace_id != params["workspace_id_1"]:
            return None

        if for_update:
            self._db.locked_rows.add(op.id)
            self._held_locks.add(op.id)

        clone = deepcopy(op)
        self._staged[op.id] = clone
        return clone

    async def execute(self, stmt) -> _FakeExecuteResult:
        if not isinstance(stmt, Update):
            raise TypeError(f"Unexpected statement type in fake execute: {stmt}")

        compiled = stmt.compile(dialect=postgresql.dialect())
        params = compiled.params
        db_now = self._db.now()

        # Simulate conditional UPDATE ... WHERE ... RETURNING ownership predicates.
        op_id = params["id_1"]
        workspace_id = params["workspace_id_1"]
        allowed_statuses = tuple(params["status_1"])
        expected_recovery_token = params["recovery_lease_token_1"]
        now_cutoff = params.get("recovery_lease_expires_at_1", db_now)

        # Fail if DB failure is injected for non-heartbeat finalization updates.
        updated_keys = {col.key for col in stmt._values}
        if (
            self._db.fail_on_finalize_update
            and "cleaned_at" in updated_keys
            or (self._db.fail_on_finalize_update and "last_error_code" in updated_keys)
        ):
            self._is_finalize_session = True
            raise RuntimeError("Database unavailable during finalization.")

        op = self._staged.get(op_id) or self._db.operations.get(op_id)
        if op is None:
            return _FakeExecuteResult([])

        matches = (
            op.workspace_id == workspace_id
            and str(op.status) in allowed_statuses
            and op.recovery_lease_token == expected_recovery_token
            and op.recovery_lease_expires_at is not None
            and op.recovery_lease_expires_at > now_cutoff
            and op.upload_lease_token is None
        )
        if not matches:
            return _FakeExecuteResult([])

        updated = deepcopy(op)
        for col, expr in stmt._values.items():
            setattr(updated, col.key, _eval_sql_value(expr, db_now=db_now))

        self._staged[op_id] = updated

        returning_cols = list(stmt._returning)
        row = tuple(getattr(updated, col.key) for col in returning_cols)
        return _FakeExecuteResult([row])

    async def commit(self) -> None:
        if self._db.fail_on_finalize_update and self._is_finalize_session:
            raise RuntimeError("Database commit unavailable.")
        for op_id, staged in self._staged.items():
            self._db.operations[op_id] = deepcopy(staged)
        self._db.locked_rows.difference_update(self._held_locks)
        self._held_locks.clear()
        self._committed = True

    async def rollback(self) -> None:
        self._staged.clear()
        self._db.locked_rows.difference_update(self._held_locks)
        self._held_locks.clear()


def _make_storage(
    *,
    db: _FakeDatabase,
    existing_keys: set[str] | None = None,
) -> AsyncMock:
    store = set(existing_keys or set())
    storage = AsyncMock(spec=StorageBackend)

    async def fake_exists(key: str) -> bool:
        assert db.active_transactions == 0, "Storage exists called inside DB tx!"
        return key in store

    async def fake_delete(key: str) -> None:
        assert db.active_transactions == 0, "Storage delete called inside DB tx!"
        if key not in store:
            raise ObjectNotFoundError("Missing object.")
        store.remove(key)

    storage.exists = AsyncMock(side_effect=fake_exists)
    storage.delete = AsyncMock(side_effect=fake_delete)
    return storage


class TestKnowledgeDocumentUploadRecovery:
    """Offline unit tests for durable upload recovery and lease fencing."""

    @pytest.mark.asyncio
    async def test_stale_prepared_with_no_file_marks_cleaned(self) -> None:
        now = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
        db = _FakeDatabase(now_fn=lambda: now)
        op = _make_operation(
            status=KnowledgeDocumentUploadOperationStatus.PREPARED,
            updated_at=now - timedelta(minutes=10),
        )
        db.add_operation(op)
        storage = _make_storage(db=db, existing_keys=set())

        result = await run_upload_recovery_batch(
            session_factory=db.session_factory,
            storage=storage,
            config=_make_config(),
            now=lambda: now,
        )

        persisted = db.operations[op.id]
        assert result.claimed_count == 1
        assert result.cleaned_missing_count == 1
        assert persisted.status == KnowledgeDocumentUploadOperationStatus.CLEANED
        assert persisted.cleaned_at == now
        assert persisted.attempt_count == 1
        assert persisted.next_attempt_at is None
        assert persisted.last_error_code is None
        assert persisted.recovery_lease_token is None
        assert persisted.recovery_lease_expires_at is None
        storage.exists.assert_awaited_once_with(op.storage_key)
        storage.delete.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_stale_prepared_with_existing_file_deletes_and_marks_cleaned(
        self,
    ) -> None:
        now = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
        db = _FakeDatabase(now_fn=lambda: now)
        op = _make_operation(
            status=KnowledgeDocumentUploadOperationStatus.PREPARED,
            updated_at=now - timedelta(minutes=10),
        )
        db.add_operation(op)
        storage = _make_storage(db=db, existing_keys={op.storage_key})

        result = await run_upload_recovery_batch(
            session_factory=db.session_factory,
            storage=storage,
            config=_make_config(),
            now=lambda: now,
        )

        persisted = db.operations[op.id]
        assert result.cleaned_deleted_count == 1
        assert persisted.status == KnowledgeDocumentUploadOperationStatus.CLEANED
        assert persisted.cleaned_at == now
        assert persisted.attempt_count == 1
        assert persisted.recovery_lease_token is None
        storage.delete.assert_awaited_once_with(op.storage_key)

    @pytest.mark.asyncio
    async def test_active_upload_lease_prevents_recovery_claim(self) -> None:
        now = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
        db = _FakeDatabase(now_fn=lambda: now)
        upload_token = uuid4()
        op = _make_operation(
            status=KnowledgeDocumentUploadOperationStatus.PREPARED,
            updated_at=now - timedelta(hours=1),
            upload_lease_token=upload_token,
            upload_lease_expires_at=now + timedelta(seconds=30),
        )
        db.add_operation(op)
        storage = _make_storage(db=db, existing_keys={op.storage_key})

        result = await run_upload_recovery_batch(
            session_factory=db.session_factory,
            storage=storage,
            config=_make_config(prepared_grace_seconds=0),
            now=lambda: now,
        )

        assert result.claimed_count == 0
        assert db.operations[op.id].upload_lease_token == upload_token
        storage.exists.assert_not_awaited()
        storage.delete.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_expired_upload_lease_permits_recovery_claim_and_clears_upload_lease(
        self,
    ) -> None:
        now = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
        db = _FakeDatabase(now_fn=lambda: now)
        op = _make_operation(
            status=KnowledgeDocumentUploadOperationStatus.PREPARED,
            updated_at=now - timedelta(seconds=10),
            upload_lease_token=uuid4(),
            upload_lease_expires_at=now - timedelta(seconds=1),
        )
        db.add_operation(op)
        storage = _make_storage(db=db, existing_keys={op.storage_key})

        # Capture lease state right after claim (before deletion finalizes).
        claimed_snapshot: list[tuple[UUID | None, UUID | None]] = []
        orig_exists = storage.exists.side_effect

        async def inspect_during_io(key: str) -> bool:
            current = db.operations[op.id]
            claimed_snapshot.append(
                (current.upload_lease_token, current.recovery_lease_token)
            )
            return await orig_exists(key)

        storage.exists = AsyncMock(side_effect=inspect_during_io)

        result = await run_upload_recovery_batch(
            session_factory=db.session_factory,
            storage=storage,
            config=_make_config(prepared_grace_seconds=300),
            now=lambda: now,
        )

        assert result.claimed_count == 1
        assert result.cleaned_deleted_count == 1
        assert claimed_snapshot[0][0] is None
        assert claimed_snapshot[0][1] is not None
        persisted = db.operations[op.id]
        assert persisted.status == KnowledgeDocumentUploadOperationStatus.CLEANED
        assert persisted.upload_lease_token is None
        assert persisted.recovery_lease_token is None

    @pytest.mark.asyncio
    async def test_fresh_prepared_and_stored_within_grace_are_not_claimed(
        self,
    ) -> None:
        now = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
        db = _FakeDatabase(now_fn=lambda: now)
        fresh_prepared = _make_operation(
            status=KnowledgeDocumentUploadOperationStatus.PREPARED,
            updated_at=now - timedelta(seconds=30),
        )
        fresh_stored = _make_operation(
            status=KnowledgeDocumentUploadOperationStatus.STORED,
            updated_at=now - timedelta(seconds=30),
        )
        db.add_operation(fresh_prepared)
        db.add_operation(fresh_stored)
        storage = _make_storage(
            db=db,
            existing_keys={fresh_prepared.storage_key, fresh_stored.storage_key},
        )

        result = await run_upload_recovery_batch(
            session_factory=db.session_factory,
            storage=storage,
            config=_make_config(prepared_grace_seconds=300, stored_grace_seconds=300),
            now=lambda: now,
        )

        assert result.claimed_count == 0
        storage.exists.assert_not_awaited()
        storage.delete.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_stale_stored_with_no_document_references_cleans_up(self) -> None:
        now = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
        db = _FakeDatabase(now_fn=lambda: now)
        op = _make_operation(
            status=KnowledgeDocumentUploadOperationStatus.STORED,
            updated_at=now - timedelta(minutes=10),
        )
        db.add_operation(op)
        storage = _make_storage(db=db, existing_keys={op.storage_key})

        result = await run_upload_recovery_batch(
            session_factory=db.session_factory,
            storage=storage,
            config=_make_config(),
            now=lambda: now,
        )

        persisted = db.operations[op.id]
        assert result.cleaned_deleted_count == 1
        assert persisted.status == KnowledgeDocumentUploadOperationStatus.CLEANED
        assert persisted.cleaned_at == now
        storage.delete.assert_awaited_once_with(op.storage_key)

    @pytest.mark.asyncio
    async def test_referenced_operation_moves_to_manual_review_and_is_not_reclaimed(
        self,
    ) -> None:
        now = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
        db = _FakeDatabase(now_fn=lambda: now)
        op = _make_operation(
            status=KnowledgeDocumentUploadOperationStatus.STORED,
            updated_at=now - timedelta(minutes=10),
        )
        db.add_operation(op)
        db.add_version_reference(op)
        storage = _make_storage(db=db, existing_keys={op.storage_key})

        result = await run_upload_recovery_batch(
            session_factory=db.session_factory,
            storage=storage,
            config=_make_config(),
            now=lambda: now,
        )

        persisted = db.operations[op.id]
        assert result.skipped_referenced_count == 1
        assert persisted.status == KnowledgeDocumentUploadOperationStatus.MANUAL_REVIEW
        assert persisted.next_attempt_at is None
        assert persisted.upload_lease_token is None
        assert persisted.upload_lease_expires_at is None
        assert persisted.recovery_lease_token is None
        assert persisted.recovery_lease_expires_at is None
        assert persisted.last_error_code == REFERENCED_ERROR_CODE
        assert persisted.attempt_count == 1
        storage.exists.assert_not_awaited()
        storage.delete.assert_not_awaited()

        # Subsequent batches must not reclaim MANUAL_REVIEW or burn attempt_count.
        follow_up = await run_upload_recovery_batch(
            session_factory=db.session_factory,
            storage=storage,
            config=_make_config(),
            now=lambda: now + timedelta(hours=1),
        )
        assert follow_up.claimed_count == 0
        assert db.operations[op.id].attempt_count == 1

    @pytest.mark.asyncio
    async def test_cleanup_pending_with_successful_deletion(self) -> None:
        now = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
        db = _FakeDatabase(now_fn=lambda: now)
        op = _make_operation(
            status=KnowledgeDocumentUploadOperationStatus.CLEANUP_PENDING,
            updated_at=now,
        )
        db.add_operation(op)
        storage = _make_storage(db=db, existing_keys={op.storage_key})

        result = await run_upload_recovery_batch(
            session_factory=db.session_factory,
            storage=storage,
            config=_make_config(),
            now=lambda: now,
        )

        persisted = db.operations[op.id]
        assert result.cleaned_deleted_count == 1
        assert persisted.status == KnowledgeDocumentUploadOperationStatus.CLEANED
        assert persisted.cleaned_at == now
        assert persisted.recovery_lease_token is None
        storage.delete.assert_awaited_once_with(op.storage_key)

    @pytest.mark.asyncio
    async def test_cleanup_pending_with_missing_file_marks_cleaned(self) -> None:
        now = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
        db = _FakeDatabase(now_fn=lambda: now)
        op = _make_operation(
            status=KnowledgeDocumentUploadOperationStatus.CLEANUP_PENDING,
            updated_at=now,
        )
        db.add_operation(op)
        storage = _make_storage(db=db, existing_keys=set())

        result = await run_upload_recovery_batch(
            session_factory=db.session_factory,
            storage=storage,
            config=_make_config(),
            now=lambda: now,
        )

        persisted = db.operations[op.id]
        assert result.cleaned_missing_count == 1
        assert persisted.status == KnowledgeDocumentUploadOperationStatus.CLEANED
        assert persisted.cleaned_at == now
        storage.delete.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_storage_verification_failure_schedules_retry_not_cleaned(
        self,
    ) -> None:
        now = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
        db = _FakeDatabase(now_fn=lambda: now)
        op = _make_operation(
            status=KnowledgeDocumentUploadOperationStatus.PREPARED,
            updated_at=now - timedelta(minutes=10),
        )
        db.add_operation(op)
        storage = _make_storage(db=db, existing_keys=set())
        storage.exists.side_effect = StorageOperationError("Storage check failed.")

        result = await run_upload_recovery_batch(
            session_factory=db.session_factory,
            storage=storage,
            config=_make_config(
                max_attempts=3,
                base_backoff_seconds=10,
                max_backoff_seconds=30,
            ),
            now=lambda: now,
        )

        persisted = db.operations[op.id]
        assert result.retry_scheduled_count == 1
        assert persisted.status == KnowledgeDocumentUploadOperationStatus.PREPARED
        assert persisted.cleaned_at is None
        assert persisted.attempt_count == 1
        assert persisted.last_attempt_at == now
        assert persisted.last_error_code == "StorageOperationError"
        assert persisted.next_attempt_at == now + timedelta(seconds=10)
        assert persisted.recovery_lease_token is None
        assert persisted.recovery_lease_expires_at is None
        storage.delete.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_deletion_failure_schedules_bounded_exponential_backoff(
        self,
    ) -> None:
        t0 = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
        current_time = t0
        db = _FakeDatabase(now_fn=lambda: current_time)
        op = _make_operation(
            status=KnowledgeDocumentUploadOperationStatus.CLEANUP_PENDING,
            updated_at=t0,
        )
        db.add_operation(op)
        storage = _make_storage(db=db, existing_keys={op.storage_key})
        storage.delete.side_effect = StorageOperationError("Disk write error.")

        config = _make_config(
            max_attempts=4,
            base_backoff_seconds=10,
            max_backoff_seconds=25,
        )

        # Attempt 1 -> delay 10s
        res1 = await run_upload_recovery_batch(
            session_factory=db.session_factory,
            storage=storage,
            config=config,
            now=lambda: current_time,
        )
        assert res1.retry_scheduled_count == 1
        assert db.operations[op.id].attempt_count == 1
        assert db.operations[op.id].next_attempt_at == t0 + timedelta(seconds=10)

        # Attempt 2 at t0 + 10s -> delay 20s
        current_time = t0 + timedelta(seconds=10)
        res2 = await run_upload_recovery_batch(
            session_factory=db.session_factory,
            storage=storage,
            config=config,
            now=lambda: current_time,
        )
        assert res2.retry_scheduled_count == 1
        assert db.operations[op.id].attempt_count == 2
        assert db.operations[op.id].next_attempt_at == current_time + timedelta(
            seconds=20
        )

        # Attempt 3 at current_time + 20s -> delay capped at max_backoff_seconds (25s)
        current_time = current_time + timedelta(seconds=20)
        res3 = await run_upload_recovery_batch(
            session_factory=db.session_factory,
            storage=storage,
            config=config,
            now=lambda: current_time,
        )
        assert res3.retry_scheduled_count == 1
        assert db.operations[op.id].attempt_count == 3
        assert db.operations[op.id].next_attempt_at == current_time + timedelta(
            seconds=25
        )

    @pytest.mark.asyncio
    async def test_maximum_retry_handling_stops_automatic_retries(self) -> None:
        now = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
        db = _FakeDatabase(now_fn=lambda: now)
        op = _make_operation(
            status=KnowledgeDocumentUploadOperationStatus.CLEANUP_PENDING,
            updated_at=now - timedelta(minutes=5),
            attempt_count=2,
            next_attempt_at=now - timedelta(seconds=1),
        )
        db.add_operation(op)
        storage = _make_storage(db=db, existing_keys={op.storage_key})
        storage.delete.side_effect = StorageOperationError("Permanent failure.")

        config = _make_config(max_attempts=3)
        res1 = await run_upload_recovery_batch(
            session_factory=db.session_factory,
            storage=storage,
            config=config,
            now=lambda: now,
        )

        persisted = db.operations[op.id]
        assert res1.max_retries_exceeded_count == 1
        assert (
            persisted.status == KnowledgeDocumentUploadOperationStatus.CLEANUP_PENDING
        )
        assert persisted.attempt_count == 3
        assert persisted.next_attempt_at is None
        assert persisted.cleaned_at is None
        assert persisted.recovery_lease_token is None
        assert persisted.last_error_code == "StorageOperationError"

        # A subsequent run must not re-claim an exhausted operation.
        res2 = await run_upload_recovery_batch(
            session_factory=db.session_factory,
            storage=storage,
            config=config,
            now=lambda: now + timedelta(hours=1),
        )
        assert res2.claimed_count == 0

    @pytest.mark.asyncio
    async def test_recovery_worker_renews_lease_during_slow_storage_io(self) -> None:
        t0 = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
        clock_now = t0
        db = _FakeDatabase(now_fn=lambda: clock_now)
        op = _make_operation(
            status=KnowledgeDocumentUploadOperationStatus.CLEANUP_PENDING,
            updated_at=t0 - timedelta(minutes=5),
        )
        db.add_operation(op)
        storage = _make_storage(db=db, existing_keys={op.storage_key})

        observed_expiries: list[datetime | None] = []
        orig_delete = storage.delete.side_effect

        async def slow_delete(key: str) -> None:
            nonlocal clock_now
            observed_expiries.append(db.operations[op.id].recovery_lease_expires_at)
            # Advance clock slightly inside lease window and allow heartbeat to fire.
            clock_now = t0 + timedelta(seconds=5)
            await asyncio.sleep(0.08)
            observed_expiries.append(db.operations[op.id].recovery_lease_expires_at)
            await orig_delete(key)

        storage.delete = AsyncMock(side_effect=slow_delete)

        result = await run_upload_recovery_batch(
            session_factory=db.session_factory,
            storage=storage,
            config=_make_config(
                lease_seconds=10,
                heartbeat_interval_seconds=0.02,
            ),
            now=lambda: clock_now,
        )

        assert result.cleaned_deleted_count == 1
        assert observed_expiries[0] == t0 + timedelta(seconds=10)
        assert observed_expiries[1] is not None
        assert observed_expiries[1] > observed_expiries[0]

    @pytest.mark.asyncio
    async def test_old_worker_cannot_finalize_cleaned_after_losing_ownership(
        self,
    ) -> None:
        t0 = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
        clock_now = t0
        db = _FakeDatabase(now_fn=lambda: clock_now)
        op = _make_operation(
            status=KnowledgeDocumentUploadOperationStatus.CLEANUP_PENDING,
            updated_at=t0 - timedelta(minutes=5),
        )
        db.add_operation(op)
        storage = _make_storage(db=db, existing_keys={op.storage_key})

        orig_delete = storage.delete.side_effect
        new_worker_token = uuid4()

        async def hijack_before_finalize(key: str) -> None:
            nonlocal clock_now
            await orig_delete(key)
            # Simulate Worker A's lease expiring and Worker B claiming the row.
            clock_now = t0 + timedelta(seconds=61)
            stolen = deepcopy(db.operations[op.id])
            stolen.recovery_lease_token = new_worker_token
            stolen.recovery_lease_expires_at = clock_now + timedelta(seconds=60)
            stolen.attempt_count = 2
            db.operations[op.id] = stolen

        storage.delete = AsyncMock(side_effect=hijack_before_finalize)

        result = await run_upload_recovery_batch(
            session_factory=db.session_factory,
            storage=storage,
            config=_make_config(lease_seconds=60),
            now=lambda: clock_now,
        )

        assert result.skipped_lease_lost_count == 1
        persisted = db.operations[op.id]
        # Worker B's token and state must remain completely intact!
        assert (
            persisted.status == KnowledgeDocumentUploadOperationStatus.CLEANUP_PENDING
        )
        assert persisted.recovery_lease_token == new_worker_token
        assert persisted.attempt_count == 2
        assert persisted.cleaned_at is None

    @pytest.mark.asyncio
    async def test_old_worker_cannot_schedule_retry_after_losing_ownership(
        self,
    ) -> None:
        t0 = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
        clock_now = t0
        db = _FakeDatabase(now_fn=lambda: clock_now)
        op = _make_operation(
            status=KnowledgeDocumentUploadOperationStatus.CLEANUP_PENDING,
            updated_at=t0 - timedelta(minutes=5),
        )
        db.add_operation(op)
        storage = _make_storage(db=db, existing_keys={op.storage_key})

        new_worker_token = uuid4()

        async def fail_after_reclaim(key: str) -> None:
            nonlocal clock_now
            clock_now = t0 + timedelta(seconds=61)
            stolen = deepcopy(db.operations[op.id])
            stolen.recovery_lease_token = new_worker_token
            stolen.recovery_lease_expires_at = clock_now + timedelta(seconds=60)
            stolen.next_attempt_at = clock_now + timedelta(seconds=60)
            stolen.attempt_count = 2
            db.operations[op.id] = stolen
            raise StorageOperationError("Slow delete failed after lease loss.")

        storage.delete = AsyncMock(side_effect=fail_after_reclaim)

        result = await run_upload_recovery_batch(
            session_factory=db.session_factory,
            storage=storage,
            config=_make_config(lease_seconds=60),
            now=lambda: clock_now,
        )

        assert result.skipped_lease_lost_count == 1
        persisted = db.operations[op.id]
        assert persisted.recovery_lease_token == new_worker_token
        assert persisted.attempt_count == 2
        assert persisted.last_error_code is None
        assert persisted.next_attempt_at == clock_now + timedelta(seconds=60)

    @pytest.mark.asyncio
    async def test_completed_operation_is_never_claimed_or_deleted(self) -> None:
        now = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
        db = _FakeDatabase(now_fn=lambda: now)
        op = _make_operation(
            status=KnowledgeDocumentUploadOperationStatus.COMPLETED,
            updated_at=now - timedelta(hours=1),
            document_id=uuid4(),
            version_id=uuid4(),
        )
        db.add_operation(op)
        storage = _make_storage(db=db, existing_keys={op.storage_key})

        result = await run_upload_recovery_batch(
            session_factory=db.session_factory,
            storage=storage,
            config=_make_config(),
            now=lambda: now,
        )

        assert result.claimed_count == 0
        storage.exists.assert_not_awaited()
        storage.delete.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_concurrent_commit_to_completed_after_claim_skips_deletion(
        self,
    ) -> None:
        now = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
        db = _FakeDatabase(now_fn=lambda: now)
        op = _make_operation(
            status=KnowledgeDocumentUploadOperationStatus.STORED,
            updated_at=now - timedelta(minutes=10),
        )
        db.add_operation(op)
        storage = _make_storage(db=db, existing_keys={op.storage_key})

        original_exists = storage.exists.side_effect

        async def simulate_slow_request_completion(key: str) -> bool:
            # While worker ran storage.exists(), the in-flight request committed COMPLETED.
            committed = deepcopy(db.operations[op.id])
            committed.status = KnowledgeDocumentUploadOperationStatus.COMPLETED
            committed.document_id = uuid4()
            committed.version_id = uuid4()
            committed.completed_at = now
            committed.upload_lease_token = None
            committed.upload_lease_expires_at = None
            committed.recovery_lease_token = None
            committed.recovery_lease_expires_at = None
            db.operations[op.id] = committed
            db.add_version_reference(committed)
            return await original_exists(key)

        storage.exists = AsyncMock(side_effect=simulate_slow_request_completion)

        result = await run_upload_recovery_batch(
            session_factory=db.session_factory,
            storage=storage,
            config=_make_config(),
            now=lambda: now,
        )

        assert result.skipped_completed_count == 1
        assert (
            db.operations[op.id].status
            == KnowledgeDocumentUploadOperationStatus.COMPLETED
        )
        storage.delete.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_idempotent_repeated_execution_and_db_unavailable_recovery(
        self,
    ) -> None:
        now = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
        db = _FakeDatabase(now_fn=lambda: now)
        op = _make_operation(
            status=KnowledgeDocumentUploadOperationStatus.CLEANUP_PENDING,
            updated_at=now,
        )
        db.add_operation(op)
        storage = _make_storage(db=db, existing_keys={op.storage_key})

        # First pass deletes object, but DB goes down during CLEANED finalization.
        db.fail_on_finalize_update = True
        res1 = await run_upload_recovery_batch(
            session_factory=db.session_factory,
            storage=storage,
            config=_make_config(lease_seconds=30),
            now=lambda: now,
        )
        assert res1.db_error_count == 1
        assert (
            db.operations[op.id].status
            == KnowledgeDocumentUploadOperationStatus.CLEANUP_PENDING
        )

        # DB recovers; after lease expiry, second pass sees missing object and marks CLEANED.
        db.fail_on_finalize_update = False
        res2 = await run_upload_recovery_batch(
            session_factory=db.session_factory,
            storage=storage,
            config=_make_config(lease_seconds=30),
            now=lambda: now + timedelta(seconds=31),
        )
        assert res2.cleaned_missing_count == 1
        assert (
            db.operations[op.id].status
            == KnowledgeDocumentUploadOperationStatus.CLEANED
        )

        # Third pass is an idempotent no-op.
        res3 = await run_upload_recovery_batch(
            session_factory=db.session_factory,
            storage=storage,
            config=_make_config(lease_seconds=30),
            now=lambda: now + timedelta(minutes=5),
        )
        assert res3.claimed_count == 0

    @pytest.mark.asyncio
    async def test_multiple_workers_claim_operations_concurrently_without_overlap(
        self,
    ) -> None:
        now = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
        db = _FakeDatabase(now_fn=lambda: now)
        ops = [
            _make_operation(
                status=KnowledgeDocumentUploadOperationStatus.CLEANUP_PENDING,
                updated_at=now - timedelta(seconds=10 - idx),
            )
            for idx in range(4)
        ]
        for op in ops:
            db.add_operation(op)

        storage = _make_storage(db=db, existing_keys={op.storage_key for op in ops})
        config = _make_config(batch_size=2, lease_seconds=60)

        res_a, res_b = await asyncio.gather(
            run_upload_recovery_batch(
                session_factory=db.session_factory,
                storage=storage,
                config=config,
                now=lambda: now,
            ),
            run_upload_recovery_batch(
                session_factory=db.session_factory,
                storage=storage,
                config=config,
                now=lambda: now,
            ),
        )

        ids_a = {o.operation_id for o in res_a.outcomes}
        ids_b = {o.operation_id for o in res_b.outcomes}

        assert len(ids_a) == 2
        assert len(ids_b) == 2
        assert ids_a.isdisjoint(ids_b)
        assert ids_a | ids_b == {op.id for op in ops}
        assert storage.delete.await_count == 4
        assert all(
            db.operations[op.id].status
            == KnowledgeDocumentUploadOperationStatus.CLEANED
            for op in ops
        )

    def test_backoff_and_settings_configuration(self) -> None:
        assert (
            compute_retry_delay_seconds(
                attempt_count=1,
                base_backoff_seconds=15,
                max_backoff_seconds=100,
            )
            == 15
        )
        assert (
            compute_retry_delay_seconds(
                attempt_count=4,
                base_backoff_seconds=15,
                max_backoff_seconds=100,
            )
            == 100
        )

        settings_obj = Settings(
            _env_file=None,
            UPLOAD_LEASE_SECONDS=120,
            UPLOAD_HEARTBEAT_INTERVAL_SECONDS=30,
            UPLOAD_RECOVERY_BATCH_SIZE=25,
            UPLOAD_RECOVERY_LEASE_SECONDS=90,
            UPLOAD_RECOVERY_HEARTBEAT_INTERVAL_SECONDS=15,
            UPLOAD_RECOVERY_MAX_ATTEMPTS=7,
            UPLOAD_RECOVERY_BASE_BACKOFF_SECONDS=20,
            UPLOAD_RECOVERY_MAX_BACKOFF_SECONDS=600,
        )
        parser = build_arg_parser()
        args = parser.parse_args(["--batch-size", "10", "--max-attempts", "4"])
        resolved = resolve_recovery_config(args, settings_obj)

        assert resolved.batch_size == 10
        assert resolved.lease_seconds == 90
        assert resolved.heartbeat_interval_seconds == 15
        assert resolved.max_attempts == 4
        assert resolved.base_backoff_seconds == 20
        assert resolved.max_backoff_seconds == 600
        assert isinstance(UploadRecoveryOutcome.CLEANED_DELETED.value, str)
