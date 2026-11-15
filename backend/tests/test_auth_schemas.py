"""Offline Unit Tests for Authentication Pydantic Schemas.

Validates:
- Password policy complexity (min 10, max 128, upper, lower, digit, special)
- Email whitespace trimming and lowercasing
- Full name whitespace trimming and length constraints
- Client type literal choices and defaults
- Prevention of sensitive field exposure (hashed_password)
- CSRF token and refresh token transport fields across client types
- Serialization and model validation from attributes
"""

from __future__ import annotations

from datetime import datetime, timezone
import uuid

import pytest
from pydantic import ValidationError

from app.schemas.auth import (
    AuthTokenResponse,
    LogoutRequest,
    MessageResponse,
    RegistrationResponse,
    TokenRefreshRequest,
    TokenRefreshResponse,
    UserLoginRequest,
    UserProfileResponse,
    UserRegisterRequest,
    UserResponse,
    UserWorkspaceMembershipSummary,
)


@pytest.mark.unit
class TestPasswordValidation:
    """Test suite for registration password complexity validation."""

    @pytest.mark.parametrize(
        "valid_password",
        [
            "StrongP@ss1",
            "C0mplex_Pass!",
            "P@ssw0rd12345",
            "Valid!1Password",
            "A" * 60 + "a" * 60 + "1!" + "b" * 6,  # 128 characters
            "Spec!@#$%^&*()_+1Aa",
            "Tilde~`123Aa!",
            "Brackets[]{}1Aa!",
            "Quotes'\"1Aa!?",
            "Slashes/\\|1Aa!",
        ],
    )
    def test_valid_passwords_accepted(self, valid_password: str) -> None:
        """Passwords meeting all complexity criteria must succeed."""
        req = UserRegisterRequest(
            email="user@example.com",
            password=valid_password,
            full_name="Valid User",
        )
        assert req.password == valid_password

    def test_password_too_short(self) -> None:
        """Password shorter than 10 characters must fail."""
        with pytest.raises(ValidationError) as exc_info:
            UserRegisterRequest(
                email="user@example.com",
                password="P@ss1",
                full_name="Valid User",
            )
        errors = str(exc_info.value)
        assert "at least 10 characters" in errors

    def test_password_too_long(self) -> None:
        """Password longer than 128 characters must fail."""
        with pytest.raises(ValidationError) as exc_info:
            UserRegisterRequest(
                email="user@example.com",
                password="A" * 125 + "a1!" + "extra",  # 133 chars
                full_name="Valid User",
            )
        errors = str(exc_info.value)
        assert "cannot exceed 128 characters" in errors or "at most 128 characters" in errors

    def test_password_missing_uppercase(self) -> None:
        """Password without uppercase letter must fail."""
        with pytest.raises(ValidationError) as exc_info:
            UserRegisterRequest(
                email="user@example.com",
                password="lowercase123!",
                full_name="Valid User",
            )
        assert "uppercase" in str(exc_info.value)

    def test_password_missing_lowercase(self) -> None:
        """Password without lowercase letter must fail."""
        with pytest.raises(ValidationError) as exc_info:
            UserRegisterRequest(
                email="user@example.com",
                password="UPPERCASE123!",
                full_name="Valid User",
            )
        assert "lowercase" in str(exc_info.value)

    def test_password_missing_digit(self) -> None:
        """Password without digits must fail."""
        with pytest.raises(ValidationError) as exc_info:
            UserRegisterRequest(
                email="user@example.com",
                password="NoDigitsHere!",
                full_name="Valid User",
            )
        assert "digit" in str(exc_info.value)

    def test_password_missing_special_character(self) -> None:
        """Password without special character must fail."""
        with pytest.raises(ValidationError) as exc_info:
            UserRegisterRequest(
                email="user@example.com",
                password="NoSpecialChar123",
                full_name="Valid User",
            )
        assert "special character" in str(exc_info.value)

    def test_password_with_space_only_as_special_fails(self) -> None:
        """Password using spaces but no punctuation symbol must fail."""
        with pytest.raises(ValidationError) as exc_info:
            UserRegisterRequest(
                email="user@example.com",
                password="Password 123",
                full_name="Valid User",
            )
        assert "special character" in str(exc_info.value)

    def test_password_with_accented_letters_no_special_char_fails(self) -> None:
        """Password containing accented letters but no approved special character must fail."""
        with pytest.raises(ValidationError) as exc_info:
            UserRegisterRequest(
                email="user@example.com",
                password="Passwórd123",
                full_name="Valid User",
            )
        assert "special character" in str(exc_info.value)


