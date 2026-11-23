"""SupportFlow Order and OrderItem Domain Models."""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates
from sqlalchemy.sql import expression

from app.db.base import Base
from app.db.mixins import TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.customer import Customer
    from app.models.ticket import Ticket
    from app.models.workspace import Workspace

MAX_ORDER_NUMBER_LENGTH = 64
MAX_EXTERNAL_ORDER_ID_LENGTH = 128
MAX_TRACKING_NUMBER_LENGTH = 128
MAX_CARRIER_LENGTH = 32
MAX_STATUS_LENGTH = 32
CURRENCY_CODE_LENGTH = 3
DEFAULT_CURRENCY = "USD"

MAX_SKU_LENGTH = 128
MAX_TITLE_LENGTH = 255
MAX_VARIANT_LENGTH = 255
MAX_IMAGE_URL_LENGTH = 2048

MAX_ADDRESS_NAME_LENGTH = 255
MAX_ADDRESS_STREET_LENGTH = 255
MAX_ADDRESS_CITY_LENGTH = 128
MAX_ADDRESS_STATE_LENGTH = 128
MAX_ADDRESS_POSTAL_CODE_LENGTH = 32
MAX_ADDRESS_COUNTRY_LENGTH = 64

CURRENCY_REGEX = re.compile(r"^[A-Z]{3}$")


class OrderFulfillmentStatus(StrEnum):
    """Allowed order fulfillment lifecycle statuses."""

    UNFULFILLED = "unfulfilled"
    PROCESSING = "processing"
    SHIPPED = "shipped"
    DELIVERED = "delivered"
    RETURNED = "returned"
    CANCELLED = "cancelled"


class ShippingCarrier(StrEnum):
    """Supported shipping logistics carriers."""

    FEDEX = "fedex"
    UPS = "ups"
    USPS = "usps"
    DHL = "dhl"


