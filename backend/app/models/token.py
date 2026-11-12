"""SupportFlow Refresh Token Domain Model."""

from __future__ import annotations

from datetime import datetime
import re
from typing import TYPE_CHECKING
import uuid

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates
from sqlalchemy.sql import expression

from app.db.base import Base
from app.db.mixins import TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.user import User

SHA256_HEX_REGEX = re.compile(r"^[a-f0-9]{64}$")


class RefreshToken(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Stores cryptographic hashes of session refresh tokens.

    Raw tokens are never stored. Token reuse (replay) detection is enforced
    via the family_id token session lineage.
    """

    __tablename__ = "refresh_tokens"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    token_hash: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )
    family_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )
    is_revoked: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=expression.false(),
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    user_agent: Mapped[str | None] = mapped_column(
        String(512),
        nullable=True,
    )
    ip_address: Mapped[str | None] = mapped_column(
        String(45),
        nullable=True,
    )

    __table_args__ = (
        UniqueConstraint(
            "token_hash",
            name="uq_refresh_tokens_token_hash",
        ),
        Index("ix_refresh_tokens_family_id", "family_id"),
        Index("ix_refresh_tokens_user_id", "user_id"),
        Index(
            "ix_refresh_tokens_user_id_active",
            "user_id",
            "is_revoked",
            "expires_at",
        ),
        CheckConstraint(
            "length(trim(token_hash)) = 64",
            name="token_hash_length",
        ),
    )

    # Relationships
    user: Mapped[User] = relationship(
        "User",
        back_populates="refresh_tokens",
        lazy="raise",
    )

    @validates("token_hash")
    def validate_token_hash(self, key: str, value: str) -> str:
        """Ensure token_hash is a valid 64-character lowercase SHA-256 hex string."""
        if not isinstance(value, str):
            raise TypeError("Token hash must be a string")
        normalized = value.strip().lower()
        if not SHA256_HEX_REGEX.match(normalized):
            raise ValueError("Token hash must be a 64-character lowercase SHA-256 hex string")
        return normalized

    @validates("expires_at")
    def validate_expires_at(self, key: str, value: datetime) -> datetime:
        """Ensure expires_at is a timezone-aware datetime."""
        if not isinstance(value, datetime):
            raise TypeError("expires_at must be a datetime object")
        if value.tzinfo is None or value.tzinfo.utcoffset(value) is None:
            raise ValueError("expires_at must be a timezone-aware datetime")
        return value

    def __repr__(self) -> str:
        return (
            f"<RefreshToken id={self.id} user_id={self.user_id} "
            f"family_id={self.family_id} is_revoked={self.is_revoked}>"
        )