@pytest.mark.unit
class TestEmailNormalization:
    """Test suite for email trimming and lowercasing."""

    def test_register_email_normalization(self) -> None:
        """UserRegisterRequest must trim and lowercase the email."""
        req = UserRegisterRequest(
            email="  User.Name@Example.COM  ",
            password="StrongPassword123!",
            full_name="Alice Doe",
        )
        assert req.email == "user.name@example.com"

    def test_login_email_normalization(self) -> None:
        """UserLoginRequest must trim and lowercase the email."""
        req = UserLoginRequest(
            email="  BOB@Domain.ORG  ",
            password="any_password",
        )
        assert req.email == "bob@domain.org"

    @pytest.mark.parametrize(
        "invalid_email",
        [
            "not-an-email",
            "@domain.com",
            "user@",
            "user@.com",
            "",
            "   ",
        ],
    )
    def test_invalid_email_formats_rejected(self, invalid_email: str) -> None:
        """Invalid email structures must be rejected by Pydantic validation."""
        with pytest.raises(ValidationError):
            UserRegisterRequest(
                email=invalid_email,
                password="StrongPassword123!",
                full_name="Invalid Email User",
            )


@pytest.mark.unit
class TestFullNameValidation:
    """Test suite for full name constraints."""

    def test_full_name_trimmed(self) -> None:
        """Full name must have leading and trailing whitespace trimmed."""
        req = UserRegisterRequest(
            email="user@example.com",
            password="StrongPassword123!",
            full_name="  Jane Smith  ",
        )
        assert req.full_name == "Jane Smith"

    @pytest.mark.parametrize("blank_name", ["", "   ", "\t\n  "])
    def test_blank_full_name_rejected(self, blank_name: str) -> None:
        """Empty or whitespace-only full name must fail validation."""
        with pytest.raises(ValidationError) as exc_info:
            UserRegisterRequest(
                email="user@example.com",
                password="StrongPassword123!",
                full_name=blank_name,
            )
        assert "empty or whitespace" in str(exc_info.value)

    def test_full_name_exceeding_max_length_rejected(self) -> None:
        """Full name exceeding 255 characters must fail validation."""
        with pytest.raises(ValidationError) as exc_info:
            UserRegisterRequest(
                email="user@example.com",
                password="StrongPassword123!",
                full_name="A" * 256,
            )
        assert "255 characters" in str(exc_info.value)

    def test_full_name_at_exact_max_length_accepted(self) -> None:
        """Full name with exactly 255 characters must be accepted."""
        req = UserRegisterRequest(
            email="user@example.com",
            password="StrongPassword123!",
            full_name="A" * 255,
        )
        assert len(req.full_name) == 255


