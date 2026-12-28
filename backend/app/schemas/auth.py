"""SupportFlow Authentication Pydantic Schemas.

Defines request and response schemas for user registration, authentication,
token refresh, session termination, and user profile management.
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

# Password complexity regex patterns
PASSWORD_MIN_LENGTH = 10
PASSWORD_MAX_LENGTH = 128
PASSWORD_UPPERCASE_REGEX = re.compile(r"[A-Z]")
PASSWORD_LOWERCASE_REGEX = re.compile(r"[a-z]")
PASSWORD_DIGIT_REGEX = re.compile(r"\d")
PASSWORD_SPECIAL_REGEX = re.compile(r"""[!@#$%^&*(),.?":{}|<>_\-+=\[\]\\/'`~;]""")

MAX_NAME_LENGTH = 255


# ---------------------------------------------------------------------------
# Request Schemas
# ---------------------------------------------------------------------------


class UserRegisterRequest(BaseModel):
    """Request schema for user registration.

    Enforces strict password complexity, trimmed non-empty full name,
    and normalized email.
    """

    email: EmailStr = Field(..., description="User email address")
    password: str = Field(
        ...,
        min_length=PASSWORD_MIN_LENGTH,
        max_length=PASSWORD_MAX_LENGTH,
        description="Account password meeting complexity rules",
    )
    full_name: str = Field(
        ...,
        max_length=MAX_NAME_LENGTH,
        description="User full legal or display name",
    )

    @field_validator("email", mode="before")
    @classmethod
    def normalize_email(cls, v: Any) -> Any:
        if isinstance(v, str):
            return v.strip().lower()
        return v

    @field_validator("password")
    @classmethod
    def validate_password(cls, v: str) -> str:
        if len(v) < PASSWORD_MIN_LENGTH:
            raise ValueError(f"Password must be at least {PASSWORD_MIN_LENGTH} characters long.")
        if len(v) > PASSWORD_MAX_LENGTH:
            raise ValueError(f"Password cannot exceed {PASSWORD_MAX_LENGTH} characters.")
        if not PASSWORD_UPPERCASE_REGEX.search(v):
            raise ValueError("Password must contain at least one uppercase letter.")
        if not PASSWORD_LOWERCASE_REGEX.search(v):
            raise ValueError("Password must contain at least one lowercase letter.")
        if not PASSWORD_DIGIT_REGEX.search(v):
            raise ValueError("Password must contain at least one digit.")
        if not PASSWORD_SPECIAL_REGEX.search(v):
            raise ValueError("Password must contain at least one special character.")
        return v

    @field_validator("full_name", mode="before")
    @classmethod
    def validate_full_name(cls, v: Any) -> str:
        if not isinstance(v, str):
            raise ValueError("Full name must be a string.")  # noqa: TRY004 - Pydantic validator requires ValueError for 422
        trimmed = v.strip()
        if not trimmed:
            raise ValueError("Full name cannot be empty or whitespace.")
        if len(trimmed) > MAX_NAME_LENGTH:
            raise ValueError(f"Full name cannot exceed {MAX_NAME_LENGTH} characters.")
        return trimmed


class UserLoginRequest(BaseModel):
    """Request schema for user login and credential verification."""

    email: EmailStr = Field(..., description="User email address")
    password: str = Field(..., min_length=1, description="Account password")
    client_type: Literal["browser", "mobile", "cli"] = Field(
        default="browser",
        description="Client runtime environment determining token transport mechanism.",
    )

    @field_validator("email", mode="before")
    @classmethod
    def normalize_email(cls, v: Any) -> Any:
        if isinstance(v, str):
            return v.strip().lower()
        return v


class TokenRefreshRequest(BaseModel):
    """Request schema for rotating refresh tokens.

    For browser clients, the refresh token is transported via HttpOnly cookie
    and this field should be omitted or null. For mobile/CLI clients, the raw
    refresh token is supplied in this field.
    """

    refresh_token: str | None = Field(
        default=None,
        description="Opaque refresh token for mobile/CLI clients. Omitted for cookie-based browser sessions.",
    )


class LogoutRequest(BaseModel):
    """Request schema for user session termination and token revocation.

    For browser clients, the refresh token is extracted from the HttpOnly cookie.
    For mobile/CLI clients, the refresh token is supplied in the request body.
    """

    refresh_token: str | None = Field(
        default=None,
        description="Opaque refresh token for mobile/CLI clients. Omitted for cookie-based browser sessions.",
    )


# ---------------------------------------------------------------------------
# Response Schemas
# ---------------------------------------------------------------------------


class RegistrationResponse(BaseModel):
    """Generic registration response schema.

    Returns an identical confirmation message regardless of whether the email was
    newly registered or already existing, preventing user enumeration.
    """

    message: str = Field(
        default="Registration request received.",
        description="Generic neutral confirmation message.",
    )


class UserResponse(BaseModel):
    """Sanitized user identity schema.

    Exposes public user metadata. Never exposes password hashes or security secrets.
    """

    id: uuid.UUID
    email: str
    full_name: str
    is_active: bool
    is_verified: bool
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class AuthTokenResponse(BaseModel):
    """Authentication token response schema for login.

    Returns the access token and user profile. For mobile/CLI clients, refresh_token
    is populated. For browser clients, refresh_token is None (transported via HttpOnly
    cookie) and csrf_token is populated.
    """

    access_token: str = Field(..., description="Short-lived JWT access token")
    token_type: str = Field(default="Bearer", description="Token scheme")
    expires_in: int = Field(..., description="Access token lifetime in seconds")
    refresh_token: str | None = Field(
        default=None,
        description="Opaque refresh token (mobile/CLI only; None for browser sessions)",
    )
    csrf_token: str | None = Field(
        default=None,
        description="CSRF token for browser sessions (None for mobile/CLI)",
    )
    user: UserResponse = Field(..., description="Authenticated user profile")

    model_config = ConfigDict(from_attributes=True)


class TokenRefreshResponse(BaseModel):
    """Token refresh response schema.

    Returns a new access token. For mobile/CLI clients, the rotated refresh_token
    is populated. For browser clients, refresh_token is None (set via Set-Cookie)
    and csrf_token is renewed.
    """

    access_token: str = Field(..., description="Newly issued short-lived JWT access token")
    token_type: str = Field(default="Bearer", description="Token scheme")
    expires_in: int = Field(..., description="Access token lifetime in seconds")
    refresh_token: str | None = Field(
        default=None,
        description="Rotated opaque refresh token (mobile/CLI only; None for browser sessions)",
    )
    csrf_token: str | None = Field(
        default=None,
        description="Renewed CSRF token for browser sessions (None for mobile/CLI)",
    )

    model_config = ConfigDict(from_attributes=True)


class UserWorkspaceMembershipSummary(BaseModel):
    """Workspace membership summary for user profile responses."""

    workspace_id: uuid.UUID
    workspace_name: str
    workspace_slug: str
    role: str
    status: str

    model_config = ConfigDict(from_attributes=True)


class UserProfileResponse(UserResponse):
    """Complete user profile response including active workspace memberships."""

    workspaces: list[UserWorkspaceMembershipSummary] = Field(
        default_factory=list,
        description="List of workspace memberships associated with the user",
    )

    model_config = ConfigDict(from_attributes=True)


class MessageResponse(BaseModel):
    """Generic status or informational message response."""

    message: str = Field(..., description="Informational message text")


class UserProfileUpdateRequest(BaseModel):
    """Request schema for updating the authenticated user's profile."""

    model_config = ConfigDict(extra="forbid")

    full_name: str = Field(..., min_length=1, max_length=255)

    @field_validator("full_name")
    @classmethod
    def _validate_full_name(cls, value: str) -> str:
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("Full name cannot be blank.")
        return trimmed
