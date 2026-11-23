"""SupportFlow Ticket, TicketMessage, and TicketAttachment Domain Models."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from enum import StrEnum
from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from app.db.base import Base
from app.db.mixins import SoftDeleteMixin, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.customer import Customer
    from app.models.order import Order
    from app.models.user import User
    from app.models.workspace import Workspace

MAX_DISPLAY_ID_LENGTH = 32
MAX_SUBJECT_LENGTH = 255
MAX_STATUS_LENGTH = 32
MAX_PRIORITY_LENGTH = 32
MAX_CATEGORY_LENGTH = 64
MAX_CHANNEL_LENGTH = 32

MAX_AUTHOR_TYPE_LENGTH = 32
MAX_VISIBILITY_LENGTH = 32
MAX_AUTHOR_NAME_LENGTH = 255
MAX_AUTHOR_AVATAR_LENGTH = 32

MAX_ATTACHMENT_NAME_LENGTH = 255
MAX_MIME_TYPE_LENGTH = 127
MAX_STORAGE_KEY_LENGTH = 512


class TicketStatus(StrEnum):
    """Allowed ticket workflow lifecycle statuses."""

    OPEN = "open"
    PENDING = "pending"
    RESOLVED = "resolved"
    CLOSED = "closed"


class TicketPriority(StrEnum):
    """Allowed ticket urgency priorities."""

    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"
    URGENT = "urgent"


class TicketCategory(StrEnum):
    """E-commerce customer support categories."""

    DAMAGED_ITEM = "damaged_item"
    DELIVERY_DELAY = "delivery_delay"
    RETURN_REFUND = "return_refund"
    ORDER_CANCELLATION = "order_cancellation"
    PRODUCT_INQUIRY = "product_inquiry"
    BILLING_ISSUE = "billing_issue"
    WARRANTY_CLAIM = "warranty_claim"


class CommunicationChannel(StrEnum):
    """Supported customer interaction intake channels."""

    EMAIL = "email"
    CHAT = "chat"
    WEB = "web"
    PHONE = "phone"


class MessageAuthorType(StrEnum):
    """Author type classification for ticket messages."""

    CUSTOMER = "customer"
    AGENT = "agent"
    SYSTEM = "system"


class MessageVisibility(StrEnum):
    """Visibility scope for ticket messages."""

    PUBLIC = "public"
    INTERNAL = "internal"


class Ticket(UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, Base):
    """Customer support ticket domain model within a tenant workspace.

    Maintains support inquiry records and SLA tracking. Tickets are soft-deleted,
    preserving full conversation history for compliance and auditing.
    Enforces multi-tenant isolation via composite foreign keys to Customer and Order.
    """

    __tablename__ = "tickets"

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    )
    customer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )
    order_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
        default=None,
    )
    assigned_agent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        default=None,
    )
    display_id: Mapped[str] = mapped_column(
        String(MAX_DISPLAY_ID_LENGTH),
        nullable=False,
    )
    subject: Mapped[str] = mapped_column(
        String(MAX_SUBJECT_LENGTH),
        nullable=False,
    )
    status: Mapped[str] = mapped_column(
        String(MAX_STATUS_LENGTH),
        nullable=False,
        default=TicketStatus.OPEN,
    )
    priority: Mapped[str] = mapped_column(
        String(MAX_PRIORITY_LENGTH),
        nullable=False,
        default=TicketPriority.NORMAL,
    )
    category: Mapped[str] = mapped_column(
        String(MAX_CATEGORY_LENGTH),
        nullable=False,
    )
    channel: Mapped[str] = mapped_column(
        String(MAX_CHANNEL_LENGTH),
        nullable=False,
        default=CommunicationChannel.EMAIL,
    )
    sla_deadline: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )

    __table_args__ = (
        UniqueConstraint(
            "workspace_id",
            "display_id",
            name="uq_tickets_workspace_id_display_id",
        ),
        UniqueConstraint(
            "workspace_id",
            "id",
            name="uq_tickets_workspace_id_id",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "customer_id"],
            ["customers.workspace_id", "customers.id"],
            name="fk_tickets_workspace_id_customer_id_customers",
            ondelete="NO ACTION",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "customer_id", "order_id"],
            ["orders.workspace_id", "orders.customer_id", "orders.id"],
            name="fk_tickets_workspace_id_customer_id_order_id_orders",
            ondelete="NO ACTION",
        ),
        Index("ix_tickets_workspace_id", "workspace_id"),
        Index("ix_tickets_workspace_id_status", "workspace_id", "status"),
        Index("ix_tickets_workspace_id_priority", "workspace_id", "priority"),
        Index(
            "ix_tickets_workspace_id_assigned_agent_id",
            "workspace_id",
            "assigned_agent_id",
        ),
        Index("ix_tickets_workspace_id_created_at", "workspace_id", "created_at"),
        Index("ix_tickets_customer_id", "customer_id"),
        Index("ix_tickets_order_id", "order_id"),
        CheckConstraint(
            "length(trim(display_id)) > 0",
            name="display_id_not_empty",
        ),
        CheckConstraint(
            "length(trim(subject)) > 0",
            name="subject_not_empty",
        ),
        CheckConstraint(
            "status IN ('open', 'pending', 'resolved', 'closed')",
            name="status_valid",
        ),
        CheckConstraint(
            "priority IN ('low', 'normal', 'high', 'urgent')",
            name="priority_valid",
        ),
        CheckConstraint(
            "category IN ('damaged_item', 'delivery_delay', 'return_refund', 'order_cancellation', 'product_inquiry', 'billing_issue', 'warranty_claim')",
            name="category_valid",
        ),
        CheckConstraint(
            "channel IN ('email', 'chat', 'web', 'phone')",
            name="channel_valid",
        ),
    )

    # Relationships
    workspace: Mapped[Workspace] = relationship(
        "Workspace",
        back_populates="tickets",
        foreign_keys=[workspace_id],
        overlaps="customer,tickets,order",
        lazy="raise",
    )
    customer: Mapped[Customer] = relationship(
        "Customer",
        back_populates="tickets",
        foreign_keys=[workspace_id, customer_id],
        overlaps="workspace,tickets,order",
        lazy="raise",
    )
    order: Mapped[Order | None] = relationship(
        "Order",
        back_populates="tickets",
        foreign_keys=[workspace_id, customer_id, order_id],
        overlaps="workspace,customer,tickets",
        lazy="raise",
    )
    assigned_agent: Mapped[User | None] = relationship(
        "User",
        foreign_keys=[assigned_agent_id],
        back_populates="assigned_tickets",
        lazy="raise",
    )
    messages: Mapped[list[TicketMessage]] = relationship(
        "TicketMessage",
        back_populates="ticket",
        foreign_keys="[TicketMessage.workspace_id, TicketMessage.ticket_id]",
        cascade="all, delete-orphan",
        passive_deletes=True,
        lazy="raise",
    )

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("status", TicketStatus.OPEN)
        kwargs.setdefault("priority", TicketPriority.NORMAL)
        kwargs.setdefault("channel", CommunicationChannel.EMAIL)
        super().__init__(*args, **kwargs)

    @validates("display_id")
    def validate_display_id(self, key: str, value: str) -> str:
        """Validate display_id is non-empty and bounded."""
        if not isinstance(value, str):
            raise TypeError("Display ID must be a string")
        normalized = value.strip()
        if not normalized:
            raise ValueError("Display ID cannot be empty or whitespace-only")
        if len(normalized) > MAX_DISPLAY_ID_LENGTH:
            raise ValueError(
                f"Display ID exceeds {MAX_DISPLAY_ID_LENGTH} characters: {len(normalized)}"
            )
        return normalized

    @validates("subject")
    def validate_subject(self, key: str, value: str) -> str:
        """Validate subject is non-empty and bounded."""
        if not isinstance(value, str):
            raise TypeError("Subject must be a string")
        normalized = value.strip()
        if not normalized:
            raise ValueError("Subject cannot be empty or whitespace-only")
        if len(normalized) > MAX_SUBJECT_LENGTH:
            raise ValueError(
                f"Subject exceeds {MAX_SUBJECT_LENGTH} characters: {len(normalized)}"
            )
        return normalized

    @validates("status")
    def validate_status(self, key: str, value: str | TicketStatus) -> str:
        """Validate status against TicketStatus."""
        if value is None:
            raise ValueError("Ticket status cannot be empty")
        val = (
            value.value
            if isinstance(value, TicketStatus)
            else str(value).strip().lower()
        )
        allowed = {s.value for s in TicketStatus}
        if val not in allowed:
            raise ValueError(
                f"Invalid ticket status: '{val}'. Allowed statuses: {', '.join(sorted(allowed))}"
            )
        return val

    @validates("priority")
    def validate_priority(self, key: str, value: str | TicketPriority) -> str:
        """Validate priority against TicketPriority."""
        if value is None:
            raise ValueError("Ticket priority cannot be empty")
        val = (
            value.value
            if isinstance(value, TicketPriority)
            else str(value).strip().lower()
        )
        allowed = {p.value for p in TicketPriority}
        if val not in allowed:
            raise ValueError(
                f"Invalid ticket priority: '{val}'. Allowed priorities: {', '.join(sorted(allowed))}"
            )
        return val

    @validates("category")
    def validate_category(self, key: str, value: str | TicketCategory) -> str:
        """Validate category against TicketCategory."""
        if value is None:
            raise ValueError("Ticket category cannot be empty")
        val = (
            value.value
            if isinstance(value, TicketCategory)
            else str(value).strip().lower()
        )
        allowed = {c.value for c in TicketCategory}
        if val not in allowed:
            raise ValueError(
                f"Invalid ticket category: '{val}'. Allowed categories: {', '.join(sorted(allowed))}"
            )
        return val

    @validates("channel")
    def validate_channel(self, key: str, value: str | CommunicationChannel) -> str:
        """Validate channel against CommunicationChannel."""
        if value is None:
            raise ValueError("Communication channel cannot be empty")
        val = (
            value.value
            if isinstance(value, CommunicationChannel)
            else str(value).strip().lower()
        )
        allowed = {ch.value for ch in CommunicationChannel}
        if val not in allowed:
            raise ValueError(
                f"Invalid communication channel: '{val}'. Allowed channels: {', '.join(sorted(allowed))}"
            )
        return val

    @validates("sla_deadline")
    def validate_sla_deadline(self, key: str, value: datetime) -> datetime:
        """Ensure sla_deadline is a timezone-aware datetime."""
        if not isinstance(value, datetime):
            raise TypeError("sla_deadline must be a datetime object")
        if value.tzinfo is None or value.tzinfo.utcoffset(value) is None:
            raise ValueError("sla_deadline must be a timezone-aware datetime")
        return value

    @property
    def sla_remaining_minutes(self) -> int:
        """Derive remaining SLA time in minutes from sla_deadline and current UTC time."""
        if self.sla_deadline is None:
            return 0
        now = datetime.now(UTC)
        deadline = self.sla_deadline
        if deadline.tzinfo is None:
            deadline = deadline.replace(tzinfo=UTC)
        diff = deadline - now
        return int(diff.total_seconds() // 60)

    def __repr__(self) -> str:
        return (
            f"<Ticket id={self.id} workspace_id={self.workspace_id} "
            f"display_id={self.display_id!r} status={self.status!r}>"
        )


class TicketMessage(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Conversation message within a support ticket.

    Retained permanently as part of audit and support history (no soft-delete).
    Enforces author identity semantics via database check constraint and Python validation.
    """

    __tablename__ = "ticket_messages"

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    )
    ticket_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )
    author_type: Mapped[str] = mapped_column(
        String(MAX_AUTHOR_TYPE_LENGTH),
        nullable=False,
    )
    visibility: Mapped[str] = mapped_column(
        String(MAX_VISIBILITY_LENGTH),
        nullable=False,
        default=MessageVisibility.PUBLIC,
    )
    author_name: Mapped[str] = mapped_column(
        String(MAX_AUTHOR_NAME_LENGTH),
        nullable=False,
    )
    author_avatar: Mapped[str | None] = mapped_column(
        String(MAX_AUTHOR_AVATAR_LENGTH),
        nullable=True,
        default=None,
    )
    author_customer_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
        default=None,
    )
    author_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="NO ACTION"),
        nullable=True,
        default=None,
    )
    content: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    __table_args__ = (
        UniqueConstraint(
            "workspace_id",
            "id",
            name="uq_ticket_messages_workspace_id_id",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "ticket_id"],
            ["tickets.workspace_id", "tickets.id"],
            name="fk_ticket_messages_workspace_id_ticket_id_tickets",
            ondelete="NO ACTION",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "author_customer_id"],
            ["customers.workspace_id", "customers.id"],
            name="fk_ticket_messages_workspace_id_author_customer_id_customers",
            ondelete="NO ACTION",
        ),
        Index("ix_ticket_messages_workspace_id", "workspace_id"),
        Index("ix_ticket_messages_ticket_id", "ticket_id"),
        Index("ix_ticket_messages_ticket_id_created_at", "ticket_id", "created_at"),
        Index("ix_ticket_messages_author_customer_id", "author_customer_id"),
        Index("ix_ticket_messages_author_user_id", "author_user_id"),
        CheckConstraint(
            "author_type IN ('customer', 'agent', 'system')",
            name="author_type_valid",
        ),
        CheckConstraint(
            "visibility IN ('public', 'internal')",
            name="visibility_valid",
        ),
        CheckConstraint(
            "length(trim(author_name)) > 0",
            name="author_name_not_empty",
        ),
        CheckConstraint(
            "author_avatar IS NULL OR length(trim(author_avatar)) > 0",
            name="author_avatar_not_empty",
        ),
        CheckConstraint(
            "length(trim(content)) > 0",
            name="content_not_empty",
        ),
        CheckConstraint(
            "(author_type = 'customer' AND author_customer_id IS NOT NULL AND author_user_id IS NULL) OR "
            "(author_type = 'agent' AND author_user_id IS NOT NULL AND author_customer_id IS NULL) OR "
            "(author_type = 'system' AND author_customer_id IS NULL AND author_user_id IS NULL)",
            name="author_identity_valid",
        ),
    )

    # Relationships
    ticket: Mapped[Ticket] = relationship(
        "Ticket",
        back_populates="messages",
        foreign_keys=[workspace_id, ticket_id],
        overlaps="workspace,ticket",
        lazy="raise",
    )
    workspace: Mapped[Workspace] = relationship(
        "Workspace",
        foreign_keys=[workspace_id],
        overlaps="ticket,messages",
        lazy="raise",
    )
    author_customer: Mapped[Customer | None] = relationship(
        "Customer",
        foreign_keys=[workspace_id, author_customer_id],
        overlaps="workspace,customer,messages,ticket",
        lazy="raise",
    )
    author_user: Mapped[User | None] = relationship(
        "User",
        foreign_keys=[author_user_id],
        back_populates="authored_ticket_messages",
        lazy="raise",
    )
    attachments: Mapped[list[TicketAttachment]] = relationship(
        "TicketAttachment",
        back_populates="message",
        foreign_keys="[TicketAttachment.workspace_id, TicketAttachment.ticket_message_id]",
        cascade="all, delete-orphan",
        passive_deletes=True,
        lazy="raise",
    )

    def __init__(self, *args, **kwargs):
        if "body" in kwargs and "content" not in kwargs:
            kwargs["content"] = kwargs.pop("body")
        kwargs.setdefault("visibility", MessageVisibility.PUBLIC)
        super().__init__(*args, **kwargs)
        self._validate_author_identity()

    @property
    def body(self) -> str:
        """Convenience alias for message content."""
        return self.content

    @body.setter
    def body(self, value: str) -> None:
        self.content = value

    def _validate_author_identity(self) -> None:
        """Validate author identity combinations in memory."""
        if hasattr(self, "author_type"):
            if self.author_type == MessageAuthorType.CUSTOMER:
                if self.author_customer_id is None or self.author_user_id is not None:
                    raise ValueError(
                        "Customer message must have author_customer_id and no author_user_id"
                    )
            elif self.author_type == MessageAuthorType.AGENT:
                if self.author_user_id is None or self.author_customer_id is not None:
                    raise ValueError(
                        "Agent message must have author_user_id and no author_customer_id"
                    )
            elif self.author_type == MessageAuthorType.SYSTEM and (
                self.author_customer_id is not None or self.author_user_id is not None
            ):
                raise ValueError(
                    "System message must not have author_customer_id or author_user_id"
                )

    @validates("author_type")
    def validate_author_type(self, key: str, value: str | MessageAuthorType) -> str:
        """Validate author_type against MessageAuthorType."""
        if value is None:
            raise ValueError("Message author type cannot be empty")
        val = (
            value.value
            if isinstance(value, MessageAuthorType)
            else str(value).strip().lower()
        )
        allowed = {a.value for a in MessageAuthorType}
        if val not in allowed:
            raise ValueError(
                f"Invalid author type: '{val}'. Allowed author types: {', '.join(sorted(allowed))}"
            )
        return val

    @validates("visibility")
    def validate_visibility(self, key: str, value: str | MessageVisibility) -> str:
        """Validate visibility against MessageVisibility."""
        if value is None:
            raise ValueError("Message visibility cannot be empty")
        val = (
            value.value
            if isinstance(value, MessageVisibility)
            else str(value).strip().lower()
        )
        allowed = {v.value for v in MessageVisibility}
        if val not in allowed:
            raise ValueError(
                f"Invalid visibility: '{val}'. Allowed visibilities: {', '.join(sorted(allowed))}"
            )
        return val

    @validates("author_name")
    def validate_author_name(self, key: str, value: str) -> str:
        """Validate author_name is non-empty and bounded."""
        if not isinstance(value, str):
            raise TypeError("Author name must be a string")
        normalized = value.strip()
        if not normalized:
            raise ValueError("Author name cannot be empty or whitespace-only")
        if len(normalized) > MAX_AUTHOR_NAME_LENGTH:
            raise ValueError(
                f"Author name exceeds {MAX_AUTHOR_NAME_LENGTH} characters: {len(normalized)}"
            )
        return normalized

    @validates("author_avatar")
    def validate_author_avatar(self, key: str, value: str | None) -> str | None:
        """Validate optional author_avatar."""
        if value is None:
            return None
        if not isinstance(value, str):
            raise TypeError("Author avatar must be a string")
        normalized = value.strip()
        if not normalized:
            return None
        if len(normalized) > MAX_AUTHOR_AVATAR_LENGTH:
            raise ValueError(
                f"Author avatar exceeds {MAX_AUTHOR_AVATAR_LENGTH} characters: {len(normalized)}"
            )
        return normalized

    @validates("content")
    def validate_content(self, key: str, value: str) -> str:
        """Validate message content is non-empty."""
        if not isinstance(value, str):
            raise TypeError("Content must be a string")
        normalized = value.strip()
        if not normalized:
            raise ValueError("Content cannot be empty or whitespace-only")
        return normalized

    def __repr__(self) -> str:
        return (
            f"<TicketMessage id={self.id} ticket_id={self.ticket_id} "
            f"author_type={self.author_type!r} visibility={self.visibility!r}>"
        )


