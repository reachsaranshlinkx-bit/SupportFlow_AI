"""Unit tests for SupportFlow Ticket and TicketMessage Pydantic Schemas.

Validates:
- TicketCreateRequest: validation, defaults, trimming, length, timezone-awareness, extra field rejection.
- TicketUpdateRequest: partial updates, empty update rejection, explicit null vs omitted semantics.
- TicketMessageCreateRequest: content trimming, length, visibility defaults, extra field rejection.
- TicketResponse, TicketDetailResponse, TicketMessageResponse: serialization from dict and ORM model.
- Pagination bounds on TicketListResponse and TicketMessageListResponse.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from app.models.ticket import (
    CommunicationChannel,
    MessageAuthorType,
    MessageVisibility,
    Ticket,
    TicketCategory,
    TicketMessage,
    TicketPriority,
    TicketStatus,
)
from app.schemas.ticket import (
    MAX_MESSAGE_CONTENT_LENGTH,
    MAX_SUBJECT_LENGTH,
    TicketAgentSummary,
    TicketCreateRequest,
    TicketCustomerSummary,
    TicketDetailResponse,
    TicketListResponse,
    TicketMessageCreateRequest,
    TicketMessageListResponse,
    TicketMessageResponse,
    TicketOrderItemSummary,
    TicketOrderSummary,
    TicketResponse,
    TicketUpdateRequest,
)

pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------------
# TicketCreateRequest Tests
# ---------------------------------------------------------------------------


def test_ticket_create_request_valid_minimal() -> None:
    """Verify minimal valid TicketCreateRequest with default priority and channel."""
    cust_id = uuid.uuid4()
    deadline = datetime.now(UTC) + timedelta(hours=4)

    req = TicketCreateRequest(
        customer_id=cust_id,
        subject="Torn collar on sweater",
        category=TicketCategory.DAMAGED_ITEM,
        sla_deadline=deadline,
    )

    assert req.customer_id == cust_id
    assert req.order_id is None
    assert req.subject == "Torn collar on sweater"
    assert req.priority == TicketPriority.NORMAL
    assert req.priority == "normal"
    assert req.category == TicketCategory.DAMAGED_ITEM
    assert req.category == "damaged_item"
    assert req.channel == CommunicationChannel.EMAIL
    assert req.channel == "email"
    assert req.sla_deadline == deadline


def test_ticket_create_request_valid_full() -> None:
    """Verify full TicketCreateRequest with optional order_id and explicit priority/channel."""
    cust_id = uuid.uuid4()
    order_id = uuid.uuid4()
    deadline = datetime.now(UTC) + timedelta(hours=2)

    req = TicketCreateRequest(
        customer_id=cust_id,
        order_id=order_id,
        subject="Tracking inquiry for espresso machine",
        priority=TicketPriority.URGENT,
        category=TicketCategory.DELIVERY_DELAY,
        channel=CommunicationChannel.CHAT,
        sla_deadline=deadline,
    )

    assert req.customer_id == cust_id
    assert req.order_id == order_id
    assert req.subject == "Tracking inquiry for espresso machine"
    assert req.priority == TicketPriority.URGENT
    assert req.priority == "urgent"
    assert req.category == TicketCategory.DELIVERY_DELAY
    assert req.category == "delivery_delay"
    assert req.channel == CommunicationChannel.CHAT
    assert req.channel == "chat"
    assert req.sla_deadline == deadline


@pytest.mark.parametrize(
    "priority",
    [
        TicketPriority.LOW,
        TicketPriority.NORMAL,
        TicketPriority.HIGH,
        TicketPriority.URGENT,
        "low",
        "normal",
        "high",
        "urgent",
    ],
)
def test_ticket_create_request_all_priorities(priority: TicketPriority | str) -> None:
    """All valid TicketPriority values are accepted."""
    req = TicketCreateRequest(
        customer_id=uuid.uuid4(),
        subject="Priority test",
        priority=priority,  # type: ignore[arg-type]
        category=TicketCategory.PRODUCT_INQUIRY,
        sla_deadline=datetime.now(UTC),
    )
    expected = priority.value if isinstance(priority, TicketPriority) else priority
    assert req.priority == expected


@pytest.mark.parametrize("bad_priority", ["medium", "critical", "highest", "foo", ""])
def test_ticket_create_request_invalid_priority_rejected(bad_priority: str) -> None:
    """Invalid or obsolete priority values (including 'medium') must be rejected."""
    with pytest.raises(ValidationError) as exc_info:
        TicketCreateRequest(
            customer_id=uuid.uuid4(),
            subject="Bad priority test",
            priority=bad_priority,  # type: ignore[arg-type]
            category=TicketCategory.PRODUCT_INQUIRY,
            sla_deadline=datetime.now(UTC),
        )
    assert "priority" in str(exc_info.value)


@pytest.mark.parametrize(
    "category",
    [
        TicketCategory.DAMAGED_ITEM,
        TicketCategory.DELIVERY_DELAY,
        TicketCategory.RETURN_REFUND,
        TicketCategory.ORDER_CANCELLATION,
        TicketCategory.PRODUCT_INQUIRY,
        TicketCategory.BILLING_ISSUE,
        TicketCategory.WARRANTY_CLAIM,
        "damaged_item",
        "delivery_delay",
        "return_refund",
        "order_cancellation",
        "product_inquiry",
        "billing_issue",
        "warranty_claim",
    ],
)
def test_ticket_create_request_all_categories(category: TicketCategory | str) -> None:
    """All 7 e-commerce TicketCategory values are accepted."""
    req = TicketCreateRequest(
        customer_id=uuid.uuid4(),
        subject="Category test",
        category=category,  # type: ignore[arg-type]
        sla_deadline=datetime.now(UTC),
    )
    expected = category.value if isinstance(category, TicketCategory) else category
    assert req.category == expected


@pytest.mark.parametrize(
    "bad_category",
    ["general", "shipping", "technical_support", "refund", "returns", ""],
)
def test_ticket_create_request_invalid_category_rejected(bad_category: str) -> None:
    """Non-existent categories must be rejected."""
    with pytest.raises(ValidationError) as exc_info:
        TicketCreateRequest(
            customer_id=uuid.uuid4(),
            subject="Bad category test",
            category=bad_category,  # type: ignore[arg-type]
            sla_deadline=datetime.now(UTC),
        )
    assert "category" in str(exc_info.value)


@pytest.mark.parametrize(
    "channel",
    [
        CommunicationChannel.EMAIL,
        CommunicationChannel.CHAT,
        CommunicationChannel.WEB,
        CommunicationChannel.PHONE,
        "email",
        "chat",
        "web",
        "phone",
    ],
)
def test_ticket_create_request_all_channels(
    channel: CommunicationChannel | str,
) -> None:
    """All valid CommunicationChannel values are accepted."""
    req = TicketCreateRequest(
        customer_id=uuid.uuid4(),
        subject="Channel test",
        category=TicketCategory.PRODUCT_INQUIRY,
        channel=channel,  # type: ignore[arg-type]
        sla_deadline=datetime.now(UTC),
    )
    expected = channel.value if isinstance(channel, CommunicationChannel) else channel
    assert req.channel == expected


@pytest.mark.parametrize(
    "bad_channel",
    ["contact_form", "social", "slack", "sms", "whatsapp", ""],
)
def test_ticket_create_request_invalid_channel_rejected(bad_channel: str) -> None:
    """Removed and invalid channels ('contact_form', 'social', etc.) must be rejected."""
    with pytest.raises(ValidationError) as exc_info:
        TicketCreateRequest(
            customer_id=uuid.uuid4(),
            subject="Bad channel test",
            category=TicketCategory.PRODUCT_INQUIRY,
            channel=bad_channel,  # type: ignore[arg-type]
            sla_deadline=datetime.now(UTC),
        )
    assert "channel" in str(exc_info.value)


@pytest.mark.parametrize(
    "raw_subject,expected",
    [
        ("Need order cancellation", "Need order cancellation"),
        ("  Leading and trailing whitespace  ", "Leading and trailing whitespace"),
        ("Short", "Short"),
        ("x" * MAX_SUBJECT_LENGTH, "x" * MAX_SUBJECT_LENGTH),
    ],
)
def test_ticket_create_request_subject_trimming(
    raw_subject: str, expected: str
) -> None:
    """Subject string is trimmed correctly."""
    req = TicketCreateRequest(
        customer_id=uuid.uuid4(),
        subject=raw_subject,
        category=TicketCategory.PRODUCT_INQUIRY,
        sla_deadline=datetime.now(UTC),
    )
    assert req.subject == expected


@pytest.mark.parametrize("empty_subject", ["", "   ", "\t\n  \r"])
def test_ticket_create_request_empty_subject_rejected(empty_subject: str) -> None:
    """Empty or whitespace-only subject lines must raise ValidationError."""
    with pytest.raises(ValidationError) as exc_info:
        TicketCreateRequest(
            customer_id=uuid.uuid4(),
            subject=empty_subject,
            category=TicketCategory.PRODUCT_INQUIRY,
            sla_deadline=datetime.now(UTC),
        )
    assert "Subject cannot be empty or whitespace" in str(exc_info.value)


def test_ticket_create_request_subject_exceeds_max_length() -> None:
    """Subjects exceeding 255 characters must be rejected."""
    with pytest.raises(ValidationError) as exc_info:
        TicketCreateRequest(
            customer_id=uuid.uuid4(),
            subject="s" * (MAX_SUBJECT_LENGTH + 1),
            category=TicketCategory.PRODUCT_INQUIRY,
            sla_deadline=datetime.now(UTC),
        )
    assert "cannot exceed 255 characters" in str(exc_info.value)


def test_ticket_create_request_timezone_aware_deadline_accepted() -> None:
    """Timezone-aware datetime with UTC or custom offset is accepted."""
    custom_tz = timezone(timedelta(hours=5, minutes=30))
    dt_utc = datetime.now(UTC)
    dt_custom = datetime.now(custom_tz)

    req1 = TicketCreateRequest(
        customer_id=uuid.uuid4(),
        subject="Timezone test UTC",
        category=TicketCategory.PRODUCT_INQUIRY,
        sla_deadline=dt_utc,
    )
    assert req1.sla_deadline == dt_utc

    req2 = TicketCreateRequest(
        customer_id=uuid.uuid4(),
        subject="Timezone test Custom",
        category=TicketCategory.PRODUCT_INQUIRY,
        sla_deadline=dt_custom,
    )
    assert req2.sla_deadline == dt_custom


def test_ticket_create_request_naive_deadline_rejected() -> None:
    """Naive datetime without timezone must raise ValidationError."""
    naive_dt = datetime(2026, 11, 23, 14, 0, 0)

    with pytest.raises(ValidationError) as exc_info:
        TicketCreateRequest(
            customer_id=uuid.uuid4(),
            subject="Naive SLA test",
            category=TicketCategory.PRODUCT_INQUIRY,
            sla_deadline=naive_dt,
        )
    assert "must be a timezone-aware datetime" in str(exc_info.value)


@pytest.mark.parametrize(
    "forbidden_field,value",
    [
        ("workspace_id", str(uuid.uuid4())),
        ("id", str(uuid.uuid4())),
        ("display_id", "TKT-1042"),
        ("status", "open"),
        ("assigned_agent_id", str(uuid.uuid4())),
        ("created_at", "2026-11-23T12:00:00Z"),
        ("updated_at", "2026-11-23T12:00:00Z"),
        ("deleted_at", None),
        ("sla_remaining_minutes", 120),
        ("sentiment_score", 0.95),
        ("csat_rating", 5),
    ],
)
def test_ticket_create_request_extra_fields_forbidden(
    forbidden_field: str, value: object
) -> None:
    """Server-controlled and extra fields must be strictly forbidden on TicketCreateRequest."""
    payload = {
        "customer_id": str(uuid.uuid4()),
        "subject": "Extra field test",
        "category": "product_inquiry",
        "sla_deadline": datetime.now(UTC).isoformat(),
        forbidden_field: value,
    }
    with pytest.raises(ValidationError) as exc_info:
        TicketCreateRequest.model_validate(payload)
    assert "Extra inputs are not permitted" in str(exc_info.value)


# ---------------------------------------------------------------------------
# TicketUpdateRequest Tests
# ---------------------------------------------------------------------------


def test_ticket_update_request_empty_payload_rejected() -> None:
    """Empty update request must be rejected with at-least-one-field error."""
    with pytest.raises(ValidationError) as exc_info:
        TicketUpdateRequest()
    assert "At least one field must be provided for update" in str(exc_info.value)

    with pytest.raises(ValidationError) as exc_info:
        TicketUpdateRequest.model_validate({})
    assert "At least one field must be provided for update" in str(exc_info.value)


def test_ticket_update_request_valid_single_fields() -> None:
    """Updating any single valid field succeeds."""
    new_agent_id = uuid.uuid4()
    req_agent = TicketUpdateRequest(assigned_agent_id=new_agent_id)
    assert req_agent.assigned_agent_id == new_agent_id
    assert req_agent.model_fields_set == {"assigned_agent_id"}

    req_status = TicketUpdateRequest(status=TicketStatus.RESOLVED)
    assert req_status.status == TicketStatus.RESOLVED
    assert req_status.model_fields_set == {"status"}

    req_priority = TicketUpdateRequest(priority=TicketPriority.URGENT)
    assert req_priority.priority == TicketPriority.URGENT
    assert req_priority.model_fields_set == {"priority"}

    req_cat = TicketUpdateRequest(category=TicketCategory.BILLING_ISSUE)
    assert req_cat.category == TicketCategory.BILLING_ISSUE
    assert req_cat.model_fields_set == {"category"}

    req_ch = TicketUpdateRequest(channel=CommunicationChannel.PHONE)
    assert req_ch.channel == CommunicationChannel.PHONE
    assert req_ch.model_fields_set == {"channel"}

    now_tz = datetime.now(UTC) + timedelta(hours=6)
    req_sla = TicketUpdateRequest(sla_deadline=now_tz)
    assert req_sla.sla_deadline == now_tz
    assert req_sla.model_fields_set == {"sla_deadline"}


def test_ticket_update_request_explicit_null_for_order_and_agent_allowed() -> None:
    """Explicit null is allowed for order_id and assigned_agent_id to clear relationships."""
    req_order = TicketUpdateRequest.model_validate({"order_id": None})
    assert "order_id" in req_order.model_fields_set
    assert req_order.order_id is None

    req_agent = TicketUpdateRequest.model_validate({"assigned_agent_id": None})
    assert "assigned_agent_id" in req_agent.model_fields_set
    assert req_agent.assigned_agent_id is None

    req_both = TicketUpdateRequest.model_validate(
        {"order_id": None, "assigned_agent_id": None}
    )
    assert req_both.model_fields_set == {"order_id", "assigned_agent_id"}
    assert req_both.order_id is None
    assert req_both.assigned_agent_id is None


@pytest.mark.parametrize(
    "non_nullable_field",
    [
        "subject",
        "status",
        "priority",
        "category",
        "channel",
        "sla_deadline",
    ],
)
def test_ticket_update_request_explicit_null_rejected_for_non_nullable_fields(
    non_nullable_field: str,
) -> None:
    """Explicit null must be rejected for subject, status, priority, category, channel, sla_deadline."""
    payload = {non_nullable_field: None}
    with pytest.raises(ValidationError) as exc_info:
        TicketUpdateRequest.model_validate(payload)
    assert f"Field '{non_nullable_field}' cannot be null" in str(exc_info.value)


def test_ticket_update_request_omitted_vs_explicit_null() -> None:
    """Verify model_fields_set differentiates omitted fields from explicitly provided fields."""
    # When updating only subject, other fields are omitted and not in model_fields_set
    req = TicketUpdateRequest(subject="New subject")
    assert req.model_fields_set == {"subject"}
    assert "order_id" not in req.model_fields_set
    assert "assigned_agent_id" not in req.model_fields_set
    assert "status" not in req.model_fields_set

    # When explicitly passing order_id=None, it is in model_fields_set
    req2 = TicketUpdateRequest(order_id=None)
    assert req2.model_fields_set == {"order_id"}


def test_ticket_update_request_subject_trimming_and_empty_check() -> None:
    """Subject on update is trimmed and rejects empty strings."""
    req = TicketUpdateRequest(subject="  Updated subject line  ")
    assert req.subject == "Updated subject line"

    with pytest.raises(ValidationError) as exc_info:
        TicketUpdateRequest(subject="   ")
    assert "Subject cannot be empty or whitespace" in str(exc_info.value)


def test_ticket_update_request_naive_sla_deadline_rejected() -> None:
    """Naive sla_deadline on update must be rejected."""
    naive_dt = datetime(2026, 11, 23, 16, 0, 0)
    with pytest.raises(ValidationError) as exc_info:
        TicketUpdateRequest(sla_deadline=naive_dt)
    assert "must be a timezone-aware datetime" in str(exc_info.value)


@pytest.mark.parametrize(
    "forbidden_field,value",
    [
        ("workspace_id", str(uuid.uuid4())),
        ("customer_id", str(uuid.uuid4())),
        ("id", str(uuid.uuid4())),
        ("display_id", "TKT-1042"),
        ("created_at", "2026-11-23T12:00:00Z"),
        ("deleted_at", None),
    ],
)
def test_ticket_update_request_extra_fields_forbidden(
    forbidden_field: str, value: object
) -> None:
    """Immutable/server-managed fields cannot be injected during update."""
    payload = {"subject": "Valid update", forbidden_field: value}
    with pytest.raises(ValidationError) as exc_info:
        TicketUpdateRequest.model_validate(payload)
    assert "Extra inputs are not permitted" in str(exc_info.value)


# ---------------------------------------------------------------------------
# TicketMessageCreateRequest Tests
# ---------------------------------------------------------------------------


def test_ticket_message_create_request_valid_minimal() -> None:
    """Minimal message create request with default PUBLIC visibility."""
    req = TicketMessageCreateRequest(content="Hello support, my item arrived torn.")
    assert req.content == "Hello support, my item arrived torn."
    assert req.visibility == MessageVisibility.PUBLIC
    assert req.visibility == "public"


def test_ticket_message_create_request_valid_internal() -> None:
    """Message create request with explicit INTERNAL visibility."""
    req = TicketMessageCreateRequest(
        content="Internal note: customer is eligible for immediate replacement.",
        visibility=MessageVisibility.INTERNAL,
    )
    assert (
        req.content == "Internal note: customer is eligible for immediate replacement."
    )
    assert req.visibility == MessageVisibility.INTERNAL
    assert req.visibility == "internal"


@pytest.mark.parametrize(
    "raw_content,expected",
    [
        ("Need replacement unit.", "Need replacement unit."),
        ("   Whitespace padded content   ", "Whitespace padded content"),
        ("x" * MAX_MESSAGE_CONTENT_LENGTH, "x" * MAX_MESSAGE_CONTENT_LENGTH),
    ],
)
def test_ticket_message_create_request_content_trimming(
    raw_content: str, expected: str
) -> None:
    """Message content is trimmed correctly."""
    req = TicketMessageCreateRequest(content=raw_content)
    assert req.content == expected


@pytest.mark.parametrize("empty_content", ["", "   ", "\t\r\n"])
def test_ticket_message_create_request_empty_content_rejected(
    empty_content: str,
) -> None:
    """Empty or whitespace-only message content must raise ValidationError."""
    with pytest.raises(ValidationError) as exc_info:
        TicketMessageCreateRequest(content=empty_content)
    assert "Message content cannot be empty or whitespace" in str(exc_info.value)


def test_ticket_message_create_request_content_exceeds_max_length() -> None:
    """Message content exceeding 20,000 characters must be rejected."""
    with pytest.raises(ValidationError) as exc_info:
        TicketMessageCreateRequest(content="m" * (MAX_MESSAGE_CONTENT_LENGTH + 1))
    assert "cannot exceed 20000 characters" in str(exc_info.value)


@pytest.mark.parametrize("bad_visibility", ["private", "secret", "confidential", ""])
def test_ticket_message_create_request_invalid_visibility_rejected(
    bad_visibility: str,
) -> None:
    """Invalid visibility values must be rejected."""
    with pytest.raises(ValidationError) as exc_info:
        TicketMessageCreateRequest(content="Test message", visibility=bad_visibility)  # type: ignore[arg-type]
    assert "visibility" in str(exc_info.value)


@pytest.mark.parametrize(
    "forbidden_field,value",
    [
        ("author_type", "agent"),
        ("author_user_id", str(uuid.uuid4())),
        ("author_customer_id", str(uuid.uuid4())),
        ("author_name", "Alex Rivera"),
        ("author_avatar", "AR"),
        ("workspace_id", str(uuid.uuid4())),
        ("ticket_id", str(uuid.uuid4())),
        ("id", str(uuid.uuid4())),
        ("created_at", "2026-11-23T12:00:00Z"),
        ("attachments", [{"name": "photo.jpg"}]),
    ],
)
def test_ticket_message_create_request_extra_fields_forbidden(
    forbidden_field: str, value: object
) -> None:
    """Server-derived author identity, tenant IDs, timestamps and attachments are forbidden."""
    payload = {
        "content": "Message content",
        forbidden_field: value,
    }
    with pytest.raises(ValidationError) as exc_info:
        TicketMessageCreateRequest.model_validate(payload)
    assert "Extra inputs are not permitted" in str(exc_info.value)


# ---------------------------------------------------------------------------
# Response Schemas Tests
# ---------------------------------------------------------------------------


def test_ticket_response_from_dict() -> None:
    """TicketResponse serializes cleanly from dictionary with all required fields."""
    ticket_id = uuid.uuid4()
    cust_id = uuid.uuid4()
    order_id = uuid.uuid4()
    agent_id = uuid.uuid4()
    now = datetime.now(UTC)
    deadline = now + timedelta(hours=3)

    data = {
        "id": ticket_id,
        "display_id": "TKT-1042",
        "customer_id": cust_id,
        "order_id": order_id,
        "assigned_agent_id": agent_id,
        "subject": "Torn collar on cashmere sweater",
        "status": "open",
        "priority": "high",
        "category": "damaged_item",
        "channel": "email",
        "sla_deadline": deadline,
        "sla_remaining_minutes": 180,
        "created_at": now,
        "updated_at": now,
    }

    resp = TicketResponse.model_validate(data)
    assert resp.id == ticket_id
    assert resp.display_id == "TKT-1042"
    assert resp.customer_id == cust_id
    assert resp.order_id == order_id
    assert resp.assigned_agent_id == agent_id
    assert resp.status == TicketStatus.OPEN
    assert resp.priority == TicketPriority.HIGH
    assert resp.category == TicketCategory.DAMAGED_ITEM
    assert resp.channel == CommunicationChannel.EMAIL
    assert resp.sla_remaining_minutes == 180


def test_ticket_response_from_orm_model() -> None:
    """TicketResponse serializes cleanly from SQLAlchemy Ticket ORM model including derived sla_remaining_minutes."""
    ws_id = uuid.uuid4()
    cust_id = uuid.uuid4()
    now = datetime.now(UTC)
    deadline = now + timedelta(minutes=120)

    ticket = Ticket(
        workspace_id=ws_id,
        customer_id=cust_id,
        display_id="TKT-ORM-1",
        subject="ORM Model serialization test",
        category=TicketCategory.PRODUCT_INQUIRY,
        priority=TicketPriority.NORMAL,
        channel=CommunicationChannel.WEB,
        sla_deadline=deadline,
    )
    # Simulate DB populated timestamps
    ticket.created_at = now
    ticket.updated_at = now

    resp = TicketResponse.model_validate(ticket)
    assert resp.id == ticket.id
    assert resp.display_id == "TKT-ORM-1"
    assert resp.customer_id == cust_id
    assert resp.status == TicketStatus.OPEN
    assert resp.priority == TicketPriority.NORMAL
    assert resp.category == TicketCategory.PRODUCT_INQUIRY
    assert resp.channel == CommunicationChannel.WEB
    assert 118 <= resp.sla_remaining_minutes <= 120

    # Ensure sensitive/internal fields are NOT in serialized dump
    dump = resp.model_dump()
    assert "deleted_at" not in dump
    assert "workspace_id" not in dump
    assert "sentiment_score" not in dump
    assert "csat_rating" not in dump


def test_ticket_detail_response_with_messages() -> None:
    """TicketDetailResponse serializes ticket details along with conversation messages."""
    ticket_id = uuid.uuid4()
    msg_id = uuid.uuid4()
    now = datetime.now(UTC)

    msg_data = {
        "id": msg_id,
        "ticket_id": ticket_id,
        "author_type": "customer",
        "author_name": "Emily Watson",
        "author_avatar": "EW",
        "visibility": "public",
        "content": "Collar has a 2-inch tear.",
        "created_at": now,
    }

    ticket_data = {
        "id": ticket_id,
        "display_id": "TKT-1042",
        "customer_id": uuid.uuid4(),
        "order_id": None,
        "assigned_agent_id": None,
        "subject": "Torn collar on cashmere sweater",
        "status": "open",
        "priority": "normal",
        "category": "damaged_item",
        "channel": "email",
        "sla_deadline": now + timedelta(hours=2),
        "sla_remaining_minutes": 120,
        "created_at": now,
        "updated_at": now,
        "messages": [msg_data],
    }

    detail = TicketDetailResponse.model_validate(ticket_data)
    assert detail.id == ticket_id
    assert len(detail.messages) == 1
    msg = detail.messages[0]
    assert msg.id == msg_id
    assert msg.author_type == MessageAuthorType.CUSTOMER
    assert msg.author_name == "Emily Watson"
    assert msg.author_avatar == "EW"
    assert msg.visibility == MessageVisibility.PUBLIC
    assert msg.content == "Collar has a 2-inch tear."


def test_ticket_message_response_from_orm_model() -> None:
    """TicketMessageResponse serializes from SQLAlchemy TicketMessage model without exposing internal fields."""
    ws_id = uuid.uuid4()
    t_id = uuid.uuid4()
    user_id = uuid.uuid4()
    now = datetime.now(UTC)

    msg = TicketMessage(
        workspace_id=ws_id,
        ticket_id=t_id,
        author_type=MessageAuthorType.AGENT,
        author_user_id=user_id,
        author_name="Alex Rivera",
        author_avatar="AR",
        visibility=MessageVisibility.INTERNAL,
        content="Internal notes on order check.",
    )
    msg.created_at = now

    resp = TicketMessageResponse.model_validate(msg)
    assert resp.id == msg.id
    assert resp.ticket_id == t_id
    assert resp.author_type == MessageAuthorType.AGENT
    assert resp.author_name == "Alex Rivera"
    assert resp.author_avatar == "AR"
    assert resp.visibility == MessageVisibility.INTERNAL
    assert resp.content == "Internal notes on order check."

    # Excluded fields
    dump = resp.model_dump()
    assert "workspace_id" not in dump
    assert "author_user_id" not in dump
    assert "author_customer_id" not in dump
    assert "updated_at" not in dump


def test_ticket_list_response_pagination_bounds() -> None:
    """TicketListResponse enforces valid total, limit (1..100) and offset (>=0)."""
    now = datetime.now(UTC)
    sample_ticket = TicketResponse(
        id=uuid.uuid4(),
        display_id="TKT-1001",
        customer_id=uuid.uuid4(),
        subject="Item",
        status=TicketStatus.OPEN,
        priority=TicketPriority.NORMAL,
        category=TicketCategory.PRODUCT_INQUIRY,
        channel=CommunicationChannel.EMAIL,
        sla_deadline=now,
        sla_remaining_minutes=60,
        created_at=now,
        updated_at=now,
    )

    valid_list = TicketListResponse(
        items=[sample_ticket],
        total=1,
        limit=20,
        offset=0,
    )
    assert valid_list.total == 1
    assert valid_list.limit == 20
    assert valid_list.offset == 0
    assert len(valid_list.items) == 1

    # Invalid limit < 1
    with pytest.raises(ValidationError):
        TicketListResponse(items=[], total=0, limit=0, offset=0)

    # Invalid limit > 100
    with pytest.raises(ValidationError):
        TicketListResponse(items=[], total=0, limit=101, offset=0)

    # Invalid total < 0
    with pytest.raises(ValidationError):
        TicketListResponse(items=[], total=-1, limit=10, offset=0)

    # Invalid offset < 0
    with pytest.raises(ValidationError):
        TicketListResponse(items=[], total=0, limit=10, offset=-1)


def test_ticket_message_list_response_pagination_bounds() -> None:
    """TicketMessageListResponse enforces valid total, limit (1..100) and offset (>=0)."""
    now = datetime.now(UTC)
    sample_msg = TicketMessageResponse(
        id=uuid.uuid4(),
        ticket_id=uuid.uuid4(),
        author_type=MessageAuthorType.SYSTEM,
        author_name="System",
        visibility=MessageVisibility.PUBLIC,
        content="Automated confirmation",
        created_at=now,
    )

    valid_list = TicketMessageListResponse(
        items=[sample_msg],
        total=1,
        limit=50,
        offset=10,
    )
    assert valid_list.total == 1
    assert valid_list.limit == 50
    assert valid_list.offset == 10

    # Limit bounds
    with pytest.raises(ValidationError):
        TicketMessageListResponse(items=[], total=0, limit=0, offset=0)

    with pytest.raises(ValidationError):
        TicketMessageListResponse(items=[], total=0, limit=101, offset=0)


# ---------------------------------------------------------------------------
# Enhanced Contextual Summary Schemas Tests
# ---------------------------------------------------------------------------


def test_ticket_summary_schemas_direct() -> None:
    """Validate contextual summary sub-schemas directly."""
    cust_id = uuid.uuid4()
    cust_summary = TicketCustomerSummary(
        id=cust_id,
        full_name="Alex Taylor",
        email="customer@example.com",
        phone="+15551234567",
    )
    assert cust_summary.id == cust_id
    assert cust_summary.email == "customer@example.com"
    assert cust_summary.full_name == "Alex Taylor"
    assert cust_summary.phone == "+15551234567"

    item_id = uuid.uuid4()
    item_summary = TicketOrderItemSummary(
        id=item_id,
        sku="KB-MECH-PRO",
        title="Mechanical Pro Keyboard",
        quantity=2,
        unit_price_minor=12999,
        return_eligible=True,
    )
    assert item_summary.sku == "KB-MECH-PRO"
    assert item_summary.quantity == 2
    assert item_summary.unit_price_minor == 12999

    order_id = uuid.uuid4()
    now = datetime.now(UTC)
    order_summary = TicketOrderSummary(
        id=order_id,
        order_number="ORD-2026-9901",
        status="shipped",
        order_date=now,
        currency="USD",
        total_minor=25998,
        tracking_number="TRK-987654321",
        carrier="FedEx",
        items=[item_summary],
    )
    assert order_summary.order_number == "ORD-2026-9901"
    assert order_summary.status == "shipped"
    assert len(order_summary.items) == 1
    assert order_summary.items[0].sku == "KB-MECH-PRO"

    agent_id = uuid.uuid4()
    agent_summary = TicketAgentSummary(
        id=agent_id,
        full_name="Agent Sarah",
        email="agent@supportflow.ai",
    )
    assert agent_summary.id == agent_id
    assert agent_summary.full_name == "Agent Sarah"
    assert agent_summary.email == "agent@supportflow.ai"


def test_ticket_response_with_summaries_from_dict() -> None:
    """TicketResponse and TicketDetailResponse correctly serialize contextual summaries from dict."""
    now = datetime.now(UTC)
    ticket_id = uuid.uuid4()
    cust_id = uuid.uuid4()
    order_id = uuid.uuid4()
    agent_id = uuid.uuid4()

    payload = {
        "id": ticket_id,
        "display_id": "TKT-1050",
        "customer_id": cust_id,
        "order_id": order_id,
        "assigned_user_id": agent_id,
        "subject": "Exchange request for damaged item",
        "status": TicketStatus.OPEN,
        "priority": TicketPriority.HIGH,
        "category": TicketCategory.DAMAGED_ITEM,
        "channel": CommunicationChannel.EMAIL,
        "sla_deadline": now,
        "sla_remaining_minutes": 120,
        "created_at": now,
        "updated_at": now,
        "customer": {
            "id": cust_id,
            "full_name": "Jordan Lee",
            "email": "customer@example.com",
            "phone": "+15559876543",
        },
        "order": {
            "id": order_id,
            "order_number": "ORD-2026-5544",
            "status": "delivered",
            "order_date": now,
            "currency": "USD",
            "total_minor": 8950,
            "tracking_number": "TRK-5544",
            "carrier": "UPS",
            "items": [
                {
                    "id": uuid.uuid4(),
                    "sku": "TEE-BLK-M",
                    "title": "Premium Cotton Tee - Black M",
                    "quantity": 1,
                    "unit_price_minor": 8950,
                    "return_eligible": True,
                }
            ],
        },
        "assigned_agent": {
            "id": agent_id,
            "full_name": "Marcus Support",
            "email": "marcus@supportflow.ai",
        },
    }

    resp = TicketResponse.model_validate(payload)
    assert resp.customer is not None
    assert resp.customer.full_name == "Jordan Lee"
    assert resp.order is not None
    assert resp.order.order_number == "ORD-2026-5544"
    assert len(resp.order.items) == 1
    assert resp.assigned_agent is not None
    assert resp.assigned_agent.full_name == "Marcus Support"

    # Detail response inherits the same summaries
    detail_payload = {**payload, "messages": []}
    detail_resp = TicketDetailResponse.model_validate(detail_payload)
    assert detail_resp.customer is not None
    assert detail_resp.customer.email == "customer@example.com"
    assert detail_resp.order is not None
    assert detail_resp.assigned_agent is not None


def test_ticket_response_unloaded_relationships_fall_back_to_none() -> None:
    """Unloaded SQLAlchemy relationships safely serialize as None."""
    now = datetime.now(UTC)

    # Use an actual SQLAlchemy ORM instance, not MagicMock.
    ticket = Ticket(
        workspace_id=uuid.uuid4(),
        customer_id=uuid.uuid4(),
        order_id=None,
        assigned_agent_id=None,
        display_id="TKT-2001",
        subject="Unloaded test ticket",
        status=TicketStatus.OPEN,
        priority=TicketPriority.NORMAL,
        category=TicketCategory.PRODUCT_INQUIRY,
        channel=CommunicationChannel.EMAIL,
        sla_deadline=now,
    )

    # Set required response fields explicitly.
    ticket.id = uuid.uuid4()
    ticket.created_at = now
    ticket.updated_at = now

    # Do not access or assign customer/order/assigned_agent.
    # They must remain unloaded.
    resp = TicketResponse.model_validate(
        ticket,
        from_attributes=True,
    )

    assert resp.customer is None
    assert resp.order is None
    assert resp.assigned_agent is None
