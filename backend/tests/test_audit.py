"""Unit tests for structured, privacy-safe security audit logging engine."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
import math
from unittest.mock import patch
import uuid

import pytest

from app.core.audit import (
    AuditEvent,
    AuditEventType,
    AuditOutcome,
    log_audit_event,
    mask_ip_address,
)
from app.models.membership import WorkspaceRole

pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------------
# 1. Event Type and Outcome Enumeration Tests
# ---------------------------------------------------------------------------


def test_audit_event_types_contain_all_required_categories():
    """Verify that AuditEventType includes all security and tenant categories."""
    expected_events = {
        # Authentication & Session
        AuditEventType.AUTH_LOGIN_SUCCESS,
        AuditEventType.AUTH_LOGIN_FAILURE,
        AuditEventType.AUTH_REGISTER_SUCCESS,
        AuditEventType.AUTH_LOGOUT,
        AuditEventType.AUTH_TOKEN_ROTATED,
        AuditEventType.AUTH_TOKEN_REPLAY_DETECTED,
        # Authorization & Workspaces
        AuditEventType.AUTHZ_PERMISSION_DENIED,
        AuditEventType.AUTHZ_IDOR_ATTEMPT,
        AuditEventType.WORKSPACE_MEMBER_INVITED,
        AuditEventType.WORKSPACE_MEMBER_ROLE_UPDATED,
        AuditEventType.WORKSPACE_MEMBER_REMOVED,
        AuditEventType.WORKSPACE_OWNERSHIP_TRANSFERRED,
        # Rate Limiting
        AuditEventType.RATE_LIMIT_EXCEEDED,
        AuditEventType.RATE_LIMIT_INFRASTRUCTURE_FAILURE,
    }
    for ev in expected_events:
        assert isinstance(ev, AuditEventType)
        assert isinstance(ev.value, str)
        assert len(ev.value) > 0


def test_audit_outcomes_contain_standard_statuses():
    """Verify that AuditOutcome includes all standard result outcomes."""
    expected_outcomes = {
        AuditOutcome.SUCCESS,
        AuditOutcome.DENIED,
        AuditOutcome.FAILED,
        AuditOutcome.REPLAY_DETECTED,
        AuditOutcome.RATE_LIMITED,
        AuditOutcome.ERROR,
    }
    for out in expected_outcomes:
        assert isinstance(out, AuditOutcome)
        assert isinstance(out.value, str)


# ---------------------------------------------------------------------------
# 2. AuditEvent Validation & Model Integrity Tests
# ---------------------------------------------------------------------------


def test_valid_audit_event_creation_and_json_serialization():
    """Verify creation and single-line JSON serialization of a valid AuditEvent."""
    actor_id = uuid.uuid4()
    workspace_id = uuid.uuid4()
    ts = datetime(2026, 11, 17, 12, 0, 0, 123456, tzinfo=timezone.utc)

    event = AuditEvent(
        event_type=AuditEventType.AUTH_LOGIN_SUCCESS,
        outcome=AuditOutcome.SUCCESS,
        timestamp=ts,
        actor_id=actor_id,
        workspace_id=workspace_id,
        request_id="req-abc-123.test",
        reason_code="credentials_verified",
        metadata={"scope": "browser_login", "failure_count": 0},
    )

    serialized = event.to_json()
    assert "\n" not in serialized  # strictly single-line JSON

    parsed = json.loads(serialized)
    assert parsed["event_type"] == "auth.login.success"
    assert parsed["outcome"] == "success"
    assert parsed["actor_id"] == str(actor_id)
    assert parsed["workspace_id"] == str(workspace_id)
    assert parsed["request_id"] == "req-abc-123.test"
    assert parsed["reason_code"] == "credentials_verified"
    assert parsed["metadata"] == {"scope": "browser_login", "failure_count": 0}
    assert parsed["timestamp"] == "2026-11-17T12:00:00.123Z"


def test_invalid_event_type_rejected():
    """Verify arbitrary or unapproved event type strings are rejected."""
    with pytest.raises(ValueError) as exc_info:
        AuditEvent(
            event_type="custom_unapproved_event",  # type: ignore[arg-type]
            outcome=AuditOutcome.SUCCESS,
        )
    assert "Invalid audit event_type" in str(exc_info.value)


def test_invalid_outcome_rejected():
    """Verify arbitrary or unapproved outcome strings are rejected."""
    with pytest.raises(ValueError) as exc_info:
        AuditEvent(
            event_type=AuditEventType.AUTH_LOGIN_SUCCESS,
            outcome="unapproved_outcome",  # type: ignore[arg-type]
        )
    assert "Invalid audit outcome" in str(exc_info.value)


def test_naive_timestamp_rejected():
    """Verify naive datetimes without timezone information are rejected."""
    naive_dt = datetime.now()  # no tzinfo
    with pytest.raises(ValueError) as exc_info:
        AuditEvent(
            event_type=AuditEventType.AUTH_LOGIN_SUCCESS,
            outcome=AuditOutcome.SUCCESS,
            timestamp=naive_dt,
        )
    assert "timezone-aware (UTC)" in str(exc_info.value)


def test_invalid_uuid_fields_rejected():
    """Verify string or non-UUID inputs for actor_id or workspace_id are rejected."""
    with pytest.raises(ValueError) as exc_info:
        AuditEvent(
            event_type=AuditEventType.AUTH_LOGIN_SUCCESS,
            outcome=AuditOutcome.SUCCESS,
            actor_id="not-a-uuid-object",  # type: ignore[arg-type]
        )
    assert "actor_id must be a uuid.UUID instance" in str(exc_info.value)

    with pytest.raises(ValueError) as exc_info:
        AuditEvent(
            event_type=AuditEventType.AUTH_LOGIN_SUCCESS,
            outcome=AuditOutcome.SUCCESS,
            workspace_id="not-a-uuid-object",  # type: ignore[arg-type]
        )
    assert "workspace_id must be a uuid.UUID instance" in str(exc_info.value)


# ---------------------------------------------------------------------------
# 3. Genuine Event Immutability Tests
# ---------------------------------------------------------------------------


def test_genuine_event_immutability():
    """Verify defensive copying and immutability of AuditEvent metadata."""
    original_dict = {"scope": "initial_scope", "limit": 10}
    event = AuditEvent(
        event_type=AuditEventType.AUTH_LOGIN_SUCCESS,
        outcome=AuditOutcome.SUCCESS,
        metadata=original_dict,
    )

    # 1. Mutating original dictionary after creation does NOT affect event
    original_dict["scope"] = "mutated_scope"
    original_dict["limit"] = 999
    assert event.metadata is not None
    assert event.metadata["scope"] == "initial_scope"
    assert event.metadata["limit"] == 10

    # 2. Attempting direct mutation of event metadata raises TypeError
    with pytest.raises(TypeError):
        event.metadata["scope"] = "tampered"  # type: ignore[index]

    with pytest.raises(TypeError):
        event.metadata["new_key"] = "injected"  # type: ignore[index]

    # 3. JSON serialization preserves the immutable metadata
    serialized = event.to_json()
    assert '"scope":"initial_scope"' in serialized


# ---------------------------------------------------------------------------
# 4. Field-Specific Metadata Validation Tests
# ---------------------------------------------------------------------------


def test_target_identifier_hash_validation():
    """Verify target_identifier_hash enforces exactly 64 hexadecimal characters."""
    valid_hash = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    event = AuditEvent(
        event_type=AuditEventType.AUTH_LOGIN_FAILURE,
        outcome=AuditOutcome.FAILED,
        metadata={"target_identifier_hash": valid_hash},
    )
    assert event.metadata is not None
    assert event.metadata["target_identifier_hash"] == valid_hash

    # Invalid length (63 or 65)
    with pytest.raises(ValueError) as exc1:
        AuditEvent(
            event_type=AuditEventType.AUTH_LOGIN_FAILURE,
            outcome=AuditOutcome.FAILED,
            metadata={"target_identifier_hash": valid_hash[:-1]},
        )
    assert "exactly 64 hexadecimal characters" in str(exc1.value)

    # Non-hex characters
    with pytest.raises(ValueError) as exc2:
        AuditEvent(
            event_type=AuditEventType.AUTH_LOGIN_FAILURE,
            outcome=AuditOutcome.FAILED,
            metadata={"target_identifier_hash": "z" * 64},
        )
    assert "exactly 64 hexadecimal characters" in str(exc2.value)


def test_client_ip_masked_validation():
    """Verify client_ip_masked permits only properly masked IPs, rejecting raw unmasked addresses."""
    # Masked IPv4 and IPv6 pass
    ev1 = AuditEvent(
        event_type=AuditEventType.AUTH_LOGIN_FAILURE,
        outcome=AuditOutcome.FAILED,
        metadata={"client_ip_masked": "198.51.100.xxx"},
    )
    assert ev1.metadata is not None
    assert ev1.metadata["client_ip_masked"] == "198.51.100.xxx"

    ev2 = AuditEvent(
        event_type=AuditEventType.AUTH_LOGIN_FAILURE,
        outcome=AuditOutcome.FAILED,
        metadata={"client_ip_masked": "2001:db8:85a3:*:*"},
    )
    assert ev2.metadata is not None
    assert ev2.metadata["client_ip_masked"] == "2001:db8:85a3:*:*"

    # Raw unmasked IPv4 must be rejected
    with pytest.raises(ValueError) as exc1:
        AuditEvent(
            event_type=AuditEventType.AUTH_LOGIN_FAILURE,
            outcome=AuditOutcome.FAILED,
            metadata={"client_ip_masked": "198.51.100.25"},
        )
    assert "unmasked IP address" in str(exc1.value)

    # Raw unmasked IPv6 must be rejected
    with pytest.raises(ValueError) as exc2:
        AuditEvent(
            event_type=AuditEventType.AUTH_LOGIN_FAILURE,
            outcome=AuditOutcome.FAILED,
            metadata={"client_ip_masked": "2001:db8::cafe:1"},
        )
    assert "unmasked IP address" in str(exc2.value)

    # Arbitrary non-masked string must be rejected
    with pytest.raises(ValueError) as exc3:
        AuditEvent(
            event_type=AuditEventType.AUTH_LOGIN_FAILURE,
            outcome=AuditOutcome.FAILED,
            metadata={"client_ip_masked": "my-home-network"},
        )
    assert "properly masked" in str(exc3.value)


def test_role_and_previous_role_validation():
    """Verify role and previous_role validate against canonical WorkspaceRole."""
    # Canonical enum and string representations pass
    event = AuditEvent(
        event_type=AuditEventType.WORKSPACE_MEMBER_ROLE_UPDATED,
        outcome=AuditOutcome.SUCCESS,
        metadata={
            "role": WorkspaceRole.ADMIN,
            "previous_role": "agent",
        },
    )
    assert event.metadata is not None
    assert event.metadata["role"] == "admin"
    assert event.metadata["previous_role"] == "agent"

    # Non-canonical role strings rejected
    with pytest.raises(ValueError) as exc:
        AuditEvent(
            event_type=AuditEventType.WORKSPACE_MEMBER_ROLE_UPDATED,
            outcome=AuditOutcome.SUCCESS,
            metadata={"role": "superadmin"},
        )
    assert "must be one of" in str(exc.value)


def test_target_user_id_validation():
    """Verify target_user_id requires valid UUID string or uuid.UUID instance."""
    user_id = uuid.uuid4()
    event = AuditEvent(
        event_type=AuditEventType.WORKSPACE_MEMBER_INVITED,
        outcome=AuditOutcome.SUCCESS,
        metadata={"target_user_id": str(user_id)},
    )
    assert event.metadata is not None
    assert event.metadata["target_user_id"] == str(user_id)

    with pytest.raises(ValueError) as exc:
        AuditEvent(
            event_type=AuditEventType.WORKSPACE_MEMBER_INVITED,
            outcome=AuditOutcome.SUCCESS,
            metadata={"target_user_id": "not-a-valid-uuid"},
        )
    assert "must be a valid UUID string" in str(exc.value)


def test_error_class_validation():
    """Verify error_class permits safe Python exception identifiers, rejecting arbitrary text."""
    event = AuditEvent(
        event_type=AuditEventType.RATE_LIMIT_INFRASTRUCTURE_FAILURE,
        outcome=AuditOutcome.ERROR,
        metadata={"error_class": "ConnectionRefusedError"},
    )
    assert event.metadata is not None
    assert event.metadata["error_class"] == "ConnectionRefusedError"

    # Arbitrary error message with spaces or sensitive details rejected
    with pytest.raises(ValueError) as exc:
        AuditEvent(
            event_type=AuditEventType.RATE_LIMIT_INFRASTRUCTURE_FAILURE,
            outcome=AuditOutcome.ERROR,
            metadata={"error_class": "Connection to db://postgres:pass@localhost failed"},
        )
    assert "safe Python exception class name" in str(exc.value)


def test_numeric_metadata_validation():
    """Verify numeric metadata rejects booleans, negative integers, and non-finite floats."""
    # Booleans strictly rejected for integer fields
    for field_name in ("limit", "window", "remaining", "retry_after", "failure_count"):
        with pytest.raises(ValueError) as exc:
            AuditEvent(
                event_type=AuditEventType.RATE_LIMIT_EXCEEDED,
                outcome=AuditOutcome.RATE_LIMITED,
                metadata={field_name: True},  # type: ignore[dict-item]
            )
        assert "integer" in str(exc.value)

    # Negative limits/windows rejected
    with pytest.raises(ValueError) as exc_neg:
        AuditEvent(
            event_type=AuditEventType.RATE_LIMIT_EXCEEDED,
            outcome=AuditOutcome.RATE_LIMITED,
            metadata={"limit": -5},
        )
    assert "positive integer" in str(exc_neg.value)

    # Non-finite floats (NaN, Inf) rejected
    with pytest.raises(ValueError) as exc_nan:
        AuditEvent(
            event_type=AuditEventType.RATE_LIMIT_EXCEEDED,
            outcome=AuditOutcome.RATE_LIMITED,
            metadata={"remaining": float("nan")},  # type: ignore[dict-item]
        )
    assert "finite" in str(exc_nan.value) or "integer" in str(exc_nan.value)


def test_scope_and_reason_security_validation():
    """Verify scope and reason cannot be used to inject arbitrary emails, IPs, or tokens."""
    # Email injection rejected
    with pytest.raises(ValueError) as exc_email:
        AuditEvent(
            event_type=AuditEventType.AUTH_LOGIN_FAILURE,
            outcome=AuditOutcome.FAILED,
            metadata={"scope": "victim.user@example.com"},
        )
    assert "must not contain email addresses" in str(exc_email.value)

    # Raw IP injection rejected
    with pytest.raises(ValueError) as exc_ip:
        AuditEvent(
            event_type=AuditEventType.AUTH_LOGIN_FAILURE,
            outcome=AuditOutcome.FAILED,
            metadata={"reason": "198.51.100.25"},
        )
    assert "must not be an unmasked IP address" in str(exc_ip.value)

    # JWT / Token injection rejected
    with pytest.raises(ValueError) as exc_tok:
        AuditEvent(
            event_type=AuditEventType.AUTH_LOGIN_FAILURE,
            outcome=AuditOutcome.FAILED,
            metadata={"scope": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9..."},
        )
    assert "must not contain tokens or sensitive keywords" in str(exc_tok.value)

    # Password keyword rejected
    with pytest.raises(ValueError) as exc_pw:
        AuditEvent(
            event_type=AuditEventType.AUTH_LOGIN_FAILURE,
            outcome=AuditOutcome.FAILED,
            metadata={"reason": "wrong_password_candidate"},
        )
    assert "must not contain tokens or sensitive keywords" in str(exc_pw.value)


def test_request_id_and_reason_code_validation():
    """Verify request_id and reason_code enforce maximum lengths and character allowlists."""
    # Length limits
    with pytest.raises(ValueError) as exc1:
        AuditEvent(
            event_type=AuditEventType.AUTH_LOGIN_SUCCESS,
            outcome=AuditOutcome.SUCCESS,
            request_id="a" * 129,
        )
    assert "exceeds maximum length" in str(exc1.value)

    with pytest.raises(ValueError) as exc2:
        AuditEvent(
            event_type=AuditEventType.AUTH_LOGIN_SUCCESS,
            outcome=AuditOutcome.SUCCESS,
            reason_code="b" * 65,
        )
    assert "exceeds maximum length" in str(exc2.value)

    # Illegal characters
    with pytest.raises(ValueError) as exc3:
        AuditEvent(
            event_type=AuditEventType.AUTH_LOGIN_SUCCESS,
            outcome=AuditOutcome.SUCCESS,
            request_id="req id with spaces",
        )
    assert "contains illegal characters" in str(exc3.value)


# ---------------------------------------------------------------------------
# 5. Prohibited Metadata Keys & Control Character Tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "prohibited_key",
    [
        "password",
        "hashed_password",
        "token",
        "access_token",
        "refresh_token",
        "secret",
        "jwt_secret",
        "cookie",
        "email",
        "raw_email",
        "client_ip",
        "ip",
        "body",
        "payload",
        "unapproved_custom_field",
    ],
)
def test_sensitive_or_unapproved_metadata_keys_rejected(prohibited_key: str):
    """Verify unapproved or sensitive metadata keys are strictly rejected."""
    with pytest.raises(ValueError) as exc_info:
        AuditEvent(
            event_type=AuditEventType.AUTH_LOGIN_FAILURE,
            outcome=AuditOutcome.FAILED,
            metadata={prohibited_key: "some_value"},
        )
    assert "rejected" in str(exc_info.value).lower()


@pytest.mark.parametrize(
    "injection_payload",
    [
        "admin\nNEW_LOG_ENTRY",
        "user\r\nANOTHER_LOG",
        "test\x00null_byte",
        "attempt\x1b[31mANSI_ESCAPE",
    ],
)
def test_newline_and_control_characters_rejected(injection_payload: str):
    """Verify newline and control character injections in reason_code, request_id, or metadata are rejected."""
    with pytest.raises(ValueError) as exc1:
        AuditEvent(
            event_type=AuditEventType.AUTH_LOGIN_FAILURE,
            outcome=AuditOutcome.FAILED,
            reason_code=injection_payload,
        )
    assert "control characters" in str(exc1.value).lower()

    with pytest.raises(ValueError) as exc2:
        AuditEvent(
            event_type=AuditEventType.AUTH_LOGIN_FAILURE,
            outcome=AuditOutcome.FAILED,
            request_id=injection_payload,
        )
    assert "control characters" in str(exc2.value).lower()

    with pytest.raises(ValueError) as exc3:
        AuditEvent(
            event_type=AuditEventType.AUTH_LOGIN_FAILURE,
            outcome=AuditOutcome.FAILED,
            metadata={"scope": injection_payload},
        )
    assert "control characters" in str(exc3.value).lower()


def test_nested_or_non_primitive_metadata_values_rejected():
    """Verify metadata only permits primitive scalar types (str, int, float, bool)."""
    with pytest.raises(ValueError) as exc_info:
        AuditEvent(
            event_type=AuditEventType.AUTH_LOGIN_SUCCESS,
            outcome=AuditOutcome.SUCCESS,
            metadata={"scope": {"nested": "dict"}},  # type: ignore[dict-item]
        )
    assert "must be a string" in str(exc_info.value) or "str, int, float, or bool" in str(exc_info.value)


def test_mask_ip_address_ipv4_and_ipv6():
    """Verify that IP masking correctly truncates IPv4 and IPv6 without exposing full address."""
    assert mask_ip_address("198.51.100.25") == "198.51.100.xxx"
    assert mask_ip_address("10.0.0.1") == "10.0.0.xxx"
    assert mask_ip_address("2001:0db8:85a3:0000:0000:8a2e:0370:7334") == "2001:0db8:85a3:*:*"
    assert mask_ip_address("fe80::1") == "fe80::1:*:*"


# ---------------------------------------------------------------------------
# 6. Logging Severity & Dispatcher Tests
# ---------------------------------------------------------------------------


def test_audit_event_severity_mapping():
    """Verify that severity maps appropriately to risk level."""
    # Critical for replay attacks
    replay_ev = AuditEvent(
        event_type=AuditEventType.AUTH_TOKEN_REPLAY_DETECTED,
        outcome=AuditOutcome.REPLAY_DETECTED,
    )
    assert replay_ev.get_severity() == logging.CRITICAL

    # Error for rate limit infrastructure outage
    infra_ev = AuditEvent(
        event_type=AuditEventType.RATE_LIMIT_INFRASTRUCTURE_FAILURE,
        outcome=AuditOutcome.ERROR,
    )
    assert infra_ev.get_severity() == logging.ERROR

    # Warning for denied/failed/rate-limited operations
    fail_ev = AuditEvent(
        event_type=AuditEventType.AUTH_LOGIN_FAILURE,
        outcome=AuditOutcome.FAILED,
    )
    assert fail_ev.get_severity() == logging.WARNING

    idor_ev = AuditEvent(
        event_type=AuditEventType.AUTHZ_IDOR_ATTEMPT,
        outcome=AuditOutcome.DENIED,
    )
    assert idor_ev.get_severity() == logging.WARNING

    # Info for standard legitimate actions
    login_ev = AuditEvent(
        event_type=AuditEventType.AUTH_LOGIN_SUCCESS,
        outcome=AuditOutcome.SUCCESS,
    )
    assert login_ev.get_severity() == logging.INFO


def test_log_audit_event_dispatcher(caplog: pytest.LogCaptureFixture):
    """Verify log_audit_event emits valid single-line JSON to supportflow.audit logger."""
    actor_id = uuid.uuid4()

    with caplog.at_level(logging.INFO, logger="supportflow.audit"):
        log_audit_event(
            event_type=AuditEventType.AUTH_LOGIN_SUCCESS,
            outcome=AuditOutcome.SUCCESS,
            actor_id=actor_id,
            metadata={"scope": "browser_login"},
        )

    assert len(caplog.records) == 1
    record = caplog.records[0]
    assert record.name == "supportflow.audit"
    assert record.levelno == logging.INFO

    # Parse logged JSON payload
    payload = json.loads(record.message)
    assert payload["event_type"] == "auth.login.success"
    assert payload["outcome"] == "success"
    assert payload["actor_id"] == str(actor_id)
    assert payload["metadata"] == {"scope": "browser_login"}


def test_sensitive_sentinels_never_appear_in_audit_logs(caplog: pytest.LogCaptureFixture):
    """Verify that sensitive sentinels (passwords, tokens, emails, raw IPs) never leak into logs."""
    sentinel_password = "SUPER_SECRET_PLAINTEXT_PASSWORD_999"
    sentinel_token = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.SENTINEL_TOKEN_SECRET"
    sentinel_email = "victim.user@example.com"
    sentinel_raw_ip = "203.0.113.195"

    # 1. Attempting to construct AuditEvent with prohibited keys raises ValueError
    with pytest.raises(ValueError):
        AuditEvent(
            event_type=AuditEventType.AUTH_LOGIN_FAILURE,
            outcome=AuditOutcome.FAILED,
            metadata={"password": sentinel_password},  # type: ignore[dict-item]
        )

    with pytest.raises(ValueError):
        AuditEvent(
            event_type=AuditEventType.AUTH_LOGIN_FAILURE,
            outcome=AuditOutcome.FAILED,
            metadata={"email": sentinel_email},  # type: ignore[dict-item]
        )

    # 2. Attempting to pass sentinels in scope or reason raises ValueError
    with pytest.raises(ValueError):
        AuditEvent(
            event_type=AuditEventType.AUTH_LOGIN_FAILURE,
            outcome=AuditOutcome.FAILED,
            metadata={"scope": sentinel_email},
        )

    with pytest.raises(ValueError):
        AuditEvent(
            event_type=AuditEventType.AUTH_LOGIN_FAILURE,
            outcome=AuditOutcome.FAILED,
            metadata={"reason": sentinel_raw_ip},
        )

    with pytest.raises(ValueError):
        AuditEvent(
            event_type=AuditEventType.AUTH_LOGIN_FAILURE,
            outcome=AuditOutcome.FAILED,
            reason_code=sentinel_token,
        )

    # 3. Attempting to log via log_audit_event suppresses the exception safely without logging sentinels
    with caplog.at_level(logging.DEBUG):
        log_audit_event(
            event_type=AuditEventType.AUTH_LOGIN_FAILURE,
            outcome=AuditOutcome.FAILED,
            metadata={"password": sentinel_password},  # type: ignore[dict-item]
        )
        log_audit_event(
            event_type=AuditEventType.AUTH_LOGIN_FAILURE,
            outcome=AuditOutcome.FAILED,
            metadata={"token": sentinel_token},  # type: ignore[dict-item]
        )

        # 4. Log safe sanitized event with masked IP and HMAC identifier
        log_audit_event(
            event_type=AuditEventType.AUTH_LOGIN_FAILURE,
            outcome=AuditOutcome.FAILED,
            reason_code="invalid_credentials",
            metadata={
                "client_ip_masked": mask_ip_address(sentinel_raw_ip),
                "target_identifier_hash": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
            },
        )

    all_logs = caplog.text
    assert sentinel_password not in all_logs
    assert sentinel_token not in all_logs
    assert sentinel_email not in all_logs
    assert sentinel_raw_ip not in all_logs
    assert "203.0.113.xxx" in all_logs
    assert "Failed to emit audit event: ValueError" in all_logs


def test_exception_privacy_records_error_class_only(caplog: pytest.LogCaptureFixture):
    """Verify that exceptions are recorded by class name only without leaking tracebacks or connection strings."""
    sensitive_db_url = "postgresql+asyncpg://postgres:super_secret_db_pass@127.0.0.1:5433/supportflow_dev"
    try:
        raise ConnectionRefusedError(f"Failed to connect to {sensitive_db_url}")
    except ConnectionRefusedError as exc:
        error_class_name = type(exc).__name__

    with caplog.at_level(logging.ERROR, logger="supportflow.audit"):
        log_audit_event(
            event_type=AuditEventType.RATE_LIMIT_INFRASTRUCTURE_FAILURE,
            outcome=AuditOutcome.ERROR,
            metadata={"error_class": error_class_name},
        )

    assert sensitive_db_url not in caplog.text
    assert "super_secret_db_pass" not in caplog.text
    assert "ConnectionRefusedError" in caplog.text


def test_log_audit_event_safe_failure_handling(caplog: pytest.LogCaptureFixture):
    """Verify that failures within the audit logging subsystem never propagate exceptions to the caller."""
    with patch("app.core.audit.logger.log", side_effect=RuntimeError("Logging stream closed")):
        with caplog.at_level(logging.WARNING, logger="supportflow.system"):
            log_audit_event(
                event_type=AuditEventType.AUTH_LOGIN_SUCCESS,
                outcome=AuditOutcome.SUCCESS,
            )

    assert "Failed to emit audit event: RuntimeError" in caplog.text


def test_no_duplicate_logger_handlers():
    """Verify that importing or calling audit module does not attach duplicate logger handlers."""
    audit_log = logging.getLogger("supportflow.audit")
    initial_handler_count = len(audit_log.handlers)

    for _ in range(5):
        log_audit_event(
            event_type=AuditEventType.AUTH_LOGOUT,
            outcome=AuditOutcome.SUCCESS,
        )

    assert len(audit_log.handlers) == initial_handler_count
