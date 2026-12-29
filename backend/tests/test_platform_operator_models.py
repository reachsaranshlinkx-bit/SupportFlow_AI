"""Offline schema and validation tests for platform operator models."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import CheckConstraint, DateTime, UniqueConstraint
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.schema import CreateTable

from app.db.base import Base
from app.models import (
    PlatformOperatorAuditEvent,
    PlatformOperatorAuditEventType,
    PlatformOperatorGrant,
    PlatformOperatorIdentity,
    PlatformOperatorPermission,
)

IDENTITY_TABLE = PlatformOperatorIdentity.__table__
GRANT_TABLE = PlatformOperatorGrant.__table__
AUDIT_TABLE = PlatformOperatorAuditEvent.__table__


def _check_names(table) -> set[str]:
    return {
        constraint.name
        for constraint in table.constraints
        if isinstance(constraint, CheckConstraint)
    }


def _has_unique_columns(table, expected: set[str]) -> bool:
    return any(
        isinstance(constraint, UniqueConstraint)
        and {column.name for column in constraint.columns} == expected
        for constraint in table.constraints
    )


def _foreign_key(table, column_name: str):
    return next(fk for fk in table.foreign_keys if fk.parent.name == column_name)


def test_platform_operator_models_are_registered() -> None:
    expected = {
        "platform_operator_identities",
        "platform_operator_grants",
        "platform_operator_audit_events",
    }

    assert expected.issubset(Base.metadata.tables)


def test_platform_operator_models_have_uuid_primary_keys() -> None:
    for table in (IDENTITY_TABLE, GRANT_TABLE, AUDIT_TABLE):
        assert set(table.primary_key.columns.keys()) == {"id"}
        assert isinstance(table.c.id.type, UUID)


def test_identity_has_expected_columns_and_timestamps() -> None:
    required = {
        "id",
        "user_id",
        "issuer",
        "subject",
        "last_seen_at",
        "disabled_at",
        "created_at",
        "updated_at",
    }

    assert required.issubset(IDENTITY_TABLE.columns.keys())

    assert IDENTITY_TABLE.c.user_id.nullable is False
    assert IDENTITY_TABLE.c.issuer.nullable is False
    assert IDENTITY_TABLE.c.subject.nullable is False

    for column_name in ("last_seen_at", "disabled_at"):
        column = IDENTITY_TABLE.c[column_name]
        assert column.nullable is True
        assert isinstance(column.type, DateTime)
        assert column.type.timezone is True


def test_identity_issuer_and_subject_are_unique_together() -> None:
    assert _has_unique_columns(IDENTITY_TABLE, {"issuer", "subject"})


def test_identity_has_user_foreign_key_and_index() -> None:
    user_fk = _foreign_key(IDENTITY_TABLE, "user_id")

    assert user_fk.target_fullname == "users.id"
    assert user_fk.ondelete == "RESTRICT"

    index_names = {index.name for index in IDENTITY_TABLE.indexes}
    assert "ix_platform_operator_identities_user_id" in index_names


def test_identity_has_non_empty_constraints() -> None:
    names = _check_names(IDENTITY_TABLE)

    assert any(name.endswith("issuer_not_empty") for name in names)
    assert any(name.endswith("subject_not_empty") for name in names)


def test_identity_preserves_exact_issuer_and_subject_values() -> None:
    issuer = "https://identity.example.com/tenant/"
    subject = "Operator-CaseSensitive-123"

    identity = PlatformOperatorIdentity(
        user_id=uuid4(),
        issuer=issuer,
        subject=subject,
    )

    assert identity.issuer == issuer
    assert identity.subject == subject


@pytest.mark.parametrize("field_name", ["issuer", "subject"])
def test_identity_rejects_empty_values(field_name: str) -> None:
    values = {
        "user_id": uuid4(),
        "issuer": "https://identity.example.com/",
        "subject": "operator-123",
    }
    values[field_name] = "   "

    with pytest.raises(ValueError):
        PlatformOperatorIdentity(**values)


def test_identity_rejects_non_string_values() -> None:
    with pytest.raises(TypeError):
        PlatformOperatorIdentity(
            user_id=uuid4(),
            issuer="https://identity.example.com/",
            subject=123,  # type: ignore[arg-type]
        )


def test_grant_has_expected_columns() -> None:
    expected = {
        "id",
        "user_id",
        "permission",
        "granted_by_user_id",
        "granted_at",
        "expires_at",
        "revoked_at",
        "revoked_by_user_id",
        "created_at",
        "updated_at",
    }

    assert expected.issubset(GRANT_TABLE.columns.keys())


def test_grant_has_valid_permission_values() -> None:
    expected = {
        "knowledge_archive:purge_preview",
        "knowledge_archive:purge_execute",
        "knowledge_archive:purge_approve",
        "platform:operators_manage",
    }

    assert {permission.value for permission in PlatformOperatorPermission} == expected


def test_grant_user_permission_is_unique() -> None:
    assert _has_unique_columns(GRANT_TABLE, {"user_id", "permission"})


def test_grant_has_integrity_constraints() -> None:
    names = _check_names(GRANT_TABLE)

    expected_suffixes = {
        "permission_valid",
        "expiry_after_grant",
        "revocation_fields_consistent",
        "revocation_after_grant",
    }

    for suffix in expected_suffixes:
        assert any(name.endswith(suffix) for name in names), (
            f"Missing grant constraint: {suffix}"
        )


def test_grant_has_user_foreign_keys() -> None:
    for column_name in (
        "user_id",
        "granted_by_user_id",
        "revoked_by_user_id",
    ):
        fk = _foreign_key(GRANT_TABLE, column_name)

        assert fk.target_fullname == "users.id"
        assert fk.ondelete == "RESTRICT"


def test_grant_has_expiry_index() -> None:
    index_names = {index.name for index in GRANT_TABLE.indexes}

    assert "ix_platform_operator_grants_expiry" in index_names


def test_grant_accepts_valid_permission_enum() -> None:
    grant = PlatformOperatorGrant(
        user_id=uuid4(),
        granted_by_user_id=uuid4(),
        permission=PlatformOperatorPermission.PURGE_EXECUTE,
        expires_at=datetime.now(UTC) + timedelta(days=30),
    )

    assert grant.permission == "knowledge_archive:purge_execute"


def test_grant_rejects_invalid_permission() -> None:
    with pytest.raises(ValueError, match="Invalid platform operator permission"):
        PlatformOperatorGrant(
            user_id=uuid4(),
            granted_by_user_id=uuid4(),
            permission="workspace:admin",
            expires_at=datetime.now(UTC) + timedelta(days=30),
        )


def test_audit_event_has_expected_columns() -> None:
    expected = {
        "id",
        "actor_user_id",
        "target_user_id",
        "event_type",
        "details",
        "created_at",
    }

    assert expected.issubset(AUDIT_TABLE.columns.keys())
    assert "updated_at" not in AUDIT_TABLE.columns


def test_audit_event_uses_jsonb_details() -> None:
    assert isinstance(AUDIT_TABLE.c.details.type, JSONB)
    assert AUDIT_TABLE.c.details.nullable is True


def test_audit_event_has_expected_event_types() -> None:
    expected = {
        "identity_linked",
        "identity_disabled",
        "identity_reenabled",
        "grant_created",
        "grant_updated",
        "grant_revoked",
        "approval_requested",
        "approval_approved",
        "approval_rejected",
        "approval_revoked",
        "approval_consumed",
        "approval_expired",
    }

    assert {event.value for event in PlatformOperatorAuditEventType} == expected


def test_audit_event_has_integrity_constraints() -> None:
    names = _check_names(AUDIT_TABLE)

    assert any(name.endswith("event_type_valid") for name in names)
    assert any(name.endswith("details_must_be_object") for name in names)


def test_audit_event_actor_and_target_foreign_keys() -> None:
    for column_name in ("actor_user_id", "target_user_id"):
        fk = _foreign_key(AUDIT_TABLE, column_name)

        assert fk.target_fullname == "users.id"
        assert fk.ondelete == "RESTRICT"


def test_audit_event_has_expected_indexes() -> None:
    index_names = {index.name for index in AUDIT_TABLE.indexes}

    assert "ix_platform_operator_audit_events_actor_created" in index_names
    assert "ix_platform_operator_audit_events_target_created" in index_names
    assert "ix_platform_operator_audit_events_event_created" in index_names


def test_audit_event_accepts_valid_values() -> None:
    event = PlatformOperatorAuditEvent(
        actor_user_id=uuid4(),
        event_type=PlatformOperatorAuditEventType.GRANT_CREATED,
        details={"permission": "knowledge_archive:purge_execute"},
    )

    assert event.event_type == "grant_created"
    assert event.details["permission"] == "knowledge_archive:purge_execute"


def test_audit_event_rejects_invalid_event_type() -> None:
    with pytest.raises(ValueError, match="Invalid platform operator audit event"):
        PlatformOperatorAuditEvent(
            actor_user_id=uuid4(),
            event_type="unknown_event",
        )


def test_audit_event_rejects_non_dictionary_details() -> None:
    with pytest.raises(TypeError, match="details must be a dictionary"):
        PlatformOperatorAuditEvent(
            actor_user_id=uuid4(),
            event_type="grant_created",
            details=["invalid"],  # type: ignore[arg-type]
        )


def test_platform_operator_postgresql_ddl_compiles() -> None:
    dialect = postgresql.dialect()

    for table in (IDENTITY_TABLE, GRANT_TABLE, AUDIT_TABLE):
        ddl = str(CreateTable(table).compile(dialect=dialect))
        assert f"CREATE TABLE {table.name}" in ddl
        assert "UUID NOT NULL" in ddl

    audit_ddl = str(CreateTable(AUDIT_TABLE).compile(dialect=dialect))
    assert "JSONB" in audit_ddl
    assert "updated_at" not in audit_ddl
    assert "ON DELETE RESTRICT" in audit_ddl
