"""Offline unit tests for recovery CLI dry-run, execute, inspect, and requeue controls."""

from __future__ import annotations

import json
import logging
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.sql.dml import Update
from sqlalchemy.sql.elements import Null
from sqlalchemy.sql.functions import FunctionElement
from sqlalchemy.sql.selectable import Select

import app.cli.recover_knowledge_uploads as cli_module
from app.cli.recover_knowledge_uploads import (
    EXIT_DB_CONFIG_FAILURE,
    EXIT_INVALID_ARGS,
    EXIT_OK,
    EXIT_PARTIAL_FAILURE,
    main,
)
from app.core.config import Settings
from app.models.knowledge import (
    KnowledgeDocumentVersion,
    KnowledgeProcessingStatus,
    KnowledgeSourceType,
)
from app.models.knowledge_upload import (
    KnowledgeDocumentUploadOperation,
    KnowledgeDocumentUploadOperationStatus,
)
from app.services.knowledge_document_upload_recovery import (
    REFERENCED_ERROR_CODE,
    UploadRecoveryBatchResult,
)
from app.services.storage import StorageBackend
from app.services.storage.exceptions import ObjectNotFoundError, StorageOperationError

pytestmark = pytest.mark.unit


def _eval_sql_val(expr: object, *, db_now: datetime) -> object:
    if isinstance(expr, Null):
        return None
    if hasattr(expr, "value"):
        return expr.value
    if isinstance(expr, FunctionElement):
        return db_now
    return expr


class _FakeCLIDatabase:
    """In-memory database supporting CLI preflight, dry-run, inspect, claim, and requeue."""

    def __init__(self, *, now: datetime | None = None) -> None:
        self.now = now or datetime.now(UTC)
        self.operations: dict[UUID, KnowledgeDocumentUploadOperation] = {}
        self.versions: list[KnowledgeDocumentVersion] = []
        self.commit_count: int = 0
        self.preflight_error: Exception | None = None

    def session_factory(self):
        return _FakeCLISessionContext(self)


class _FakeCLISessionContext:
    def __init__(self, db: _FakeCLIDatabase) -> None:
        self._session = _FakeCLISession(db)

    async def __aenter__(self) -> _FakeCLISession:
        return self._session

    async def __aexit__(self, exc_type, exc, tb) -> bool:
        return False


class _FakeScalarSequence:
    def __init__(self, items: list[object]) -> None:
        self._items = items

    def all(self) -> list[object]:
        return list(self._items)


class _FakeCLIExecuteResult:
    def __init__(self, value: object) -> None:
        self._value = value

    def scalar_one_or_none(self) -> object:
        return self._value


