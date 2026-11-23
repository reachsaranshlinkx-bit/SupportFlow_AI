"""SupportFlow Customer Domain Model."""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from app.db.base import Base
from app.db.mixins import SoftDeleteMixin, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.order import Order
    from app.models.ticket import Ticket
    from app.models.workspace import Workspace

MAX_NAME_LENGTH = 255
MAX_EMAIL_LENGTH = 255
MAX_PHONE_LENGTH = 32
MAX_TIER_LENGTH = 32
CURRENCY_CODE_LENGTH = 3
DEFAULT_CURRENCY = "USD"
EMAIL_REGEX = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
CURRENCY_REGEX = re.compile(r"^[A-Z]{3}$")


class CustomerTier(StrEnum):
    """Allowed customer tiers."""

    STANDARD = "standard"
    VIP = "vip"
    WHOLESALE = "wholesale"


class Customer(UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, Base):
    """Customer identity and profile model belonging to a workspace.

    Represents an e-commerce customer within a tenant workspace.
    Enforces tenant workspace isolation, email normalization, metrics validation,
    and PostgreSQL partial index uniqueness for non-deleted customers.
    """

    __tablename__ = "customers"

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    )
    full_name: Mapped[str] = mapped_column(
        String(MAX_NAME_LENGTH),
        nullable=False,
    )
    email: Mapped[str] = mapped_column(
        String(MAX_EMAIL_LENGTH),
        nullable=False,
    )
    phone: Mapped[str | None] = mapped_column(
        String(MAX_PHONE_LENGTH),
        nullable=True,
        default=None,
    )
    tier: Mapped[str] = mapped_column(
        String(MAX_TIER_LENGTH),
        nullable=False,
        default=CustomerTier.STANDARD,
    )
    lifetime_orders: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    lifetime_spend_minor: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    currency: Mapped[str] = mapped_column(
        String(CURRENCY_CODE_LENGTH),
        nullable=False,
        default=DEFAULT_CURRENCY,
        server_default=text("'USD'"),
    )
    member_since: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        default=None,
    )
    notes: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        default=None,
    )

    __table_args__ = (
        UniqueConstraint(
            "workspace_id",
            "id",
            name="uq_customers_workspace_id_id",
        ),
        Index("ix_customers_workspace_id", "workspace_id"),
        Index(
            "uq_customers_workspace_id_lower_email",
            "workspace_id",
            func.lower(email),
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
        CheckConstraint(
            "length(trim(full_name)) > 0",
            name="full_name_not_empty",
        ),
        CheckConstraint(
            "length(trim(email)) > 0",
            name="email_not_empty",
        ),
        CheckConstraint(
            "tier IN ('standard', 'vip', 'wholesale')",
            name="tier_valid",
        ),
        CheckConstraint(
            "lifetime_orders >= 0",
            name="lifetime_orders_non_negative",
        ),
        CheckConstraint(
            "lifetime_spend_minor >= 0",
            name="lifetime_spend_minor_non_negative",
        ),
        CheckConstraint(
            "currency ~ '^[A-Z]{3}$'",
            name="currency_format",
        ),
    )

    # Relationships
    workspace: Mapped[Workspace] = relationship(
        "Workspace",
        back_populates="customers",
        lazy="raise",
    )
    orders: Mapped[list[Order]] = relationship(
        "Order",
        back_populates="customer",
        foreign_keys="[Order.workspace_id, Order.customer_id]",
        cascade="save-update, merge",
        passive_deletes="all",
        overlaps="workspace,orders",
        lazy="raise",
    )
    tickets: Mapped[list[Ticket]] = relationship(
        "Ticket",
        back_populates="customer",
        foreign_keys="[Ticket.workspace_id, Ticket.customer_id]",
        cascade="save-update, merge",
        passive_deletes="all",
        overlaps="workspace,tickets,order",
        lazy="raise",
    )

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("tier", CustomerTier.STANDARD)
        kwargs.setdefault("currency", DEFAULT_CURRENCY)
        kwargs.setdefault("lifetime_orders", 0)
        kwargs.setdefault("lifetime_spend_minor", 0)
        super().__init__(*args, **kwargs)

    @validates("full_name")
    def validate_full_name(self, key: str, value: str) -> str:
        """Normalize and validate customer full name."""
        if not isinstance(value, str):
            raise TypeError("Full name must be a string")
        normalized = value.strip()
        if not normalized:
            raise ValueError("Full name cannot be empty or whitespace-only")
        if len(normalized) > MAX_NAME_LENGTH:
            raise ValueError(
                f"Full name exceeds {MAX_NAME_LENGTH} characters: {len(normalized)}"
            )
        return normalized

    @validates("email")
    def validate_email(self, key: str, value: str) -> str:
        """Normalize and validate customer email address."""
        if not isinstance(value, str):
            raise TypeError("Email must be a string")
        normalized = value.strip().lower()
        if not normalized:
            raise ValueError("Email cannot be empty or whitespace-only")
        if len(normalized) > MAX_EMAIL_LENGTH:
            raise ValueError(
                f"Email exceeds {MAX_EMAIL_LENGTH} characters: {len(normalized)}"
            )
        if not EMAIL_REGEX.match(normalized):
            raise ValueError(f"Invalid email address format: '{normalized}'")
        return normalized

    @validates("phone")
    def validate_phone(self, key: str, value: str | None) -> str | None:
        """Normalize and validate customer phone number."""
        if value is None:
            return None
        if not isinstance(value, str):
            raise TypeError("Phone must be a string")
        normalized = value.strip()
        if not normalized:
            return None
        if len(normalized) > MAX_PHONE_LENGTH:
            raise ValueError(
                f"Phone exceeds {MAX_PHONE_LENGTH} characters: {len(normalized)}"
            )
        return normalized

    @validates("tier")
    def validate_tier(self, key: str, value: str | CustomerTier) -> str:
        """Validate customer tier against CustomerTier."""
        if value is None:
            raise ValueError("Customer tier cannot be empty")
        val = (
            value.value
            if isinstance(value, CustomerTier)
            else str(value).strip().lower()
        )
        allowed = {t.value for t in CustomerTier}
        if val not in allowed:
            raise ValueError(
                f"Invalid customer tier: '{val}'. Allowed tiers: {', '.join(sorted(allowed))}"
            )
        return val

    @validates("lifetime_orders")
    def validate_lifetime_orders(self, key: str, value: int) -> int:
        """Validate lifetime_orders is a non-negative integer."""
        if not isinstance(value, int) or isinstance(value, bool):
            raise TypeError("Lifetime orders must be an integer")
        if value < 0:
            raise ValueError(f"Lifetime orders cannot be negative: {value}")
        return value

    @validates("lifetime_spend_minor")
    def validate_lifetime_spend_minor(self, key: str, value: int) -> int:
        """Validate lifetime_spend_minor is a non-negative integer."""
        if not isinstance(value, int) or isinstance(value, bool):
            raise TypeError("Lifetime spend minor must be an integer")
        if value < 0:
            raise ValueError(f"Lifetime spend minor cannot be negative: {value}")
        return value

    @validates("currency")
    def validate_currency(self, key: str, value: str) -> str:
        """Normalize and validate currency code."""
        if not isinstance(value, str):
            raise TypeError("Currency must be a string")
        normalized = value.strip().upper()
        if not CURRENCY_REGEX.match(normalized):
            raise ValueError(
                f"Invalid currency code: '{value}'. Currency must be a 3-letter uppercase ISO code."
            )
        return normalized

    @validates("member_since")
    def validate_member_since(
        self, key: str, value: datetime | None
    ) -> datetime | None:
        """Ensure member_since is None or a timezone-aware datetime."""
        if value is None:
            return None
        if not isinstance(value, datetime):
            raise TypeError("member_since must be a datetime object")
        if value.tzinfo is None or value.tzinfo.utcoffset(value) is None:
            raise ValueError("member_since must be a timezone-aware datetime")
        return value

    @validates("notes")
    def validate_notes(self, key: str, value: str | None) -> str | None:
        """Validate customer notes."""
        if value is None:
            return None
        if not isinstance(value, str):
            raise TypeError("Notes must be a string")
        return value

    def __repr__(self) -> str:
        return (
            f"<Customer id={self.id} workspace_id={self.workspace_id} "
            f"email={self.email!r} tier={self.tier!r}>"
        )
