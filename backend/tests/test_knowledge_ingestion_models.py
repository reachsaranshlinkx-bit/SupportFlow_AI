"""Unit tests for durable Knowledge Base ingestion job models."""

import uuid
from datetime import datetime

import pytest
from sqlalchemy import CheckConstraint, UniqueConstraint
from sqlalchemy.orm import configure_mappers

from app.db.base import Base
from app.models import KnowledgeIngestionJob, KnowledgeIngestionJobStatus


def build_job(**overrides) -> KnowledgeIngestionJob:
    """Build an ingestion job without requiring database access."""
    values = {
        "workspace_id": uuid.uuid4(),
        "document_id": uuid.uuid4(),
        "version_id": uuid.uuid4(),
    }
    values.update(overrides)
    return KnowledgeIngestionJob(**values)


class TestKnowledgeIngestionMetadata:
    """Verify SQLAlchemy metadata and relational integrity definitions."""

    def test_ingestion_table_registered(self) -> None:
        assert "knowledge_ingestion_jobs" in Base.metadata.tables

    def test_mapper_configuration(self) -> None:
        configure_mappers()

    def test_expected_columns_registered(self) -> None:
        table = KnowledgeIngestionJob.__table__

        expected = {
            "id",
            "workspace_id",
            "document_id",
            "version_id",
            "status",
            "attempt_count",
            "last_attempt_at",
            "next_attempt_at",
            "lease_token",
            "lease_expires_at",
            "started_at",
            "completed_at",
            "dead_lettered_at",
            "last_error_code",
            "created_at",
            "updated_at",
        }

        assert set(table.columns.keys()) == expected

    def test_expected_check_constraints_registered(self) -> None:
        table = KnowledgeIngestionJob.__table__

        check_names = {
            constraint.name
            for constraint in table.constraints
            if isinstance(constraint, CheckConstraint)
        }

        expected = {
            "ck_knowledge_ingestion_jobs_status_valid",
            "ck_knowledge_ingestion_jobs_attempt_count_non_negative",
            "ck_knowledge_ingestion_jobs_lease_fields_paired",
            "ck_knowledge_ingestion_jobs_processing_requires_lease",
            "ck_knowledge_ingestion_jobs_non_processing_clears_lease",
            "ck_knowledge_ingestion_jobs_retry_wait_requires_schedule",
            "ck_knowledge_ingestion_jobs_completed_requires_timestamp",
            "ck_knowledge_ingestion_jobs_dead_letter_requires_timestamp",
            "ck_knowledge_ingestion_jobs_processing_requires_started_at",
        }

        assert expected <= check_names

    def test_document_and_version_composite_foreign_keys(self) -> None:
        table = KnowledgeIngestionJob.__table__

        foreign_keys = {
            constraint.name: constraint for constraint in table.foreign_key_constraints
        }

        document_fk = foreign_keys["fk_kingest_jobs_workspace_document"]
        version_fk = foreign_keys["fk_kingest_jobs_workspace_document_version"]

        assert [element.parent.name for element in document_fk.elements] == [
            "workspace_id",
            "document_id",
        ]

        assert [element.target_fullname for element in document_fk.elements] == [
            "knowledge_documents.workspace_id",
            "knowledge_documents.id",
        ]

        assert [element.parent.name for element in version_fk.elements] == [
            "workspace_id",
            "document_id",
            "version_id",
        ]

        assert [element.target_fullname for element in version_fk.elements] == [
            "knowledge_document_versions.workspace_id",
            "knowledge_document_versions.document_id",
            "knowledge_document_versions.id",
        ]

        assert document_fk.ondelete == "CASCADE"
        assert version_fk.ondelete == "CASCADE"

    def test_unique_constraint_prevents_duplicate_version_jobs(self) -> None:
        table = KnowledgeIngestionJob.__table__

        unique_constraints = [
            constraint
            for constraint in table.constraints
            if isinstance(constraint, UniqueConstraint)
        ]

        assert any(
            set(constraint.columns.keys()) == {"workspace_id", "version_id"}
            for constraint in unique_constraints
        )

    def test_expected_indexes_registered(self) -> None:
        table = KnowledgeIngestionJob.__table__

        index_names = {index.name for index in table.indexes}

        assert "ix_kingest_jobs_ready" in index_names
        assert "ix_kingest_jobs_expired_lease" in index_names
        assert "ix_kingest_jobs_workspace_status" in index_names


class TestKnowledgeIngestionJobStatus:
    """Test ingestion job status values and validation."""

    def test_expected_status_values(self) -> None:
        expected = {
            "pending",
            "processing",
            "retry_wait",
            "completed",
            "dead_letter",
        }

        assert {status.value for status in KnowledgeIngestionJobStatus} == expected

    def test_default_status(self) -> None:
        job = build_job()

        assert job.status == KnowledgeIngestionJobStatus.PENDING.value

    def test_valid_enum_status(self) -> None:
        job = build_job(status=KnowledgeIngestionJobStatus.PROCESSING)

        assert job.status == "processing"

    def test_valid_string_status(self) -> None:
        job = build_job(status="retry_wait")

        assert job.status == "retry_wait"

    def test_status_can_be_updated(self) -> None:
        job = build_job()

        job.status = KnowledgeIngestionJobStatus.COMPLETED

        assert job.status == "completed"

    def test_invalid_status_rejected(self) -> None:
        with pytest.raises(ValueError, match="Invalid ingestion job status"):
            build_job(status="unknown")

    def test_non_string_status_rejected(self) -> None:
        with pytest.raises(TypeError, match="Status must be a string"):
            build_job(status=123)  # type: ignore[arg-type]


class TestKnowledgeIngestionJobModel:
    """Test ingestion job defaults and field validation."""

    def test_valid_job_creation(self) -> None:
        workspace_id = uuid.uuid4()
        document_id = uuid.uuid4()
        version_id = uuid.uuid4()

        job = KnowledgeIngestionJob(
            workspace_id=workspace_id,
            document_id=document_id,
            version_id=version_id,
        )

        assert isinstance(job.id, uuid.UUID)
        assert job.id.version == 4
        assert job.workspace_id == workspace_id
        assert job.document_id == document_id
        assert job.version_id == version_id
        assert job.status == "pending"
        assert job.attempt_count == 0
        assert isinstance(job.created_at, datetime)
        assert isinstance(job.updated_at, datetime)
        assert job.lease_token is None
        assert job.lease_expires_at is None

    def test_attempt_count_accepts_zero_and_positive_values(self) -> None:
        assert build_job(attempt_count=0).attempt_count == 0
        assert build_job(attempt_count=3).attempt_count == 3

    def test_negative_attempt_count_rejected(self) -> None:
        with pytest.raises(ValueError, match="non-negative"):
            build_job(attempt_count=-1)

    def test_non_integer_attempt_count_rejected(self) -> None:
        with pytest.raises(TypeError, match="must be an integer"):
            build_job(attempt_count="2")  # type: ignore[arg-type]

    def test_boolean_attempt_count_rejected(self) -> None:
        with pytest.raises(TypeError, match="must be an integer"):
            build_job(attempt_count=True)  # type: ignore[arg-type]

    def test_attempt_count_can_be_updated(self) -> None:
        job = build_job()

        job.attempt_count = 2

        assert job.attempt_count == 2

    def test_repr_contains_job_identity_and_status(self) -> None:
        job = build_job()

        representation = repr(job)

        assert str(job.id) in representation
        assert str(job.version_id) in representation
        assert "pending" in representation