class _FakeCLISession:
    def __init__(self, db: _FakeCLIDatabase) -> None:
        self._db = db
        self._staged: dict[UUID, KnowledgeDocumentUploadOperation] = {}

    async def rollback(self) -> None:
        self._staged.clear()

    async def commit(self) -> None:
        self._db.commit_count += 1
        for op_id, op in self._staged.items():
            self._db.operations[op_id] = deepcopy(op)
        self._staged.clear()

    async def execute(self, stmt) -> _FakeCLIExecuteResult:
        if not isinstance(stmt, Update):
            raise TypeError(f"Unexpected statement in _FakeCLISession.execute: {stmt}")

        params = stmt.compile(dialect=postgresql.dialect()).params
        op_id = params["id_1"]
        op = self._db.operations.get(op_id)
        if op is None:
            return _FakeCLIExecuteResult(None)

        if "recovery_lease_token_1" in params and (
            op.recovery_lease_token != params["recovery_lease_token_1"]
            or op.recovery_lease_expires_at is None
            or op.recovery_lease_expires_at <= self._db.now
        ):
            return _FakeCLIExecuteResult(None)

        updated = deepcopy(op)
        for col, expr in stmt._values.items():
            setattr(updated, col.key, _eval_sql_val(expr, db_now=self._db.now))
        self._staged[op_id] = updated
        return _FakeCLIExecuteResult(updated.id)

    async def scalar(self, stmt):
        if self._db.preflight_error is not None:
            raise self._db.preflight_error

        if isinstance(stmt, Update):
            params = stmt.compile(dialect=postgresql.dialect()).params
            op_id = params["id_1"]
            op = self._db.operations.get(op_id)
            if op is None:
                return None
            is_referenced = (
                op.document_id is not None
                or op.version_id is not None
                or any(v.storage_key == op.storage_key for v in self._db.versions)
            )
            if (
                str(op.status) != KnowledgeDocumentUploadOperationStatus.MANUAL_REVIEW
                or is_referenced
            ):
                return None
            updated = deepcopy(op)
            for col, expr in stmt._values.items():
                setattr(updated, col.key, _eval_sql_val(expr, db_now=self._db.now))
            self._staged[op_id] = updated
            return updated.id

        if not isinstance(stmt, Select):
            raise TypeError(f"Unexpected statement in _FakeCLISession.scalar: {stmt}")

        col_desc = stmt.column_descriptions[0]
        entity = col_desc.get("entity")
        params = stmt.compile(dialect=postgresql.dialect()).params

        if entity is KnowledgeDocumentUploadOperation and col_desc["name"] == "id":
            op_id = params.get("id_1")
            if op_id is not None:
                op = self._staged.get(op_id) or self._db.operations.get(op_id)
                if op is None:
                    return None
                if "recovery_lease_token_1" in params and (
                    op.recovery_lease_token != params["recovery_lease_token_1"]
                    or op.recovery_lease_expires_at is None
                    or op.recovery_lease_expires_at <= self._db.now
                ):
                    return None
                return op.id
            first_op = next(iter(self._db.operations.values()), None)
            return first_op.id if first_op is not None else None

        if entity is KnowledgeDocumentUploadOperation:
            op_id = params["id_1"]
            op = self._staged.get(op_id) or self._db.operations.get(op_id)
            return deepcopy(op) if op is not None else None

        if entity is KnowledgeDocumentVersion:
            storage_key = params["storage_key_1"]
            for ver in self._db.versions:
                if ver.storage_key == storage_key:
                    return ver.id
            return None

        return self._db.now

    async def scalars(self, stmt) -> _FakeScalarSequence:
        if self._db.preflight_error is not None:
            raise self._db.preflight_error

        sql_text = str(stmt.compile(dialect=postgresql.dialect()))
        now = self._db.now

        # Inspection query for MANUAL_REVIEW operations
        if (
            "FROM knowledge_document_upload_operations" in sql_text
            and "manual_review"
            in str(stmt.compile(dialect=postgresql.dialect()).params.values())
        ):
            manual_ops = [
                deepcopy(op)
                for op in self._db.operations.values()
                if str(op.status)
                == KnowledgeDocumentUploadOperationStatus.MANUAL_REVIEW
            ]
            manual_ops.sort(key=lambda op: op.created_at)
            return _FakeScalarSequence(manual_ops)

        # Retry-blocked preview query looks specifically for attempt_count >= max_attempts
        params = stmt.compile(dialect=postgresql.dialect()).params
        if "attempt_count >=" in sql_text:
            max_attempts = params["attempt_count_1"]
            blocked = [
                deepcopy(op)
                for op in self._db.operations.values()
                if str(op.status)
                in {
                    KnowledgeDocumentUploadOperationStatus.PREPARED,
                    KnowledgeDocumentUploadOperationStatus.STORED,
                    KnowledgeDocumentUploadOperationStatus.CLEANUP_PENDING,
                }
                and (
                    op.upload_lease_expires_at is None
                    or op.upload_lease_expires_at <= now
                )
                and (
                    op.attempt_count >= max_attempts
                    or (op.next_attempt_at is not None and op.next_attempt_at > now)
                    or (
                        op.recovery_lease_expires_at is not None
                        and op.recovery_lease_expires_at > now
                    )
                )
            ]
            blocked.sort(key=lambda op: op.created_at)
            return _FakeScalarSequence(blocked)

        # Claim/eligible preview query
        max_attempts = params["attempt_count_1"]
        eligible = [
            deepcopy(op)
            for op in self._db.operations.values()
            if str(op.status)
            in {
                KnowledgeDocumentUploadOperationStatus.PREPARED,
                KnowledgeDocumentUploadOperationStatus.STORED,
                KnowledgeDocumentUploadOperationStatus.CLEANUP_PENDING,
            }
            and op.attempt_count < max_attempts
            and (op.next_attempt_at is None or op.next_attempt_at <= now)
            and (
                op.upload_lease_expires_at is None or op.upload_lease_expires_at <= now
            )
            and (
                op.recovery_lease_expires_at is None
                or op.recovery_lease_expires_at <= now
            )
            and (
                str(op.status) == KnowledgeDocumentUploadOperationStatus.CLEANUP_PENDING
                or (
                    op.upload_lease_expires_at is not None
                    and op.upload_lease_expires_at <= now
                )
                or op.attempt_count > 0
                or op.updated_at <= now - timedelta(seconds=300)
            )
        ]
        eligible.sort(
            key=lambda op: (op.next_attempt_at or op.created_at, op.created_at)
        )
        # Track claimed/selected ORM instances so in-place mutations commit cleanly.
        if "FOR UPDATE" in sql_text.upper():
            for op in eligible:
                self._staged[op.id] = op
        return _FakeScalarSequence(eligible)


