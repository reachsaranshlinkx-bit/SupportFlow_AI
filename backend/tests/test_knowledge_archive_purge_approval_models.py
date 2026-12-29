"""Offline schema and validation tests for knowledge archive purge approvals."""

from uuid import uuid4

import pytest
from sqlalchemy import CheckConstraint, DateTime
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.schema import CreateIndex, CreateTable

from app.db.base import Base
from app.models import (
    KnowledgeArchivePurgeApproval,
    KnowledgeArchivePurgeApprovalStatus,
    KnowledgeArchivePurgeOperation,
)

APPROVAL_TABLE = KnowledgeArchivePurgeApproval.__table__


def _check_names(table) -> set[str]:
    return {
        constraint.name
        for constraint in table.constraints
        if isinstance(constraint, CheckConstraint)
    }


def _foreign_key(table, column_name: str):
    return next(fk for fk in table.foreign_keys if fk.parent.name == column_name)


def test_purge_approval_model_is_registered() -> None:
    assert "knowledge_archive_purge_approvals" in Base.metadata.tables


def test_approval_has_uuid_primary_key() -> None:
    assert set(APPROVAL_TABLE.primary_key.columns.keys()) == {"id"}
    assert isinstance(APPROVAL_TABLE.c.id.type, UUID)


def test_approval_has_expected_columns() -> None:
    expected = {
        "id",
        "batch_id",
        "operation",
        "requested_by_user_id",
        "request_reason",
        "requested_at",
        "status",
        "approved_by_user_id",
        "approved_at",
        "expires_at",
        "rejected_by_user_id",
        "rejected_at",
        "revoked_by_user_id",
        "revoked_at",
        "consumed_by_user_id",
        "consumed_at",
        "expired_at",
        "created_at",
        "updated_at",
    }

    assert expected.issubset(APPROVAL_TABLE.columns.keys())


def test_approval_has_timezone_aware_timestamps() -> None:
    timestamp_columns = (
        "requested_at",
        "approved_at",
        "expires_at",
        "rejected_at",
        "revoked_at",
        "consumed_at",
        "expired_at",
        "created_at",
        "updated_at",
    )

    for column_name in timestamp_columns:
        column = APPROVAL_TABLE.c[column_name]

        assert isinstance(column.type, DateTime)
        assert column.type.timezone is True


def test_approval_batch_foreign_key_restricts_deletion() -> None:
    fk = _foreign_key(APPROVAL_TABLE, "batch_id")

    assert fk.target_fullname == "knowledge_document_upload_archive_batches.id"
    assert fk.ondelete == "RESTRICT"


def test_approval_user_foreign_keys_restrict_deletion() -> None:
    user_columns = (
        "requested_by_user_id",
        "approved_by_user_id",
        "rejected_by_user_id",
        "revoked_by_user_id",
        "consumed_by_user_id",
    )

    for column_name in user_columns:
        fk = _foreign_key(APPROVAL_TABLE, column_name)
        assert fk.target_fullname == "users.id"
        assert fk.ondelete == "RESTRICT"


def test_approval_has_valid_operation_values() -> None:
    assert {operation.value for operation in KnowledgeArchivePurgeOperation} == {
        "source_operation_purge"
    }


def test_approval_has_valid_status_values() -> None:
    expected = {
        "pending",
        "approved",
        "rejected",
        "revoked",
        "consumed",
        "expired",
    }

    assert {status.value for status in KnowledgeArchivePurgeApprovalStatus} == expected


def test_approval_has_integrity_constraints() -> None:
    names = _check_names(APPROVAL_TABLE)

    expected_suffixes = {
        "operation_valid",
        "status_valid",
        "request_reason_not_empty",
        "approval_fields_consistent",
        "rejection_fields_consistent",
        "revocation_fields_consistent",
        "consumption_fields_consistent",
        "expiration_fields_consistent",
        "approver_executor_different",
        "status_fields_consistent",
    }

    for suffix in expected_suffixes:
        assert any(name.endswith(suffix) for name in names), (
            f"Missing approval constraint: {suffix}"
        )