@pytest.mark.unit
class TestLoginRequestValidation:
    """Test suite for UserLoginRequest client types and credentials."""

    def test_login_client_type_default(self) -> None:
        """UserLoginRequest client_type must default to 'browser'."""
        req = UserLoginRequest(
            email="user@example.com",
            password="mypassword",
        )
        assert req.client_type == "browser"

    @pytest.mark.parametrize("client_type", ["browser", "mobile", "cli"])
    def test_login_client_type_allowed_values(self, client_type: str) -> None:
        """UserLoginRequest must accept browser, mobile, and cli."""
        req = UserLoginRequest(
            email="user@example.com",
            password="mypassword",
            client_type=client_type,  # type: ignore[arg-type]
        )
        assert req.client_type == client_type

    def test_login_client_type_invalid_value(self) -> None:
        """Disallowed client_type strings must be rejected."""
        with pytest.raises(ValidationError):
            UserLoginRequest(
                email="user@example.com",
                password="mypassword",
                client_type="desktop",  # type: ignore[arg-type]
            )

    def test_login_empty_password_rejected(self) -> None:
        """Empty password string must be rejected."""
        with pytest.raises(ValidationError):
            UserLoginRequest(
                email="user@example.com",
                password="",
            )


@pytest.mark.unit
class TestRefreshAndLogoutRequests:
    """Test suite for TokenRefreshRequest and LogoutRequest."""

    def test_token_refresh_request_default_none(self) -> None:
        """TokenRefreshRequest refresh_token must default to None for browser sessions."""
        req = TokenRefreshRequest()
        assert req.refresh_token is None

    def test_token_refresh_request_with_token(self) -> None:
        """TokenRefreshRequest must accept explicit refresh_token for mobile/CLI."""
        req = TokenRefreshRequest(refresh_token="sample_refresh_token_xyz")
        assert req.refresh_token == "sample_refresh_token_xyz"

    def test_logout_request_default_none(self) -> None:
        """LogoutRequest refresh_token must default to None for browser sessions."""
        req = LogoutRequest()
        assert req.refresh_token is None

    def test_logout_request_with_token(self) -> None:
        """LogoutRequest must accept explicit refresh_token for mobile/CLI."""
        req = LogoutRequest(refresh_token="sample_refresh_token_xyz")
        assert req.refresh_token == "sample_refresh_token_xyz"


