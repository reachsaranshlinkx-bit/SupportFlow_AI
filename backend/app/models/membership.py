"""SupportFlow Workspace Membership Domain Model."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING
import uuid

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from app.db.base import Base
from app.db.mixins import TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.user import User
    from app.models.workspace import Workspace


class WorkspaceRole(StrEnum):
    """Allowed workspace membership roles."""

    OWNER = "owner"
    ADMIN = "admin"
    AGENT = "agent"
    VIEWER = "viewer"


class MembershipStatus(StrEnum):
    """Allowed workspace membership statuses."""

    INVITED = "invited"
    ACTIVE = "active"
    SUSPENDED = "suspended"


class WorkspaceMembership(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Join model linking Users to Workspaces with role and status.

    Enforces multi-tenant workspace isolation and role-based permissions.
    A partial unique index guarantees at most one active owner per workspace.
    """

    __tablename__ = "workspace_memberships"

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    role: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
    )
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=MembershipStatus.INVITED,
    )
    joined_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        default=None,
    )
    invited_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        default=None,
    )

    __table_args__ = (
        UniqueConstraint(
            "workspace_id",
            "user_id",
            name="uq_workspace_memberships_workspace_id_user_id",
        ),
        CheckConstraint(
            "role IN ('owner', 'admin', 'agent', 'viewer')",
            name="role",
        ),
        CheckConstraint(
            "status IN ('invited', 'active', 'suspended')",
            name="status",
        ),
        Index("ix_workspace_memberships_workspace_id", "workspace_id"),
        Index("ix_workspace_memberships_user_id", "user_id"),
        Index("ix_workspace_memberships_invited_by_id", "invited_by_id"),
        Index(
            "ix_workspace_memberships_workspace_id_status",
            "workspace_id",
            "status",
        ),
        Index(
            "uq_workspace_memberships_single_active_owner",
            "workspace_id",
            unique=True,
            postgresql_where=text("role = 'owner' AND status = 'active'"),
        ),
    )

    # Relationships
    workspace: Mapped[Workspace] = relationship(
        "Workspace",
        back_populates="memberships",
        lazy="raise",
    )
    user: Mapped[User] = relationship(
        "User",
        foreign_keys=[user_id],
        back_populates="memberships",
        lazy="raise",
    )
    invited_by: Mapped[User | None] = relationship(
        "User",
        foreign_keys=[invited_by_id],
        lazy="raise",
    )

    @validates("role")
    def validate_role(self, key: str, value: str | WorkspaceRole) -> str:
        """Validate that role is an allowed WorkspaceRole."""
        val = value.value if isinstance(value, WorkspaceRole) else str(value)
        allowed = {r.value for r in WorkspaceRole}
        if val not in allowed:
            raise ValueError(
                f"Invalid workspace role: '{val}'. Allowed roles: {sorted(allowed)}"
            )
        return val

    @validates("status")
    def validate_status(self, key: str, value: str | MembershipStatus) -> str:
        """Validate that status is an allowed MembershipStatus."""
        val = value.value if isinstance(value, MembershipStatus) else str(value)
        allowed = {s.value for s in MembershipStatus}
        if val not in allowed:
            raise ValueError(
                f"Invalid membership status: '{val}'. Allowed statuses: {sorted(allowed)}"
            )
        return val

    @validates("joined_at")
    def validate_joined_at(self, key: str, value: datetime | None) -> datetime | None:
        """Ensure joined_at is a datetime or None."""
        if value is not None and not isinstance(value, datetime):
            raise TypeError("joined_at must be a datetime or None")
        return value

    def __repr__(self) -> str:
        return (
            f"<WorkspaceMembership id={self.id} workspace_id={self.workspace_id} "
            f"user_id={self.user_id} role={self.role!r} status={self.status!r}>"
        )
