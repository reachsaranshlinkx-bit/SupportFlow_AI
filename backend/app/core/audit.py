"""SupportFlow Structured, Privacy-Safe Security Audit Logging Engine.

Provides structured, privacy-safe audit event logging for security-critical actions
(authentication, authorization, session lifecycle, tenant management, and rate limiting).

Emits single-line JSON records via the dedicated 'supportflow.audit' logger.
Strictly redacts credentials, raw PII (emails, unmasked IP addresses), session
secrets, and arbitrary exception text to satisfy OWASP, GDPR, and CCPA standards.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
import ipaddress
import json
import logging
import math
import re
from types import MappingProxyType
from typing import Any, Final
import uuid

from app.models.membership import WorkspaceRole

logger = logging.getLogger("supportflow.audit")
logger.disabled = False
if logger.level == logging.NOTSET:
    logger.setLevel(logging.INFO)


# ---------------------------------------------------------------------------
# 1. Controlled Event Types & Outcomes
# ---------------------------------------------------------------------------


class AuditEventType(StrEnum):
    """Controlled security audit event types."""

    # Authentication & Registration
    AUTH_LOGIN_SUCCESS = "auth.login.success"
    AUTH_LOGIN_FAILURE = "auth.login.failure"
    AUTH_REGISTER_SUCCESS = "auth.register.success"
    AUTH_LOGOUT = "auth.logout"
    AUTH_TOKEN_ROTATED = "auth.token.rotated"
    AUTH_TOKEN_REPLAY_DETECTED = "auth.token.replay_detected"

    # Authorization & Tenant Isolation
    AUTHZ_PERMISSION_DENIED = "authz.permission_denied"
    AUTHZ_IDOR_ATTEMPT = "authz.idor_attempt"
    WORKSPACE_MEMBER_INVITED = "workspace.member.invited"
    WORKSPACE_MEMBER_ROLE_UPDATED = "workspace.member.role_updated"
    WORKSPACE_MEMBER_REMOVED = "workspace.member.removed"
    WORKSPACE_OWNERSHIP_TRANSFERRED = "workspace.ownership_transferred"

    # Rate Limiting & Infrastructure
    RATE_LIMIT_EXCEEDED = "rate_limit.exceeded"
    RATE_LIMIT_INFRASTRUCTURE_FAILURE = "rate_limit.infrastructure_failure"


class AuditOutcome(StrEnum):
    """Controlled outcomes for audit events."""

    SUCCESS = "success"
    DENIED = "denied"
    FAILED = "failed"
    REPLAY_DETECTED = "replay_detected"
    RATE_LIMITED = "rate_limited"
    ERROR = "error"


# ---------------------------------------------------------------------------
# 2. Allowlisted Metadata Keys & Prohibited Data Guards
# ---------------------------------------------------------------------------

# Strictly permitted non-sensitive metadata keys
ALLOWED_METADATA_KEYS: Final[frozenset[str]] = frozenset({
    "scope",
    "limit",
    "window",
    "remaining",
    "retry_after",
    "role",
    "previous_role",
    "target_user_id",
    "target_identifier_hash",
    "client_ip_masked",
    "failure_count",
    "error_class",
    "reason",
})

# Forbidden keys that must never appear in metadata
FORBIDDEN_KEY_SUBSTRINGS: Final[tuple[str, ...]] = (
    "password",
    "token",
    "secret",
    "cookie",
    "credential",
    "key",
    "email",
    "body",
    "payload",
    "authorization",
    "bearer",
    "raw",
    "redis",
)

# Reject strings containing unescaped newlines or control characters (log injection protection)
CONTROL_CHAR_REGEX: Final[re.Pattern[str]] = re.compile(r"[\r\n\x00-\x1f\x7f-\x9f]")

# Validation patterns
SAFE_IDENTIFIER_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[a-zA-Z0-9_.:-]+$")
SAFE_REASON_CODE_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[a-zA-Z0-9_.-]+$")
HEX_64_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[0-9a-fA-F]{64}$")
ERROR_CLASS_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_.]*$")

# Substrings that must never appear in reason, scope, or identifier values
SENSITIVE_TEXT_SUBSTRINGS: Final[tuple[str, ...]] = (
    "password",
    "token",
    "secret",
    "cookie",
    "bearer",
)


def _sanitize_string(val: str, field_name: str) -> str:
    """Validate and sanitize string fields to prevent log forging and control character injection."""
    if CONTROL_CHAR_REGEX.search(val):
        raise ValueError(
            f"Audit field '{field_name}' contains illegal control characters or newlines."
        )
    return val.strip()


def _validate_scope_or_reason(val: str, field_name: str) -> str:
    """Validate that scope and reason values do not leak sensitive text, emails, or IPs."""
    clean = _sanitize_string(val, field_name)
    if len(clean) > 64:
        raise ValueError(f"Field '{field_name}' exceeds maximum length of 64 characters.")
    if "@" in clean:
        raise ValueError(f"Field '{field_name}' must not contain email addresses.")
    if clean.startswith("ey") or any(sub in clean.lower() for sub in SENSITIVE_TEXT_SUBSTRINGS):
        raise ValueError(f"Field '{field_name}' must not contain tokens or sensitive keywords.")
    try:
        ipaddress.ip_address(clean)
        raise ValueError(f"Field '{field_name}' must not be an unmasked IP address.")
    except ValueError as exc:
        if "must not be an unmasked IP address" in str(exc):
            raise
    if not SAFE_REASON_CODE_PATTERN.match(clean):
        raise ValueError(f"Field '{field_name}' contains illegal characters.")
    return clean


def mask_ip_address(ip_str: str) -> str:
    """Mask IPv4 or IPv6 address for privacy-safe audit logging.

    - IPv4: 198.51.100.25 -> 198.51.100.xxx
    - IPv6: 2001:db8::cafe:1 -> 2001:db8:*:*
    """
    cleaned = ip_str.strip()
    if ":" in cleaned:
        # IPv6: mask host interface identifiers
        parts = cleaned.split(":")
        prefix = ":".join(parts[:3]) if len(parts) >= 3 else parts[0]
        return f"{prefix}:*:*"
    elif "." in cleaned:
        # IPv4: mask the last octet
        parts = cleaned.split(".")
        if len(parts) == 4:
            return f"{parts[0]}.{parts[1]}.{parts[2]}.xxx"
    return "xxx.xxx.xxx.xxx"


# ---------------------------------------------------------------------------
# 3. Structured Audit Event Model
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class AuditEvent:
    """Immutable, strongly typed security audit event.

    Strictly validates all fields against allowlists and field-specific rules,
    enforcing genuine immutability and guarding against PII leakage and log injection.
    """

    event_type: AuditEventType
    outcome: AuditOutcome
    timestamp: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    actor_id: uuid.UUID | None = None
    workspace_id: uuid.UUID | None = None
    request_id: str | None = None
    reason_code: str | None = None
    metadata: Mapping[str, str | int | float | bool] | None = None

    def __post_init__(self) -> None:
        # 1. Validate event_type and outcome enums
        if not isinstance(self.event_type, AuditEventType):
            raise ValueError(
                f"Invalid audit event_type '{self.event_type}'. Must be an instance of AuditEventType."
            )
        if not isinstance(self.outcome, AuditOutcome):
            raise ValueError(
                f"Invalid audit outcome '{self.outcome}'. Must be an instance of AuditOutcome."
            )

        # 2. Ensure timezone-aware UTC timestamp
        if not isinstance(self.timestamp, datetime):
            raise ValueError("Audit event timestamp must be a datetime object.")
        if self.timestamp.tzinfo is None:
            raise ValueError("Audit event timestamp must be timezone-aware (UTC).")

        # 3. Validate actor_id and workspace_id
        if self.actor_id is not None and not isinstance(self.actor_id, uuid.UUID):
            raise ValueError("actor_id must be a uuid.UUID instance if provided.")
        if self.workspace_id is not None and not isinstance(self.workspace_id, uuid.UUID):
            raise ValueError("workspace_id must be a uuid.UUID instance if provided.")

        # 4. Validate request_id and reason_code
        if self.request_id is not None:
            if not isinstance(self.request_id, str):
                raise ValueError("request_id must be a string if provided.")
            if len(self.request_id) > 128:
                raise ValueError("request_id exceeds maximum length of 128 characters.")
            clean_req_id = _sanitize_string(self.request_id, "request_id")
            if not SAFE_IDENTIFIER_PATTERN.match(clean_req_id):
                raise ValueError("request_id contains illegal characters.")

        if self.reason_code is not None:
            if not isinstance(self.reason_code, str):
                raise ValueError("reason_code must be a string if provided.")
            _validate_scope_or_reason(self.reason_code, "reason_code")

        # 5. Field-specific metadata validation & genuine immutability via defensive copy
        if self.metadata is not None:
            if not isinstance(self.metadata, (dict, Mapping)):
                raise ValueError("metadata must be a dictionary or mapping if provided.")

            validated_metadata: dict[str, str | int | float | bool] = {}

            for k, v in self.metadata.items():
                if not isinstance(k, str):
                    raise ValueError(f"Metadata key must be a string, got {type(k).__name__}")
                clean_k = k.strip().lower()

                # Check strict allowlist
                if clean_k not in ALLOWED_METADATA_KEYS:
                    raise ValueError(
                        f"Unapproved metadata key '{k}' rejected. Allowed keys: {sorted(ALLOWED_METADATA_KEYS)}"
                    )

                # Check forbidden substrings (defense in depth)
                if any(sub in clean_k for sub in FORBIDDEN_KEY_SUBSTRINGS):
                    raise ValueError(f"Prohibited sensitive metadata key '{k}' rejected.")

                # Reject non-finite floats
                if isinstance(v, float):
                    if not math.isfinite(v):
                        raise ValueError(f"Metadata '{k}' float value must be finite (not NaN or Infinity).")

                # Field-specific validation
                if clean_k == "target_identifier_hash":
                    if not isinstance(v, str) or not HEX_64_PATTERN.match(v):
                        raise ValueError("Metadata 'target_identifier_hash' must be exactly 64 hexadecimal characters.")
                    validated_metadata[clean_k] = v.lower()

                elif clean_k == "client_ip_masked":
                    if not isinstance(v, str):
                        raise ValueError("Metadata 'client_ip_masked' must be a string.")
                    is_raw_ip = False
                    try:
                        ipaddress.ip_address(v)
                        is_raw_ip = True
                    except ValueError:
                        is_raw_ip = False
                    if is_raw_ip:
                        raise ValueError("Metadata 'client_ip_masked' contains an unmasked IP address.")
                    if not (v.endswith(".xxx") or v == "xxx.xxx.xxx.xxx" or ":*:*" in v):
                        raise ValueError("Metadata 'client_ip_masked' must be a properly masked IPv4 or IPv6 address.")
                    validated_metadata[clean_k] = v

                elif clean_k in ("role", "previous_role"):
                    if not isinstance(v, (str, WorkspaceRole)):
                        raise ValueError(f"Metadata '{k}' must be a valid WorkspaceRole.")
                    role_str = v.value if isinstance(v, WorkspaceRole) else str(v).strip().lower()
                    valid_roles = {r.value for r in WorkspaceRole}
                    if role_str not in valid_roles:
                        raise ValueError(f"Metadata '{k}' must be one of {sorted(valid_roles)}, got '{v}'.")
                    validated_metadata[clean_k] = role_str

                elif clean_k == "target_user_id":
                    if isinstance(v, uuid.UUID):
                        validated_metadata[clean_k] = str(v)
                    elif isinstance(v, str):
                        try:
                            validated_metadata[clean_k] = str(uuid.UUID(v.strip()))
                        except ValueError:
                            raise ValueError("Metadata 'target_user_id' must be a valid UUID string.")
                    else:
                        raise ValueError("Metadata 'target_user_id' must be a UUID or UUID string.")

                elif clean_k == "error_class":
                    if not isinstance(v, str) or len(v) > 64 or not ERROR_CLASS_PATTERN.match(v):
                        raise ValueError("Metadata 'error_class' must be a safe Python exception class name of up to 64 characters.")
                    validated_metadata[clean_k] = v

                elif clean_k in ("limit", "window"):
                    if isinstance(v, bool) or not isinstance(v, int) or v <= 0:
                        raise ValueError(f"Metadata '{k}' must be a positive integer.")
                    validated_metadata[clean_k] = v

                elif clean_k in ("remaining", "retry_after", "failure_count"):
                    if isinstance(v, bool) or not isinstance(v, int) or v < 0:
                        raise ValueError(f"Metadata '{k}' must be a non-negative integer.")
                    validated_metadata[clean_k] = v

                elif clean_k in ("scope", "reason"):
                    if not isinstance(v, str):
                        raise ValueError(f"Metadata '{k}' must be a string.")
                    clean_val = _validate_scope_or_reason(v, f"metadata[{k}]")
                    validated_metadata[clean_k] = clean_val

                else:
                    if not isinstance(v, (str, int, float, bool)):
                        raise ValueError(
                            f"Metadata value for '{k}' must be str, int, float, or bool; got {type(v).__name__}"
                        )
                    if isinstance(v, str):
                        _sanitize_string(v, f"metadata[{k}]")
                    validated_metadata[clean_k] = v

            # Expose immutable metadata via MappingProxyType
            object.__setattr__(self, "metadata", MappingProxyType(validated_metadata))
        else:
            object.__setattr__(self, "metadata", None)

    def get_severity(self) -> int:
        """Derive standard Python logging severity from event type and outcome."""
        # Critical severity for severe breach attempts
        if self.event_type == AuditEventType.AUTH_TOKEN_REPLAY_DETECTED:
            return logging.CRITICAL

        # Error severity for infrastructure failure
        if self.event_type == AuditEventType.RATE_LIMIT_INFRASTRUCTURE_FAILURE:
            return logging.ERROR

        # Warning severity for authorization denials, IDOR attempts, rate limits, and login failures
        if self.outcome in (AuditOutcome.DENIED, AuditOutcome.FAILED, AuditOutcome.RATE_LIMITED):
            return logging.WARNING

        if self.event_type in (
            AuditEventType.AUTHZ_PERMISSION_DENIED,
            AuditEventType.AUTHZ_IDOR_ATTEMPT,
            AuditEventType.RATE_LIMIT_EXCEEDED,
            AuditEventType.AUTH_LOGIN_FAILURE,
        ):
            return logging.WARNING

        # Standard informational severity for legitimate lifecycle operations
        return logging.INFO

    def to_dict(self) -> dict[str, Any]:
        """Convert event to serializable dictionary format."""
        # Formatted UTC timestamp with millisecond precision: YYYY-MM-DDTHH:MM:SS.sssZ
        ts_utc = self.timestamp.astimezone(timezone.utc)
        ts_formatted = ts_utc.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"

        data: dict[str, Any] = {
            "timestamp": ts_formatted,
            "event_type": str(self.event_type),
            "outcome": str(self.outcome),
        }

        if self.actor_id is not None:
            data["actor_id"] = str(self.actor_id)
        if self.workspace_id is not None:
            data["workspace_id"] = str(self.workspace_id)
        if self.request_id is not None:
            data["request_id"] = self.request_id
        if self.reason_code is not None:
            data["reason_code"] = self.reason_code
        if self.metadata is not None:
            data["metadata"] = dict(self.metadata)

        return data

    def to_json(self) -> str:
        """Serialize event to single-line JSON string without formatting newlines."""
        return json.dumps(
            self.to_dict(),
            ensure_ascii=True,
            separators=(",", ":"),
            sort_keys=True,
        )


# ---------------------------------------------------------------------------
# 4. Audit Logger Dispatcher
# ---------------------------------------------------------------------------


def log_audit_event(
    event_type: AuditEventType,
    outcome: AuditOutcome,
    *,
    actor_id: uuid.UUID | None = None,
    workspace_id: uuid.UUID | None = None,
    request_id: str | None = None,
    reason_code: str | None = None,
    metadata: Mapping[str, str | int | float | bool] | None = None,
    timestamp: datetime | None = None,
) -> None:
    """Emit a structured security audit event.

    Emits single-line JSON records to the 'supportflow.audit' logger.
    Guarantees failure resilience: logging infrastructure failures will
    never raise unhandled exceptions into the caller's request transaction.
    """
    try:
        if logger.disabled:
            logger.disabled = False
        event = AuditEvent(
            event_type=event_type,
            outcome=outcome,
            timestamp=timestamp or datetime.now(timezone.utc),
            actor_id=actor_id,
            workspace_id=workspace_id,
            request_id=request_id,
            reason_code=reason_code,
            metadata=metadata,
        )
        payload = event.to_json()
        severity = event.get_severity()
        logger.log(severity, payload)
    except Exception as exc:
        # Fail safely: log diagnostic warning to fallback system logger, never raise to caller
        logging.getLogger("supportflow.system").warning(
            "Failed to emit audit event: %s", type(exc).__name__
        )
