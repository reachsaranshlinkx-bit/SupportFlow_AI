"""SupportFlow Workspace Domain Model."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from sqlalchemy import CheckConstraint, Index, String, func
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from app.db.base import Base
from app.db.mixins import SoftDeleteMixin, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.customer import Customer
    from app.models.membership import WorkspaceMembership
    from app.models.order import Order
    from app.models.ticket import Ticket

# Slug format: lowercase alphanumeric words separated by single hyphens
SLUG_REGEX = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
MAX_SLUG_LENGTH = 63
MAX_NAME_LENGTH = 255


class Workspace(UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, Base):
    """Workspace multi-tenant partition model.

    Represents a tenant account or organization workspace within SupportFlow.
    Slugs are normalized to lowercase and trimmed before persistence.
    """

    __tablename__ = "workspaces"

    name: Mapped[str] = mapped_column(
        String(MAX_NAME_LENGTH),
        nullable=False,
    )
    slug: Mapped[str] = mapped_column(
        String(MAX_SLUG_LENGTH),
        nullable=False,
    )

    __table_args__ = (
        Index("uq_workspaces_lower_slug", func.lower(slug), unique=True),
        CheckConstraint(
            "slug ~ '^[a-z0-9]+(-[a-z0-9]+)*$'",
            name="slug_format",
        ),
        CheckConstraint(
            "length(trim(name)) > 0",
            name="name_not_empty",
        ),
        CheckConstraint(
            f"length(slug) >= 1 AND length(slug) <= {MAX_SLUG_LENGTH}",
            name="slug_length",
        ),
    )

    # Relationships
    memberships: Mapped[list[WorkspaceMembership]] = relationship(
        "WorkspaceMembership",
        back_populates="workspace",
        cascade="all, delete-orphan",
        passive_deletes=True,
        lazy="raise",
    )
    customers: Mapped[list[Customer]] = relationship(
        "Customer",
        back_populates="workspace",
        cascade="all, delete-orphan",
        passive_deletes=True,
        lazy="raise",
    )
    orders: Mapped[list[Order]] = relationship(
        "Order",
        back_populates="workspace",
        foreign_keys="[Order.workspace_id]",
        cascade="all, delete-orphan",
        passive_deletes=True,
        overlaps="customer,orders",
        lazy="raise",
    )
    tickets: Mapped[list[Ticket]] = relationship(
        "Ticket",
        back_populates="workspace",
        foreign_keys="[Ticket.workspace_id]",
        cascade="all, delete-orphan",
        passive_deletes=True,
        overlaps="customer,tickets,order",
        lazy="raise",
    )

    @validates("slug")
    def validate_slug(self, key: str, value: str) -> str:
        """Normalize and validate workspace slug.

        Normalizes to lowercase and trims surrounding whitespace.
        Rejects consecutive hyphens, leading/trailing hyphens, uppercase,
        and invalid characters.
        """
        if not isinstance(value, str):
            raise TypeError("Workspace slug must be a string")
        normalized = value.strip().lower()
        if not normalized:
            raise ValueError("Workspace slug cannot be empty")
        if len(normalized) > MAX_SLUG_LENGTH:
            raise ValueError(
                f"Workspace slug exceeds {MAX_SLUG_LENGTH} characters: {len(normalized)}"
            )
        if not SLUG_REGEX.match(normalized):
            raise ValueError(
                f"Invalid workspace slug format: '{normalized}'. Slug must consist of lowercase "
                "alphanumeric characters separated by single hyphens, with no consecutive or trailing hyphens."
            )
        return normalized

    @validates("name")
    def validate_name(self, key: str, value: str) -> str:
        """Normalize and validate workspace name."""
        if not isinstance(value, str):
            raise TypeError("Workspace name must be a string")
        normalized = value.strip()
        if not normalized:
            raise ValueError("Workspace name cannot be empty or whitespace-only")
        if len(normalized) > MAX_NAME_LENGTH:
            raise ValueError(
                f"Workspace name exceeds {MAX_NAME_LENGTH} characters: {len(normalized)}"
            )
        return normalized

    def __repr__(self) -> str:
        return f"<Workspace id={self.id} slug={self.slug!r} name={self.name!r}>"