def _make_operation(
    *,
    status: KnowledgeDocumentUploadOperationStatus,
    now: datetime,
    updated_at: datetime | None = None,
    attempt_count: int = 0,
    next_attempt_at: datetime | None = None,
    last_attempt_at: datetime | None = None,
    last_error_code: str | None = None,
    document_id: UUID | None = None,
    version_id: UUID | None = None,
    upload_lease_token: UUID | None = None,
    upload_lease_expires_at: datetime | None = None,
    recovery_lease_token: UUID | None = None,
    recovery_lease_expires_at: datetime | None = None,
) -> KnowledgeDocumentUploadOperation:
    op_id = uuid4()
    ts = updated_at or (now - timedelta(minutes=20))
    return KnowledgeDocumentUploadOperation(
        id=op_id,
        workspace_id=uuid4(),
        knowledge_base_id=uuid4(),
        actor_user_id=uuid4(),
        document_id=document_id,
        version_id=version_id,
        storage_key=f"knowledge-documents/{op_id.hex}",
        original_filename="manual.pdf",
        mime_type="application/pdf",
        size_bytes=512,
        source_file_sha256=(
            "b" * 64
            if status
            in {
                KnowledgeDocumentUploadOperationStatus.STORED,
                KnowledgeDocumentUploadOperationStatus.COMPLETED,
            }
            else None
        ),
        status=status,
        attempt_count=attempt_count,
        last_attempt_at=last_attempt_at,
        next_attempt_at=next_attempt_at,
        last_error_code=last_error_code,
        upload_lease_token=upload_lease_token,
        upload_lease_expires_at=upload_lease_expires_at,
        recovery_lease_token=recovery_lease_token,
        recovery_lease_expires_at=recovery_lease_expires_at,
        created_at=ts,
        updated_at=ts,
        completed_at=(
            ts if status == KnowledgeDocumentUploadOperationStatus.COMPLETED else None
        ),
        cleaned_at=(
            ts if status == KnowledgeDocumentUploadOperationStatus.CLEANED else None
        ),
    )


def _make_version_for_op(
    op: KnowledgeDocumentUploadOperation,
) -> KnowledgeDocumentVersion:
    return KnowledgeDocumentVersion(
        id=uuid4(),
        workspace_id=op.workspace_id,
        document_id=uuid4(),
        version_number=1,
        version_label="v1.0",
        source_type=KnowledgeSourceType.UPLOAD,
        storage_key=op.storage_key,
        original_filename=op.original_filename,
        mime_type=op.mime_type,
        size_bytes=op.size_bytes,
        source_file_sha256="c" * 64,
        processing_status=KnowledgeProcessingStatus.PENDING,
    )


def _make_mock_storage(existing_keys: set[str]) -> AsyncMock:
    storage = AsyncMock(spec=StorageBackend)

    async def _exists(storage_key: str) -> bool:
        return storage_key in existing_keys

    async def _delete(storage_key: str) -> None:
        if storage_key not in existing_keys:
            raise ObjectNotFoundError("Missing object")
        existing_keys.remove(storage_key)

    storage.exists = AsyncMock(side_effect=_exists)
    storage.delete = AsyncMock(side_effect=_delete)
    return storage


