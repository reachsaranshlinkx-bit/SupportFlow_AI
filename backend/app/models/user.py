"""SupportFlow User Domain Model."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, CheckConstraint, Index, String, func
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates
from sqlalchemy.sql import expression

from app.db.base import Base
from app.db.mixins import SoftDeleteMixin, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.membership import WorkspaceMembership

MAX_EMAIL_LENGTH = 255
MAX_NAME_LENGTH = 255
EMAIL_REGEX = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class User(UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, Base):
    """User identity model representing agents, admins, and platform users.

    Emails are normalized by trimming whitespace and converting to lowercase.
    Does NOT store passwords or auth secrets (handled via external auth).
    Soft-deletable via SoftDeleteMixin.
    """

    __tablename__ = "users"

    email: Mapped[str] = mapped_column(
        String(MAX_EMAIL_LENGTH),
        nullable=False,
    )
    full_name: Mapped[str] = mapped_column(
        String(MAX_NAME_LENGTH),
        nullable=False,
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=expression.true(),
    )

    __table_args__ = (
        Index("uq_users_lower_email", func.lower(email), unique=True),
        CheckConstraint(
            "length(trim(email)) > 0",
            name="email_not_empty",
        ),
        CheckConstraint(
            "length(trim(full_name)) > 0",
            name="full_name_not_empty",
        ),
    )

    # Relationships
    memberships: Mapped[list[WorkspaceMembership]] = relationship(
        "WorkspaceMembership",
        back_populates="user",
        passive_deletes=True,
        lazy="raise",
    )

    @validates("email")
    def validate_email(self, key: str, value: str) -> str:
        """Normalize and validate user email address."""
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

    @validates("full_name")
    def validate_full_name(self, key: str, value: str) -> str:
        """Normalize and validate user full name."""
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

    def __repr__(self) -> str:
        return f"<User id={self.id} email={self.email!r} is_active={self.is_active}>"

