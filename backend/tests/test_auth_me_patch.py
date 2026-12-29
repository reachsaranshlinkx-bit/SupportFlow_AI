"""Unit tests for PATCH /api/v1/auth/me profile update endpoint."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.api.auth import update_me
from app.schemas.auth import UserProfileResponse, UserProfileUpdateRequest


def test_user_profile_update_request_validates_and_trims() -> None:
    req = UserProfileUpdateRequest(full_name="  Jane Doe  ")
    assert req.full_name == "Jane Doe"

    with pytest.raises(ValidationError):
        UserProfileUpdateRequest(full_name="   ")

    with pytest.raises(ValidationError):
        UserProfileUpdateRequest(full_name="Jane", email="evil@example.com")  # type: ignore[call-arg]


@pytest.mark.asyncio
async def test_update_me_persists_full_name_and_returns_profile(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = SimpleNamespace(
        id=uuid4(),
        email="jane@example.com",
        full_name="Old Name",
        is_active=True,
        is_verified=True,
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
    )

    class _FakeDb:
        def __init__(self) -> None:
            self.committed = False
            self.refreshed = False

        async def commit(self) -> None:
            self.committed = True

        async def refresh(self, obj: object) -> None:
            self.refreshed = obj is user

    async def _fake_get_me(*, current_user, db):
        return UserProfileResponse(
            id=current_user.id,
            email=current_user.email,
            full_name=current_user.full_name,
            is_active=current_user.is_active,
            is_verified=current_user.is_verified,
            created_at=current_user.created_at,
            workspaces=[],
        )

    monkeypatch.setattr("app.api.auth.get_me", _fake_get_me)
    db = _FakeDb()

    res = await update_me(
        payload=UserProfileUpdateRequest(full_name="  Jane Updated  "),
        current_user=user,  # type: ignore[arg-type]
        db=db,  # type: ignore[arg-type]
    )

    assert db.committed is True
    assert db.refreshed is True
    assert user.full_name == "Jane Updated"
    assert res.full_name == "Jane Updated"
    assert res.email == "jane@example.com"


def test_user_profile_update_request_rejects_oversized_and_role_fields() -> None:
    with pytest.raises(ValidationError):
        UserProfileUpdateRequest(full_name="a" * 256)

    with pytest.raises(ValidationError):
        UserProfileUpdateRequest(full_name="Jane", role="owner")  # type: ignore[call-arg]


@pytest.mark.asyncio
async def test_patch_me_rejects_unauthenticated_request() -> None:
    from httpx import ASGITransport, AsyncClient

    from app.main import app

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        resp = await client.patch("/api/v1/auth/me", json={"full_name": "Jane Doe"})
    assert resp.status_code == 401