def test_approval_has_batch_operation_partial_unique_index() -> None:
    index = next(
        index
        for index in APPROVAL_TABLE.indexes
        if index.name == "uq_knowledge_archive_purge_approvals_active_batch_op"
    )

    assert index.unique is True
    assert [column.name for column in index.columns] == [
        "batch_id",
        "operation",
    ]

    predicate = index.dialect_options["postgresql"]["where"]
    assert predicate is not None
    assert "pending" in str(predicate)
    assert "approved" in str(predicate)


def test_approval_has_expiry_and_requester_indexes() -> None:
    index_names = {index.name for index in APPROVAL_TABLE.indexes}

    assert "ix_knowledge_archive_purge_approvals_status_expiry" in index_names
    assert "ix_knowledge_archive_purge_approvals_requester_created" in index_names


def test_approval_accepts_valid_values_and_normalizes_reason() -> None:
    approval = KnowledgeArchivePurgeApproval(
        batch_id=uuid4(),
        operation=KnowledgeArchivePurgeOperation.SOURCE_OPERATION_PURGE,
        requested_by_user_id=uuid4(),
        request_reason="  Approved retention cleanup request  ",
        status=KnowledgeArchivePurgeApprovalStatus.PENDING,
    )

    assert approval.operation == "source_operation_purge"
    assert approval.status == "pending"
    assert approval.request_reason == "Approved retention cleanup request"


def test_approval_rejects_invalid_operation() -> None:
    with pytest.raises(ValueError, match="Invalid knowledge archive purge operation"):
        KnowledgeArchivePurgeApproval(
            batch_id=uuid4(),
            operation="physical_archive_deletion",
            requested_by_user_id=uuid4(),
            request_reason="Test request",
        )


def test_approval_rejects_invalid_status() -> None:
    with pytest.raises(ValueError, match="Invalid purge approval status"):
        KnowledgeArchivePurgeApproval(
            batch_id=uuid4(),
            operation="source_operation_purge",
            requested_by_user_id=uuid4(),
            request_reason="Test request",
            status="executed_without_approval",
        )


def test_approval_rejects_empty_reason() -> None:
    with pytest.raises(
        ValueError,
        match="Purge approval request reason cannot be empty",
    ):
        KnowledgeArchivePurgeApproval(
            batch_id=uuid4(),
            requested_by_user_id=uuid4(),
            request_reason="   ",
        )


def test_approval_rejects_non_string_reason() -> None:
    with pytest.raises(TypeError, match="request_reason must be a string"):
        KnowledgeArchivePurgeApproval(
            batch_id=uuid4(),
            requested_by_user_id=uuid4(),
            request_reason=123,  # type: ignore[arg-type]
        )


def test_approval_postgresql_ddl_compiles() -> None:
    dialect = postgresql.dialect()

    ddl = str(CreateTable(APPROVAL_TABLE).compile(dialect=dialect))

    assert "CREATE TABLE knowledge_archive_purge_approvals" in ddl
    assert "batch_id UUID NOT NULL" in ddl
    assert "ON DELETE RESTRICT" in ddl
    assert "TIMESTAMP WITH TIME ZONE" in ddl

    indexes = {
        index.name: str(CreateIndex(index).compile(dialect=dialect))
        for index in APPROVAL_TABLE.indexes
    }

    partial_index_ddl = indexes["uq_knowledge_archive_purge_approvals_active_batch_op"]

    assert "CREATE UNIQUE INDEX" in partial_index_ddl
    assert "WHERE status IN ('pending', 'approved')" in partial_index_ddl


def test_approval_expiry_constraint_requires_expiry_after_approval() -> None:
    constraint = next(
        constraint
        for constraint in APPROVAL_TABLE.constraints
        if isinstance(constraint, CheckConstraint)
        and constraint.name.endswith("approval_fields_consistent")
    )

    assert "expires_at > approved_at" in str(constraint.sqltext)