class Order(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Customer purchase order domain model.

    Represents a commerce order placed by a customer within a tenant workspace.
    Maintains immutable historical audit records (orders are never soft-deleted).
    Enforces multi-tenant workspace isolation at the database level via a composite
    foreign key referencing Customer(workspace_id, id).
    """

    __tablename__ = "orders"

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    )
    customer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )
    order_number: Mapped[str] = mapped_column(
        String(MAX_ORDER_NUMBER_LENGTH),
        nullable=False,
    )
    external_order_id: Mapped[str | None] = mapped_column(
        String(MAX_EXTERNAL_ORDER_ID_LENGTH),
        nullable=True,
        default=None,
    )
    order_date: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    delivered_date: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        default=None,
    )
    status: Mapped[str] = mapped_column(
        String(MAX_STATUS_LENGTH),
        nullable=False,
        default=OrderFulfillmentStatus.UNFULFILLED,
    )
    currency: Mapped[str] = mapped_column(
        String(CURRENCY_CODE_LENGTH),
        nullable=False,
        default=DEFAULT_CURRENCY,
        server_default=text("'USD'"),
    )
    total_minor: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    tracking_number: Mapped[str | None] = mapped_column(
        String(MAX_TRACKING_NUMBER_LENGTH),
        nullable=True,
        default=None,
    )
    carrier: Mapped[str | None] = mapped_column(
        String(MAX_CARRIER_LENGTH),
        nullable=True,
        default=None,
    )

    # Explicit shipping address fields (optional for digital goods or pickup)
    shipping_name: Mapped[str | None] = mapped_column(
        String(MAX_ADDRESS_NAME_LENGTH),
        nullable=True,
        default=None,
    )
    shipping_street: Mapped[str | None] = mapped_column(
        String(MAX_ADDRESS_STREET_LENGTH),
        nullable=True,
        default=None,
    )
    shipping_city: Mapped[str | None] = mapped_column(
        String(MAX_ADDRESS_CITY_LENGTH),
        nullable=True,
        default=None,
    )
    shipping_state: Mapped[str | None] = mapped_column(
        String(MAX_ADDRESS_STATE_LENGTH),
        nullable=True,
        default=None,
    )
    shipping_postal_code: Mapped[str | None] = mapped_column(
        String(MAX_ADDRESS_POSTAL_CODE_LENGTH),
        nullable=True,
        default=None,
    )
    shipping_country: Mapped[str | None] = mapped_column(
        String(MAX_ADDRESS_COUNTRY_LENGTH),
        nullable=True,
        default=None,
    )

    __table_args__ = (
        UniqueConstraint(
            "workspace_id",
            "order_number",
            name="uq_orders_workspace_id_order_number",
        ),
        UniqueConstraint(
            "workspace_id",
            "customer_id",
            "id",
            name="uq_orders_workspace_id_customer_id_id",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "customer_id"],
            ["customers.workspace_id", "customers.id"],
            name="fk_orders_workspace_id_customer_id_customers",
            ondelete="NO ACTION",
        ),
        Index("ix_orders_workspace_id", "workspace_id"),
        Index("ix_orders_customer_id", "customer_id"),
        Index("ix_orders_workspace_id_customer_id", "workspace_id", "customer_id"),
        Index("ix_orders_order_date", "order_date"),
        CheckConstraint(
            "length(trim(order_number)) > 0",
            name="order_number_not_empty",
        ),
        CheckConstraint(
            "external_order_id IS NULL OR length(trim(external_order_id)) > 0",
            name="external_order_id_not_empty",
        ),
        CheckConstraint(
            "status IN ('unfulfilled', 'processing', 'shipped', 'delivered', 'returned', 'cancelled')",
            name="status_valid",
        ),
        CheckConstraint(
            "carrier IS NULL OR carrier IN ('fedex', 'ups', 'usps', 'dhl')",
            name="carrier_valid",
        ),
        CheckConstraint(
            "total_minor >= 0",
            name="total_minor_non_negative",
        ),
        CheckConstraint(
            "currency ~ '^[A-Z]{3}$'",
            name="currency_format",
        ),
        CheckConstraint(
            "delivered_date IS NULL OR delivered_date >= order_date",
            name="delivered_date_after_order_date",
        ),
    )

    # Relationships
    workspace: Mapped[Workspace] = relationship(
        "Workspace",
        back_populates="orders",
        foreign_keys=[workspace_id],
        overlaps="customer,orders",
        lazy="raise",
    )
    customer: Mapped[Customer] = relationship(
        "Customer",
        back_populates="orders",
        foreign_keys=[workspace_id, customer_id],
        overlaps="workspace,orders",
        lazy="raise",
    )
    items: Mapped[list[OrderItem]] = relationship(
        "OrderItem",
        back_populates="order",
        cascade="all, delete-orphan",
        passive_deletes=True,
        lazy="raise",
    )
    tickets: Mapped[list[Ticket]] = relationship(
        "Ticket",
        back_populates="order",
        foreign_keys="[Ticket.workspace_id, Ticket.customer_id, Ticket.order_id]",
        cascade="save-update, merge",
        passive_deletes="all",
        overlaps="workspace,customer,tickets",
        lazy="raise",
    )

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("status", OrderFulfillmentStatus.UNFULFILLED)
        kwargs.setdefault("currency", DEFAULT_CURRENCY)
        kwargs.setdefault("total_minor", 0)
        super().__init__(*args, **kwargs)

    @validates("order_number")
    def validate_order_number(self, key: str, value: str) -> str:
        """Validate order_number is a non-empty string."""
        if not isinstance(value, str):
            raise TypeError("Order number must be a string")
        normalized = value.strip()
        if not normalized:
            raise ValueError("Order number cannot be empty or whitespace-only")
        if len(normalized) > MAX_ORDER_NUMBER_LENGTH:
            raise ValueError(
                f"Order number exceeds {MAX_ORDER_NUMBER_LENGTH} characters: {len(normalized)}"
            )
        return normalized

    @validates("external_order_id")
    def validate_external_order_id(self, key: str, value: str | None) -> str | None:
        """Validate optional external_order_id."""
        if value is None:
            return None
        if not isinstance(value, str):
            raise TypeError("External order id must be a string")
        normalized = value.strip()
        if not normalized:
            raise ValueError("External order id cannot be empty or whitespace-only")
        if len(normalized) > MAX_EXTERNAL_ORDER_ID_LENGTH:
            raise ValueError(
                f"External order id exceeds {MAX_EXTERNAL_ORDER_ID_LENGTH} characters: {len(normalized)}"
            )
        return normalized

    @validates("order_date")
    def validate_order_date(self, key: str, value: datetime) -> datetime:
        """Ensure order_date is a timezone-aware datetime."""
        if not isinstance(value, datetime):
            raise TypeError("order_date must be a datetime object")
        if value.tzinfo is None or value.tzinfo.utcoffset(value) is None:
            raise ValueError("order_date must be a timezone-aware datetime")
        if (
            hasattr(self, "delivered_date")
            and self.delivered_date is not None
            and self.delivered_date < value
        ):
            raise ValueError("delivered_date cannot precede order_date")
        return value

    @validates("delivered_date")
    def validate_delivered_date(
        self, key: str, value: datetime | None
    ) -> datetime | None:
        """Ensure delivered_date is None or a timezone-aware datetime not preceding order_date."""
        if value is None:
            return None
        if not isinstance(value, datetime):
            raise TypeError("delivered_date must be a datetime object")
        if value.tzinfo is None or value.tzinfo.utcoffset(value) is None:
            raise ValueError("delivered_date must be a timezone-aware datetime")
        if (
            hasattr(self, "order_date")
            and self.order_date is not None
            and value < self.order_date
        ):
            raise ValueError("delivered_date cannot precede order_date")
        return value

    @validates("status")
    def validate_status(self, key: str, value: str | OrderFulfillmentStatus) -> str:
        """Validate status against OrderFulfillmentStatus."""
        if value is None:
            raise ValueError("Order status cannot be empty")
        val = (
            value.value
            if isinstance(value, OrderFulfillmentStatus)
            else str(value).strip().lower()
        )
        allowed = {s.value for s in OrderFulfillmentStatus}
        if val not in allowed:
            raise ValueError(
                f"Invalid order status: '{val}'. Allowed statuses: {', '.join(sorted(allowed))}"
            )
        return val

    @validates("carrier")
    def validate_carrier(
        self, key: str, value: str | ShippingCarrier | None
    ) -> str | None:
        """Validate optional carrier against ShippingCarrier."""
        if value is None:
            return None
        val = (
            value.value
            if isinstance(value, ShippingCarrier)
            else str(value).strip().lower()
        )
        if not val:
            return None
        allowed = {c.value for c in ShippingCarrier}
        if val not in allowed:
            raise ValueError(
                f"Invalid shipping carrier: '{val}'. Allowed carriers: {', '.join(sorted(allowed))}"
            )
        return val

    @validates("tracking_number")
    def validate_tracking_number(self, key: str, value: str | None) -> str | None:
        """Validate optional tracking number."""
        if value is None:
            return None
        if not isinstance(value, str):
            raise TypeError("Tracking number must be a string")
        normalized = value.strip()
        if not normalized:
            return None
        if len(normalized) > MAX_TRACKING_NUMBER_LENGTH:
            raise ValueError(
                f"Tracking number exceeds {MAX_TRACKING_NUMBER_LENGTH} characters: {len(normalized)}"
            )
        return normalized

    @validates("total_minor")
    def validate_total_minor(self, key: str, value: int) -> int:
        """Validate total_minor is a non-negative integer."""
        if not isinstance(value, int) or isinstance(value, bool):
            raise TypeError("Total minor must be an integer")
        if value < 0:
            raise ValueError(f"Total minor cannot be negative: {value}")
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

    @validates(
        "shipping_name",
        "shipping_street",
        "shipping_city",
        "shipping_state",
        "shipping_postal_code",
        "shipping_country",
    )
    def validate_shipping_address_fields(
        self, key: str, value: str | None
    ) -> str | None:
        """Validate optional shipping address components."""
        if value is None:
            return None
        if not isinstance(value, str):
            raise TypeError(f"{key} must be a string")
        normalized = value.strip()
        if not normalized:
            return None
        max_lens = {
            "shipping_name": MAX_ADDRESS_NAME_LENGTH,
            "shipping_street": MAX_ADDRESS_STREET_LENGTH,
            "shipping_city": MAX_ADDRESS_CITY_LENGTH,
            "shipping_state": MAX_ADDRESS_STATE_LENGTH,
            "shipping_postal_code": MAX_ADDRESS_POSTAL_CODE_LENGTH,
            "shipping_country": MAX_ADDRESS_COUNTRY_LENGTH,
        }
        max_len = max_lens.get(key, 255)
        if len(normalized) > max_len:
            raise ValueError(f"{key} exceeds {max_len} characters: {len(normalized)}")
        return normalized

    def __repr__(self) -> str:
        return (
            f"<Order id={self.id} workspace_id={self.workspace_id} "
            f"order_number={self.order_number!r} status={self.status!r}>"
        )


class OrderItem(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Line item belonging to a customer order."""

    __tablename__ = "order_items"

    order_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("orders.id", ondelete="CASCADE"),
        nullable=False,
    )
    sku: Mapped[str] = mapped_column(
        String(MAX_SKU_LENGTH),
        nullable=False,
    )
    title: Mapped[str] = mapped_column(
        String(MAX_TITLE_LENGTH),
        nullable=False,
    )
    variant: Mapped[str | None] = mapped_column(
        String(MAX_VARIANT_LENGTH),
        nullable=True,
        default=None,
    )
    quantity: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=1,
        server_default=text("1"),
    )
    unit_price_minor: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    return_eligible: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=expression.false(),
    )
    image_url: Mapped[str | None] = mapped_column(
        String(MAX_IMAGE_URL_LENGTH),
        nullable=True,
        default=None,
    )

    __table_args__ = (
        Index("ix_order_items_order_id", "order_id"),
        CheckConstraint(
            "length(trim(sku)) > 0",
            name="sku_not_empty",
        ),
        CheckConstraint(
            "length(trim(title)) > 0",
            name="title_not_empty",
        ),
        CheckConstraint(
            "quantity > 0",
            name="quantity_positive",
        ),
        CheckConstraint(
            "unit_price_minor >= 0",
            name="unit_price_minor_non_negative",
        ),
    )

    # Relationships
    order: Mapped[Order] = relationship(
        "Order",
        back_populates="items",
        lazy="raise",
    )

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("quantity", 1)
        kwargs.setdefault("unit_price_minor", 0)
        kwargs.setdefault("return_eligible", False)
        super().__init__(*args, **kwargs)

    @validates("sku")
    def validate_sku(self, key: str, value: str) -> str:
        """Validate SKU is non-empty and bounded."""
        if not isinstance(value, str):
            raise TypeError("SKU must be a string")
        normalized = value.strip()
        if not normalized:
            raise ValueError("SKU cannot be empty or whitespace-only")
        if len(normalized) > MAX_SKU_LENGTH:
            raise ValueError(
                f"SKU exceeds {MAX_SKU_LENGTH} characters: {len(normalized)}"
            )
        return normalized

    @validates("title")
    def validate_title(self, key: str, value: str) -> str:
        """Validate item title is non-empty and bounded."""
        if not isinstance(value, str):
            raise TypeError("Item title must be a string")
        normalized = value.strip()
        if not normalized:
            raise ValueError("Item title cannot be empty or whitespace-only")
        if len(normalized) > MAX_TITLE_LENGTH:
            raise ValueError(
                f"Item title exceeds {MAX_TITLE_LENGTH} characters: {len(normalized)}"
            )
        return normalized

    @validates("variant")
    def validate_variant(self, key: str, value: str | None) -> str | None:
        """Validate optional product variant."""
        if value is None:
            return None
        if not isinstance(value, str):
            raise TypeError("Variant must be a string")
        normalized = value.strip()
        if not normalized:
            return None
        if len(normalized) > MAX_VARIANT_LENGTH:
            raise ValueError(
                f"Variant exceeds {MAX_VARIANT_LENGTH} characters: {len(normalized)}"
            )
        return normalized

    @validates("quantity")
    def validate_quantity(self, key: str, value: int) -> int:
        """Validate quantity is a positive integer."""
        if not isinstance(value, int) or isinstance(value, bool):
            raise TypeError("Quantity must be an integer")
        if value <= 0:
            raise ValueError(f"Quantity must be greater than zero: {value}")
        return value

    @validates("unit_price_minor")
    def validate_unit_price_minor(self, key: str, value: int) -> int:
        """Validate unit_price_minor is a non-negative integer."""
        if not isinstance(value, int) or isinstance(value, bool):
            raise TypeError("Unit price minor must be an integer")
        if value < 0:
            raise ValueError(f"Unit price minor cannot be negative: {value}")
        return value

    @validates("return_eligible")
    def validate_return_eligible(self, key: str, value: bool) -> bool:
        """Validate return_eligible is a boolean."""
        if not isinstance(value, bool):
            raise TypeError("return_eligible must be a boolean")
        return value

    @validates("image_url")
    def validate_image_url(self, key: str, value: str | None) -> str | None:
        """Validate optional image_url."""
        if value is None:
            return None
        if not isinstance(value, str):
            raise TypeError("Image URL must be a string")
        normalized = value.strip()
        if not normalized:
            return None
        if len(normalized) > MAX_IMAGE_URL_LENGTH:
            raise ValueError(
                f"Image URL exceeds {MAX_IMAGE_URL_LENGTH} characters: {len(normalized)}"
            )
        return normalized

    def __repr__(self) -> str:
        return (
            f"<OrderItem id={self.id} order_id={self.order_id} "
            f"sku={self.sku!r} quantity={self.quantity}>"
        )
