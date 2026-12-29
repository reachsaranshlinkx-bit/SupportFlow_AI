"""SupportFlow Workspace & Membership Pydantic Schemas.

Defines request and response schemas for workspace lifecycle operations,
membership management, invitations, and role assignments.
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from typing import Any, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    field_validator,
    model_validator,
)

from app.models.membership import MembershipStatus, WorkspaceRole

# Constraints aligned with Workspace model
MAX_NAME_LENGTH = 255
MAX_SLUG_LENGTH = 63
SLUG_REGEX = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


def _validate_name_value(v: Any) -> str:
    """Validate and normalize a workspace display name."""
    if not isinstance(v, str):
        raise ValueError("Workspace name must be a string.")
    trimmed = v.strip()
    if not trimmed:
        raise ValueError("Workspace name cannot be empty or whitespace.")
    if len(trimmed) > MAX_NAME_LENGTH:
        raise ValueError(
            f"Workspace name cannot exceed {MAX_NAME_LENGTH} characters: {len(trimmed)}"
        )
    return trimmed


def _validate_slug_value(v: Any) -> str:
    """Validate a workspace URL-safe slug against format and length rules."""
    if not isinstance(v, str):
        raise ValueError("Workspace slug must be a string.")
    if not v:
        raise ValueError("Workspace slug cannot be empty.")
    if len(v) > MAX_SLUG_LENGTH:
        raise ValueError(
            f"Workspace slug cannot exceed {MAX_SLUG_LENGTH} characters: {len(v)}"
        )
    if not SLUG_REGEX.match(v):
        raise ValueError(
            f"Invalid workspace slug format: '{v}'. Slug must consist of lowercase "
            "alphanumeric characters separated by single hyphens, with no spaces, uppercase letters, "
            "or leading/trailing/consecutive hyphens."
        )
    return v


# ---------------------------------------------------------------------------
# Request Schemas
# ---------------------------------------------------------------------------


class WorkspaceCreateRequest(BaseModel):
    """Request schema for creating a new workspace tenant."""

    name: str = Field(
        ...,
        max_length=MAX_NAME_LENGTH,
        description="Workspace display name",
    )
    slug: str = Field(
        ...,
        max_length=MAX_SLUG_LENGTH,
        description="URL-safe unique workspace slug",
    )

    model_config = ConfigDict(extra="forbid")

    @field_validator("name", mode="before")
    @classmethod
    def validate_name(cls, v: Any) -> str:
        return _validate_name_value(v)

    @field_validator("slug", mode="before")
    @classmethod
    def validate_slug(cls, v: Any) -> str:
        return _validate_slug_value(v)


class WorkspaceUpdateRequest(BaseModel):
    """Request schema for updating workspace name and/or slug.

    Requires at least one field to be provided. Extra fields (such as id,
    ownership, soft-delete, or timestamp fields) are strictly forbidden.
    """

    name: str | None = Field(default=None, description="Updated workspace display name")
    slug: str | None = Field(default=None, description="Updated workspace URL-safe slug")

    model_config = ConfigDict(extra="forbid")

    @field_validator("name", mode="before")
    @classmethod
    def validate_name(cls, v: Any) -> str | None:
        if v is None:
            return None
        return _validate_name_value(v)

    @field_validator("slug", mode="before")
    @classmethod
    def validate_slug(cls, v: Any) -> str | None:
        if v is None:
            return None
        return _validate_slug_value(v)

    @model_validator(mode="after")
    def validate_at_least_one_field(self) -> Self:
        if self.name is None and self.slug is None:
            raise ValueError(
                "At least one field (name or slug) must be provided for update."
            )
        return self


class MemberInviteRequest(BaseModel):
    """Request schema for inviting an existing registered user to a workspace."""

    email: EmailStr = Field(..., description="Email address of the user to invite")
    role: WorkspaceRole = Field(..., description="Workspace role to assign")

    model_config = ConfigDict(extra="forbid")

    @field_validator("email", mode="before")
    @classmethod
    def normalize_email(cls, v: Any) -> Any:
        if isinstance(v, str):
            return v.strip().lower()
        return v


class MemberUpdateRoleRequest(BaseModel):
    """Request schema for updating a member's workspace role."""

    role: WorkspaceRole = Field(..., description="New workspace role to assign")

    model_config = ConfigDict(extra="forbid")


# ---------------------------------------------------------------------------
# Response Schemas
# ---------------------------------------------------------------------------


class WorkspaceResponse(BaseModel):
    """Public workspace profile response."""

    id: uuid.UUID = Field(..., description="Workspace unique identifier")
    name: str = Field(..., description="Workspace display name")
    slug: str = Field(..., description="Workspace URL-safe slug")
    created_at: datetime = Field(..., description="Timestamp when workspace was created")
    updated_at: datetime = Field(..., description="Timestamp when workspace was last updated")

    model_config = ConfigDict(from_attributes=True)


class WorkspaceMemberResponse(BaseModel):
    """Workspace membership profile response."""

    id: uuid.UUID = Field(..., description="Membership record unique identifier")
    workspace_id: uuid.UUID = Field(..., description="Associated workspace unique identifier")
    user_id: uuid.UUID = Field(..., description="Associated user unique identifier")
    role: WorkspaceRole = Field(..., description="Assigned workspace role")
    status: MembershipStatus = Field(..., description="Current membership status")
    joined_at: datetime | None = Field(
        default=None, description="Timestamp when user accepted invitation"
    )
    created_at: datetime = Field(
        ..., description="Timestamp when membership or invitation was created"
    )
    email: str | None = Field(default=None, description="User email address")
    full_name: str | None = Field(default=None, description="User full display name")

    model_config = ConfigDict(from_attributes=True)

    @model_validator(mode="before")
    @classmethod
    def extract_attributes(cls, data: Any) -> Any:
        """Extract membership and user fields whether data is an ORM model or mapping."""
        if hasattr(data, "user_id"):
            user = getattr(data, "user", None)
            return {
                "id": getattr(data, "id", None),
                "workspace_id": getattr(data, "workspace_id", None),
                "user_id": getattr(data, "user_id", None),
                "role": getattr(data, "role", None),
                "status": getattr(data, "status", None),
                "joined_at": getattr(data, "joined_at", None),
                "created_at": getattr(data, "created_at", None),
                "email": (
                    getattr(user, "email", None)
                    if user is not None
                    else getattr(data, "email", None)
                ),
                "full_name": (
                    getattr(user, "full_name", None)
                    if user is not None
                    else getattr(data, "full_name", None)
                ),
            }
        return data


class WorkspaceMemberListResponse(BaseModel):
    """Response schema for listing members of a workspace."""

    members: list[WorkspaceMemberResponse] = Field(
        default_factory=list, description="List of workspace members"
    )
    total: int = Field(..., ge=0, description="Total count of members")

    model_config = ConfigDict(from_attributes=True)


__all__ = [
    "MAX_NAME_LENGTH",
    "MAX_SLUG_LENGTH",
    "SLUG_REGEX",
    "MemberInviteRequest",
    "MemberUpdateRoleRequest",
    "WorkspaceCreateRequest",
    "WorkspaceMemberListResponse",
    "WorkspaceMemberResponse",
    "WorkspaceResponse",
    "WorkspaceUpdateRequest",
]