@pytest.mark.unit
class TestResponseSchemasSecurity:
    """Test suite ensuring response schemas never leak password hashes or secrets."""

    def test_registration_response_default_message(self) -> None:
        """RegistrationResponse must default to neutral anti-enumeration message."""
        res = RegistrationResponse()
        assert res.message == "Registration request received."

    def test_user_response_fields_and_no_hash_exposure(self) -> None:
        """UserResponse must include user metadata and never expose hashed_password."""
        uid = uuid.uuid4()
        now = datetime.now(timezone.utc)
        user_res = UserResponse(
            id=uid,
            email="safe@example.com",
            full_name="Safe User",
            is_active=True,
            is_verified=False,
            created_at=now,
        )

        dumped = user_res.model_dump()
        assert dumped["id"] == uid
        assert dumped["email"] == "safe@example.com"
        assert dumped["full_name"] == "Safe User"
        assert dumped["is_active"] is True
        assert dumped["is_verified"] is False
        assert dumped["created_at"] == now

        assert "hashed_password" not in dumped
        assert "password" not in dumped
        assert "hashed_password" not in user_res.model_dump_json()

    def test_user_response_from_attributes_ignores_password_hash(self) -> None:
        """UserResponse created from ORM-like object ignores hashed_password."""
        class MockUserORM:
            id = uuid.uuid4()
            email = "orm@example.com"
            full_name = "ORM User"
            hashed_password = "$argon2id$v=19$m=65536,t=3,p=1$secret_hash"
            is_active = True
            is_verified = True
            created_at = datetime.now(timezone.utc)

        mock_user = MockUserORM()
        user_res = UserResponse.model_validate(mock_user)

        dumped = user_res.model_dump()
        assert "hashed_password" not in dumped
        assert "hashed_password" not in user_res.model_dump_json()
        assert not hasattr(user_res, "hashed_password")

    def test_auth_token_response_browser_mode(self) -> None:
        """Browser mode AuthTokenResponse has csrf_token and null refresh_token."""
        uid = uuid.uuid4()
        user_res = UserResponse(
            id=uid,
            email="browser@example.com",
            full_name="Browser User",
            is_active=True,
            is_verified=True,
            created_at=datetime.now(timezone.utc),
        )

        auth_res = AuthTokenResponse(
            access_token="jwt.access.token",
            token_type="Bearer",
            expires_in=900,
            refresh_token=None,
            csrf_token="signed_csrf_token_123",
            user=user_res,
        )

        assert auth_res.token_type == "Bearer"
        assert auth_res.expires_in == 900
        assert auth_res.refresh_token is None
        assert auth_res.csrf_token == "signed_csrf_token_123"
        assert auth_res.user.id == uid

        dumped = auth_res.model_dump()
        assert "hashed_password" not in dumped["user"]

    def test_auth_token_response_mobile_cli_mode(self) -> None:
        """Mobile/CLI mode AuthTokenResponse has refresh_token and null csrf_token."""
        uid = uuid.uuid4()
        user_res = UserResponse(
            id=uid,
            email="mobile@example.com",
            full_name="Mobile User",
            is_active=True,
            is_verified=True,
            created_at=datetime.now(timezone.utc),
        )

        auth_res = AuthTokenResponse(
            access_token="jwt.access.token",
            expires_in=900,
            refresh_token="opaque_refresh_token_456",
            csrf_token=None,
            user=user_res,
        )

        assert auth_res.token_type == "Bearer"
        assert auth_res.expires_in == 900
        assert auth_res.refresh_token == "opaque_refresh_token_456"
        assert auth_res.csrf_token is None

    def test_token_refresh_response_fields(self) -> None:
        """TokenRefreshResponse correctly validates both browser and mobile payloads."""
        # Browser mode
        browser_res = TokenRefreshResponse(
            access_token="jwt.new.token",
            expires_in=900,
            csrf_token="new_csrf_token_789",
        )
        assert browser_res.token_type == "Bearer"
        assert browser_res.refresh_token is None
        assert browser_res.csrf_token == "new_csrf_token_789"

        # Mobile/CLI mode
        cli_res = TokenRefreshResponse(
            access_token="jwt.new.token",
            expires_in=900,
            refresh_token="new_refresh_token_999",
        )
        assert cli_res.token_type == "Bearer"
        assert cli_res.refresh_token == "new_refresh_token_999"
        assert cli_res.csrf_token is None

    def test_user_profile_response_with_workspaces(self) -> None:
        """UserProfileResponse includes workspaces list and defaults to empty."""
        uid = uuid.uuid4()
        ws_id = uuid.uuid4()
        now = datetime.now(timezone.utc)

        # Default empty workspaces
        empty_profile = UserProfileResponse(
            id=uid,
            email="user@example.com",
            full_name="Workspace User",
            is_active=True,
            is_verified=True,
            created_at=now,
        )
        assert empty_profile.workspaces == []

        # Populated workspaces
        membership = UserWorkspaceMembershipSummary(
            workspace_id=ws_id,
            workspace_name="Engineering Workspace",
            workspace_slug="engineering-workspace",
            role="owner",
            status="active",
        )
        profile_with_ws = UserProfileResponse(
            id=uid,
            email="user@example.com",
            full_name="Workspace User",
            is_active=True,
            is_verified=True,
            created_at=now,
            workspaces=[membership],
        )

        assert len(profile_with_ws.workspaces) == 1
        assert profile_with_ws.workspaces[0].workspace_id == ws_id
        assert profile_with_ws.workspaces[0].role == "owner"
        assert profile_with_ws.workspaces[0].status == "active"

        dumped = profile_with_ws.model_dump()
        assert "hashed_password" not in dumped

    def test_message_response(self) -> None:
        """MessageResponse validates informational message string."""
        msg = MessageResponse(message="Successfully logged out.")
        assert msg.message == "Successfully logged out."
        assert msg.model_dump() == {"message": "Successfully logged out."}