class TicketAttachment(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """File attachment associated with a ticket message."""

    __tablename__ = "ticket_attachments"

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    )
    ticket_message_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(
        String(MAX_ATTACHMENT_NAME_LENGTH),
        nullable=False,
    )
    mime_type: Mapped[str] = mapped_column(
        String(MAX_MIME_TYPE_LENGTH),
        nullable=False,
    )
    storage_key: Mapped[str] = mapped_column(
        String(MAX_STORAGE_KEY_LENGTH),
        nullable=False,
    )
    size_bytes: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
    )

    __table_args__ = (
        UniqueConstraint(
            "storage_key",
            name="uq_ticket_attachments_storage_key",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "ticket_message_id"],
            ["ticket_messages.workspace_id", "ticket_messages.id"],
            name="fk_ticket_attachments_message_id_ticket_messages",
            ondelete="CASCADE",
        ),
        Index("ix_ticket_attachments_workspace_id", "workspace_id"),
        Index("ix_ticket_attachments_ticket_message_id", "ticket_message_id"),
        CheckConstraint(
            "length(trim(name)) > 0",
            name="name_not_empty",
        ),
        CheckConstraint(
            "length(trim(mime_type)) > 0",
            name="mime_type_not_empty",
        ),
        CheckConstraint(
            "length(trim(storage_key)) > 0",
            name="storage_key_not_empty",
        ),
        CheckConstraint(
            "size_bytes > 0",
            name="size_bytes_positive",
        ),
    )

    # Relationships
    message: Mapped[TicketMessage] = relationship(
        "TicketMessage",
        back_populates="attachments",
        foreign_keys=[workspace_id, ticket_message_id],
        overlaps="workspace,message",
        lazy="raise",
    )
    workspace: Mapped[Workspace] = relationship(
        "Workspace",
        foreign_keys=[workspace_id],
        overlaps="message,attachments",
        lazy="raise",
    )

    def __init__(self, *args, **kwargs):
        if "mimeType" in kwargs and "mime_type" not in kwargs:
            kwargs["mime_type"] = kwargs.pop("mimeType")
        if "sizeBytes" in kwargs and "size_bytes" not in kwargs:
            kwargs["size_bytes"] = kwargs.pop("sizeBytes")
        super().__init__(*args, **kwargs)

    @property
    def mimeType(self) -> str:
        """Frontend camelCase alias for mime_type."""
        return self.mime_type

    @property
    def sizeBytes(self) -> int:
        """Frontend camelCase alias for size_bytes."""
        return self.size_bytes

    @validates("name")
    def validate_name(self, key: str, value: str) -> str:
        """Validate attachment name is non-empty and bounded."""
        if not isinstance(value, str):
            raise TypeError("Attachment name must be a string")
        normalized = value.strip()
        if not normalized:
            raise ValueError("Attachment name cannot be empty or whitespace-only")
        if len(normalized) > MAX_ATTACHMENT_NAME_LENGTH:
            raise ValueError(
                f"Attachment name exceeds {MAX_ATTACHMENT_NAME_LENGTH} characters: {len(normalized)}"
            )
        return normalized

    @validates("mime_type")
    def validate_mime_type(self, key: str, value: str) -> str:
        """Validate mime_type is non-empty and bounded."""
        if not isinstance(value, str):
            raise TypeError("MIME type must be a string")
        normalized = value.strip()
        if not normalized:
            raise ValueError("MIME type cannot be empty or whitespace-only")
        if len(normalized) > MAX_MIME_TYPE_LENGTH:
            raise ValueError(
                f"MIME type exceeds {MAX_MIME_TYPE_LENGTH} characters: {len(normalized)}"
            )
        return normalized

    @validates("storage_key")
    def validate_storage_key(self, key: str, value: str) -> str:
        """Validate storage_key is non-empty and bounded."""
        if not isinstance(value, str):
            raise TypeError("Storage key must be a string")
        normalized = value.strip()
        if not normalized:
            raise ValueError("Storage key cannot be empty or whitespace-only")
        if len(normalized) > MAX_STORAGE_KEY_LENGTH:
            raise ValueError(
                f"Storage key exceeds {MAX_STORAGE_KEY_LENGTH} characters: {len(normalized)}"
            )
        return normalized

    @validates("size_bytes")
    def validate_size_bytes(self, key: str, value: int) -> int:
        """Validate size_bytes is a positive integer."""
        if not isinstance(value, int) or isinstance(value, bool):
            raise TypeError("Size bytes must be an integer")
        if value <= 0:
            raise ValueError(f"Size bytes must be greater than zero: {value}")
        return value

    def __repr__(self) -> str:
        return (
            f"<TicketAttachment id={self.id} ticket_message_id={self.ticket_message_id} "
            f"name={self.name!r} size_bytes={self.size_bytes}>"
        )