class TestRecoveryCLIControls:
    """Verify Task C dry-run, execute, inspect, requeue, and exit-code safeguards."""

    def test_default_cli_runs_dry_run_without_mutations_or_deletes(
        self,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """1-6: Default CLI runs dry-run, leaves DB/leases/attempts untouched, skips delete()."""

        t0 = datetime.now(UTC)
        db = _FakeCLIDatabase(now=t0)
        eligible_delete_op = _make_operation(
            status=KnowledgeDocumentUploadOperationStatus.PREPARED,
            now=t0,
            last_error_code="StorageOperationError",
        )
        eligible_missing_op = _make_operation(
            status=KnowledgeDocumentUploadOperationStatus.CLEANUP_PENDING,
            now=t0,
            attempt_count=1,
            next_attempt_at=t0 - timedelta(seconds=5),
            last_error_code="StorageOperationError",
        )
        referenced_op = _make_operation(
            status=KnowledgeDocumentUploadOperationStatus.STORED,
            now=t0,
        )
        retry_blocked_op = _make_operation(
            status=KnowledgeDocumentUploadOperationStatus.CLEANUP_PENDING,
            now=t0,
            attempt_count=2,
            next_attempt_at=t0 + timedelta(minutes=10),
            last_error_code="StorageOperationError",
        )
        active_upload_op = _make_operation(
            status=KnowledgeDocumentUploadOperationStatus.PREPARED,
            now=t0,
            upload_lease_token=uuid4(),
            upload_lease_expires_at=t0 + timedelta(minutes=2),
        )
        completed_op = _make_operation(
            status=KnowledgeDocumentUploadOperationStatus.COMPLETED,
            now=t0,
            document_id=uuid4(),
            version_id=uuid4(),
        )
        manual_review_op = _make_operation(
            status=KnowledgeDocumentUploadOperationStatus.MANUAL_REVIEW,
            now=t0,
            attempt_count=1,
            last_error_code=REFERENCED_ERROR_CODE,
        )

        for op in (
            eligible_delete_op,
            eligible_missing_op,
            referenced_op,
            retry_blocked_op,
            active_upload_op,
            completed_op,
            manual_review_op,
        ):
            db.operations[op.id] = deepcopy(op)

        db.versions.append(_make_version_for_op(referenced_op))
        storage = _make_mock_storage(
            {
                eligible_delete_op.storage_key,
                referenced_op.storage_key,
                active_upload_op.storage_key,
            }
        )
        settings_obj = Settings(_env_file=None)

        exit_code = main(
            [],
            settings_obj=settings_obj,
            session_factory=db.session_factory,  # type: ignore[arg-type]
            storage=storage,
            dispose_engine=False,
        )

        assert exit_code == EXIT_OK
        output = json.loads(capsys.readouterr().out)
        assert output["mode"] == "dry_run"
        assert output["eligible_count"] == 2
        assert output["delete_planned_count"] == 1
        assert output["missing_count"] == 1
        assert output["referenced_count"] == 1
        assert output["retry_blocked_count"] == 1

        # Raw storage keys must not appear unredacted in output; safe summaries only.
        raw_out = json.dumps(output)
        assert eligible_delete_op.storage_key not in raw_out

        # Zero DB mutations, zero claims, zero attempt/timestamp changes, zero deletions.
        assert db.commit_count == 0
        storage.delete.assert_not_awaited()
        for original in (
            eligible_delete_op,
            eligible_missing_op,
            referenced_op,
            retry_blocked_op,
            active_upload_op,
            completed_op,
            manual_review_op,
        ):
            persisted = db.operations[original.id]
            assert persisted.status == original.status
            assert persisted.attempt_count == original.attempt_count
            assert persisted.next_attempt_at == original.next_attempt_at
            assert persisted.recovery_lease_token == original.recovery_lease_token
            assert persisted.upload_lease_token == original.upload_lease_token

        listed_ids = {item["operation_id"] for item in output["operations"]}
        assert str(completed_op.id) not in listed_ids
        assert str(manual_review_op.id) not in listed_ids
        assert str(active_upload_op.id) not in listed_ids
        assert str(referenced_op.id) in listed_ids

    def test_execute_mode_runs_batch_runner_and_returns_structured_summary(
        self,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """7: --execute invokes run_upload_recovery_batch with validated config."""

        db = _FakeCLIDatabase()
        storage = _make_mock_storage(set())
        settings_obj = Settings(_env_file=None, UPLOAD_RECOVERY_BATCH_SIZE=25)
        fake_batch_result = UploadRecoveryBatchResult(
            claimed_count=2,
            cleaned_deleted_count=1,
            cleaned_missing_count=1,
            skipped_completed_count=0,
            skipped_already_cleaned_count=0,
            skipped_referenced_count=0,
            skipped_missing_operation_count=0,
            skipped_lease_lost_count=0,
            retry_scheduled_count=0,
            max_retries_exceeded_count=0,
            db_error_count=0,
            outcomes=(),
        )
        batch_spy = AsyncMock(return_value=fake_batch_result)
        monkeypatch.setattr(cli_module, "run_upload_recovery_batch", batch_spy)

        exit_code = main(
            ["--execute", "--batch-size", "10"],
            settings_obj=settings_obj,
            session_factory=db.session_factory,  # type: ignore[arg-type]
            storage=storage,
            dispose_engine=False,
        )

        assert exit_code == EXIT_OK
        batch_spy.assert_awaited_once()
        assert batch_spy.call_args.kwargs["config"].batch_size == 10
        payload = json.loads(capsys.readouterr().out)
        assert payload["mode"] == "execute"
        for field in (
            "claimed_count",
            "cleaned_deleted_count",
            "cleaned_missing_count",
            "skipped_referenced_count",
            "skipped_lease_lost_count",
            "retry_scheduled_count",
            "max_retries_exceeded_count",
            "db_error_count",
        ):
            assert field in payload

    def test_execute_mode_respects_batch_size_limit(self) -> None:
        """8: Batch size exceeding configured UPLOAD_RECOVERY_BATCH_SIZE is rejected."""

        db = _FakeCLIDatabase()
        storage = _make_mock_storage(set())
        settings_obj = Settings(_env_file=None, UPLOAD_RECOVERY_BATCH_SIZE=15)

        exit_code = main(
            ["--execute", "--batch-size", "16"],
            settings_obj=settings_obj,
            session_factory=db.session_factory,  # type: ignore[arg-type]
            storage=storage,
            dispose_engine=False,
        )

        assert exit_code == EXIT_INVALID_ARGS

    def test_inspect_manual_review_outputs_redacted_operational_metadata(
        self,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """9: --inspect-manual-review returns redacted operational metadata safely."""

        t0 = datetime.now(UTC)
        db = _FakeCLIDatabase(now=t0)
        mr_op = _make_operation(
            status=KnowledgeDocumentUploadOperationStatus.MANUAL_REVIEW,
            now=t0,
            attempt_count=2,
            last_attempt_at=t0 - timedelta(minutes=5),
            last_error_code=REFERENCED_ERROR_CODE,
        )
        other_op = _make_operation(
            status=KnowledgeDocumentUploadOperationStatus.PREPARED,
            now=t0,
        )
        db.operations[mr_op.id] = mr_op
        db.operations[other_op.id] = other_op
        storage = _make_mock_storage(set())
        settings_obj = Settings(_env_file=None)

        exit_code = main(
            ["--inspect-manual-review"],
            settings_obj=settings_obj,
            session_factory=db.session_factory,  # type: ignore[arg-type]
            storage=storage,
            dispose_engine=False,
        )

        assert exit_code == EXIT_OK
        payload = json.loads(capsys.readouterr().out)
        assert payload["mode"] == "inspect_manual_review"
        assert payload["manual_review_count"] == 1
        entry = payload["operations"][0]
        assert entry["operation_id"] == str(mr_op.id)
        assert entry["workspace_id"] == str(mr_op.workspace_id)
        assert entry["last_error_code"] == REFERENCED_ERROR_CODE
        assert entry["attempt_count"] == 2
        assert entry["created_at"] is not None
        assert entry["last_attempt_at"] is not None
        assert "..." in entry["redacted_storage_key"]
        assert mr_op.storage_key not in json.dumps(payload)

    def test_requeue_rejects_operation_with_active_document_version_reference(
        self,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """10: Requeue refuses referenced MANUAL_REVIEW operation and leaves state untouched."""

        t0 = datetime.now(UTC)
        db = _FakeCLIDatabase(now=t0)
        mr_op = _make_operation(
            status=KnowledgeDocumentUploadOperationStatus.MANUAL_REVIEW,
            now=t0,
            attempt_count=1,
            last_error_code=REFERENCED_ERROR_CODE,
        )
        db.operations[mr_op.id] = deepcopy(mr_op)
        db.versions.append(_make_version_for_op(mr_op))
        storage = _make_mock_storage({mr_op.storage_key})
        settings_obj = Settings(_env_file=None)

        exit_code = main(
            [
                "--requeue-operation-id",
                str(mr_op.id),
                "--execute",
                "--reason",
                "Verify reference guard",
            ],
            settings_obj=settings_obj,
            session_factory=db.session_factory,  # type: ignore[arg-type]
            storage=storage,
            dispose_engine=False,
        )

        assert exit_code == EXIT_PARTIAL_FAILURE
        payload = json.loads(capsys.readouterr().out)
        assert payload["outcome"] == "rejected_referenced"
        assert db.commit_count == 0
        assert (
            db.operations[mr_op.id].status
            == KnowledgeDocumentUploadOperationStatus.MANUAL_REVIEW
        )
        storage.delete.assert_not_awaited()

    def test_requeue_succeeds_when_unreferenced_clears_leases_and_never_deletes(
        self,
        capsys: pytest.CaptureFixture[str],
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """11-12: Requeue moves unreferenced MANUAL_REVIEW op to CLEANUP_PENDING conditionally."""

        caplog.set_level(logging.INFO)
        t0 = datetime.now(UTC)
        db = _FakeCLIDatabase(now=t0)
        mr_op = _make_operation(
            status=KnowledgeDocumentUploadOperationStatus.MANUAL_REVIEW,
            now=t0,
            attempt_count=1,
            last_error_code=REFERENCED_ERROR_CODE,
        )
        db.operations[mr_op.id] = deepcopy(mr_op)
        storage = _make_mock_storage({mr_op.storage_key})
        settings_obj = Settings(_env_file=None)

        exit_code = main(
            [
                "--requeue-operation-id",
                str(mr_op.id),
                "--execute",
                "--reason",
                "Verified orphan after version purge",
                "--operator",
                "ops-alice",
            ],
            settings_obj=settings_obj,
            session_factory=db.session_factory,  # type: ignore[arg-type]
            storage=storage,
            dispose_engine=False,
        )

        assert exit_code == EXIT_OK
        payload = json.loads(capsys.readouterr().out)
        assert payload["outcome"] == "requeued"
        assert payload["previous_error_code"] == REFERENCED_ERROR_CODE
        assert payload["reason"] == "Verified orphan after version purge"
        assert payload["operator"] == "ops-alice"
        assert payload["object_exists"] is True

        persisted = db.operations[mr_op.id]
        assert (
            persisted.status == KnowledgeDocumentUploadOperationStatus.CLEANUP_PENDING
        )
        assert persisted.next_attempt_at is not None
        assert persisted.upload_lease_token is None
        assert persisted.upload_lease_expires_at is None
        assert persisted.recovery_lease_token is None
        assert persisted.recovery_lease_expires_at is None
        assert persisted.last_error_code == REFERENCED_ERROR_CODE
        assert db.commit_count == 1
        storage.delete.assert_not_awaited()
        assert "Requeued MANUAL_REVIEW upload operation" in caplog.text

    def test_database_failure_and_partial_failure_produce_nonzero_exit_codes(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """13: DB error or partial recovery failure returns non-zero exit code."""

        db = _FakeCLIDatabase()
        db.preflight_error = StorageOperationError("Database unavailable")
        storage = _make_mock_storage(set())
        settings_obj = Settings(_env_file=None)

        db_fail_code = main(
            ["--execute"],
            settings_obj=settings_obj,
            session_factory=db.session_factory,  # type: ignore[arg-type]
            storage=storage,
            dispose_engine=False,
        )
        assert db_fail_code == EXIT_DB_CONFIG_FAILURE

        db.preflight_error = None
        monkeypatch.setattr(
            cli_module,
            "run_upload_recovery_batch",
            AsyncMock(
                return_value=UploadRecoveryBatchResult(
                    claimed_count=1,
                    cleaned_deleted_count=0,
                    cleaned_missing_count=0,
                    skipped_completed_count=0,
                    skipped_already_cleaned_count=0,
                    skipped_referenced_count=0,
                    skipped_missing_operation_count=0,
                    skipped_lease_lost_count=0,
                    retry_scheduled_count=1,
                    max_retries_exceeded_count=0,
                    db_error_count=0,
                    outcomes=(),
                )
            ),
        )
        partial_code = main(
            ["--execute"],
            settings_obj=settings_obj,
            session_factory=db.session_factory,  # type: ignore[arg-type]
            storage=storage,
            dispose_engine=False,
        )
        assert partial_code == EXIT_PARTIAL_FAILURE

    @pytest.mark.parametrize(
        "argv",
        [
            ["--dry-run", "--execute"],
            ["--requeue-operation-id", str(uuid4())],
            ["--requeue-operation-id", str(uuid4()), "--execute"],
            ["--requeue-operation-id", str(uuid4()), "--execute", "--reason", "   "],
            ["--requeue-operation-id", "not-a-uuid", "--execute", "--reason", "test"],
            ["--inspect-manual-review", "--execute"],
            ["--unknown-flag"],
        ],
    )
    def test_invalid_arguments_are_rejected_safely(self, argv: list[str]) -> None:
        """14: Conflicting, malformed, or unsafe CLI arguments exit with code 2."""

        db = _FakeCLIDatabase()
        storage = _make_mock_storage(set())
        settings_obj = Settings(_env_file=None)

        exit_code = main(
            argv,
            settings_obj=settings_obj,
            session_factory=db.session_factory,  # type: ignore[arg-type]
            storage=storage,
            dispose_engine=False,
        )

        assert exit_code == EXIT_INVALID_ARGS
        assert db.commit_count == 0
        storage.delete.assert_not_awaited()

    def test_requeue_at_max_attempts_requires_override_for_recovery(
        self,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """Requeued max-attempt op preserves attempt_count and stays blocked without override."""

        t0 = datetime.now(UTC)
        db = _FakeCLIDatabase(now=t0)
        mr_op = _make_operation(
            status=KnowledgeDocumentUploadOperationStatus.MANUAL_REVIEW,
            now=t0,
            attempt_count=5,
            last_error_code=REFERENCED_ERROR_CODE,
        )
        db.operations[mr_op.id] = deepcopy(mr_op)
        storage = _make_mock_storage({mr_op.storage_key})
        settings_obj = Settings(_env_file=None, UPLOAD_RECOVERY_MAX_ATTEMPTS=5)

        requeue_code = main(
            [
                "--requeue-operation-id",
                str(mr_op.id),
                "--execute",
                "--reason",
                "Requeue at max attempts",
            ],
            settings_obj=settings_obj,
            session_factory=db.session_factory,  # type: ignore[arg-type]
            storage=storage,
            dispose_engine=False,
        )
        assert requeue_code == EXIT_OK
        _ = capsys.readouterr()

        persisted = db.operations[mr_op.id]
        assert (
            persisted.status == KnowledgeDocumentUploadOperationStatus.CLEANUP_PENDING
        )
        assert persisted.attempt_count == 5

        # Running recovery without a higher --max-attempts keeps the op blocked.
        blocked_code = main(
            ["--execute"],
            settings_obj=settings_obj,
            session_factory=db.session_factory,  # type: ignore[arg-type]
            storage=storage,
            dispose_engine=False,
        )
        assert blocked_code == EXIT_OK
        blocked_payload = json.loads(capsys.readouterr().out)
        assert blocked_payload["claimed_count"] == 0
        storage.delete.assert_not_awaited()

    def test_requeue_with_explicit_higher_max_attempts_override_and_normal_recovery(
        self,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """Explicit higher --max-attempts validates > attempt_count and enables recovery."""

        t0 = datetime.now(UTC)
        db = _FakeCLIDatabase(now=t0)
        mr_op = _make_operation(
            status=KnowledgeDocumentUploadOperationStatus.MANUAL_REVIEW,
            now=t0,
            attempt_count=5,
            last_error_code=REFERENCED_ERROR_CODE,
        )
        db.operations[mr_op.id] = deepcopy(mr_op)
        storage = _make_mock_storage({mr_op.storage_key})
        settings_obj = Settings(_env_file=None, UPLOAD_RECOVERY_MAX_ATTEMPTS=5)

        # Invalid overrides (<= attempt_count or above ceiling) are rejected.
        for bad_max in ("5", "4", "21"):
            bad_code = main(
                [
                    "--requeue-operation-id",
                    str(mr_op.id),
                    "--execute",
                    "--reason",
                    "Invalid override check",
                    "--max-attempts",
                    bad_max,
                ],
                settings_obj=settings_obj,
                session_factory=db.session_factory,  # type: ignore[arg-type]
                storage=storage,
                dispose_engine=False,
            )
            assert bad_code == EXIT_INVALID_ARGS
            assert (
                db.operations[mr_op.id].status
                == KnowledgeDocumentUploadOperationStatus.MANUAL_REVIEW
            )

        # Valid override (> 5 and <= 20) succeeds and preserves attempt_count.
        ok_code = main(
            [
                "--requeue-operation-id",
                str(mr_op.id),
                "--execute",
                "--reason",
                "Allow one more cleanup pass",
                "--max-attempts",
                "6",
            ],
            settings_obj=settings_obj,
            session_factory=db.session_factory,  # type: ignore[arg-type]
            storage=storage,
            dispose_engine=False,
        )
        assert ok_code == EXIT_OK
        requeue_payload = json.loads(capsys.readouterr().out)
        assert requeue_payload["outcome"] == "requeued"
        assert requeue_payload["attempt_count"] == 5
        assert requeue_payload["max_attempts_override"] == 6

        # Normal recovery with --max-attempts 6 now cleans the operation.
        exec_code = main(
            ["--execute", "--max-attempts", "6"],
            settings_obj=settings_obj,
            session_factory=db.session_factory,  # type: ignore[arg-type]
            storage=storage,
            dispose_engine=False,
        )
        assert exec_code == EXIT_OK
        exec_payload = json.loads(capsys.readouterr().out)
        assert exec_payload["claimed_count"] == 1
        assert exec_payload["cleaned_deleted_count"] == 1
        assert exec_payload["outcomes"][0]["attempt_count"] == 6
        assert (
            db.operations[mr_op.id].status
            == KnowledgeDocumentUploadOperationStatus.CLEANED
        )
        assert db.operations[mr_op.id].attempt_count == 6
        assert db.operations[mr_op.id].recovery_lease_token is None
        assert db.operations[mr_op.id].recovery_lease_expires_at is None
        storage.delete.assert_awaited_once_with(mr_op.storage_key)

    def test_expired_or_mismatched_recovery_lease_is_still_rejected(
        self,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """Expired or stolen recovery lease must still fail finalization safely."""

        t0 = datetime.now(UTC)
        db = _FakeCLIDatabase(now=t0)
        op = _make_operation(
            status=KnowledgeDocumentUploadOperationStatus.CLEANUP_PENDING,
            now=t0,
            attempt_count=1,
            last_error_code="StorageOperationError",
        )
        db.operations[op.id] = deepcopy(op)
        settings_obj = Settings(_env_file=None)

        storage = _make_mock_storage({op.storage_key})
        orig_delete = storage.delete.side_effect

        async def steal_lease_during_delete(storage_key: str) -> None:
            persisted = db.operations[op.id]
            persisted.recovery_lease_token = uuid4()
            persisted.recovery_lease_expires_at = t0 + timedelta(minutes=2)
            await orig_delete(storage_key)

        storage.delete = AsyncMock(side_effect=steal_lease_during_delete)

        code = main(
            ["--execute"],
            settings_obj=settings_obj,
            session_factory=db.session_factory,  # type: ignore[arg-type]
            storage=storage,
            dispose_engine=False,
        )
        assert code == EXIT_PARTIAL_FAILURE
        payload = json.loads(capsys.readouterr().out)
        assert payload["skipped_lease_lost_count"] == 1
        assert (
            db.operations[op.id].status
            == KnowledgeDocumentUploadOperationStatus.CLEANUP_PENDING
        )
