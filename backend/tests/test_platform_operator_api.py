"""Tests for platform operator API endpoints."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from app.api.deps import (
    get_current_platform_operator,
    get_db_session,
)
from app.api.platform_operators import get_platform_operator_session_factory
from app.main import create_application
from app.models.platform_operator import PlatformOperatorPermission
from app.services.platform_operator_admin import (
    PlatformOperatorConflictError,
    PlatformOperatorGrantConflictError,
    PlatformOperatorGrantRecord,
    PlatformOperatorIdentityRecord,
    PlatformOperatorRecord,
)


def _make_context(user_id=None):
    uid = user_id or uuid4()
    user = SimpleNamespace(
        id=uid,
        email="operator@example.com",
        full_name="Platform Operator",
    )
    return SimpleNamespace(
        identity=SimpleNamespace(),
        user=user,
        claims={},
    )


def _make_grant_db(grant=None):
    result = SimpleNamespace(scalar_one_or_none=lambda: grant)
    return SimpleNamespace(execute=AsyncMock(return_value=result))


def _make_active_grant(user_id):
    now = datetime.now(UTC)
    return SimpleNamespace(
        id=uuid4(),
        user_id=user_id,
        permission=PlatformOperatorPermission.OPERATORS_MANAGE.value,
        granted_at=now - timedelta(minutes=5),
        expires_at=now + timedelta(hours=1),
        revoked_at=None,
    )


@pytest.mark.asyncio
async def test_platform_operator_me_endpoint():
    app = create_application()
    context = _make_context()

    async def override_platform_operator():
        return context

    app.dependency_overrides[get_current_platform_operator] = override_platform_operator

    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(
            transport=transport,
            base_url="http://testserver",
        ) as client:
            response = await client.get("/api/v1/platform/operators/me")

        assert response.status_code == 200
        assert response.json() == {
            "user_id": str(context.user.id),
            "email": "operator@example.com",
            "full_name": "Platform Operator",
        }
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("method", "path", "json_body"),
    [
        ("GET", "/api/v1/platform/operators", None),
        (
            "POST",
            "/api/v1/platform/operators/identities",
            {"user_id": str(uuid4()), "identity_proof_token": "tok"},
        ),
        (
            "PATCH",
            f"/api/v1/platform/operators/identities/{uuid4()}",
            {"disabled": True},
        ),
        (
            "POST",
            "/api/v1/platform/operators/grants",
            {
                "user_id": str(uuid4()),
                "permission": PlatformOperatorPermission.PURGE_PREVIEW.value,
                "expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
            },
        ),
        (
            "PATCH",
            f"/api/v1/platform/operators/grants/{uuid4()}",
            {"expires_at": (datetime.now(UTC) + timedelta(hours=2)).isoformat()},
        ),
        (
            "POST",
            f"/api/v1/platform/operators/grants/{uuid4()}/revoke",
            None,
        ),
    ],
)
async def test_operator_admin_endpoints_reject_unauthenticated_access(
    method,
    path,
    json_body,
):
    app = create_application()
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.request(method, path, json=json_body)

    assert response.status_code == 401


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("method", "path", "json_body"),
    [
        ("GET", "/api/v1/platform/operators", None),
        (
            "POST",
            "/api/v1/platform/operators/identities",
            {"user_id": str(uuid4()), "identity_proof_token": "tok"},
        ),
        (
            "PATCH",
            f"/api/v1/platform/operators/identities/{uuid4()}",
            {"disabled": True},
        ),
        (
            "POST",
            "/api/v1/platform/operators/grants",
            {
                "user_id": str(uuid4()),
                "permission": PlatformOperatorPermission.PURGE_PREVIEW.value,
                "expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
            },
        ),
        (
            "PATCH",
            f"/api/v1/platform/operators/grants/{uuid4()}",
            {"expires_at": (datetime.now(UTC) + timedelta(hours=2)).isoformat()},
        ),
        (
            "POST",
            f"/api/v1/platform/operators/grants/{uuid4()}/revoke",
            None,
        ),
    ],
)
@pytest.mark.parametrize(
    "grant_builder",
    [
        lambda _uid: None,
        lambda uid: SimpleNamespace(
            id=uuid4(),
            user_id=uid,
            permission=PlatformOperatorPermission.OPERATORS_MANAGE.value,
            granted_at=datetime.now(UTC) - timedelta(hours=2),
            expires_at=datetime.now(UTC) - timedelta(minutes=1),
            revoked_at=None,
        ),
        lambda uid: SimpleNamespace(
            id=uuid4(),
            user_id=uid,
            permission=PlatformOperatorPermission.OPERATORS_MANAGE.value,
            granted_at=datetime.now(UTC) - timedelta(hours=2),
            expires_at=datetime.now(UTC) + timedelta(hours=1),
            revoked_at=datetime.now(UTC) - timedelta(minutes=1),
        ),
    ],
)
async def test_operator_admin_endpoints_reject_missing_expired_or_revoked_permission(
    method,
    path,
    json_body,
    grant_builder,
    monkeypatch,
):
    app = create_application()
    context = _make_context()
    grant = grant_builder(context.user.id)

    app.dependency_overrides[get_current_platform_operator] = lambda: context
    app.dependency_overrides[get_db_session] = lambda: _make_grant_db(grant)
    app.dependency_overrides[get_platform_operator_session_factory] = lambda: object()

    list_mock = AsyncMock()
    disable_mock = AsyncMock()
    create_grant_mock = AsyncMock()
    update_grant_mock = AsyncMock()
    revoke_grant_mock = AsyncMock()
    monkeypatch.setattr("app.api.platform_operators.list_platform_operators", list_mock)
    monkeypatch.setattr(
        "app.api.platform_operators.set_platform_operator_identity_disabled",
        disable_mock,
    )
    monkeypatch.setattr(
        "app.api.platform_operators.create_platform_operator_grant",
        create_grant_mock,
    )
    monkeypatch.setattr(
        "app.api.platform_operators.update_platform_operator_grant",
        update_grant_mock,
    )
    monkeypatch.setattr(
        "app.api.platform_operators.revoke_platform_operator_grant",
        revoke_grant_mock,
    )

    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(
            transport=transport,
            base_url="http://testserver",
        ) as client:
            response = await client.request(method, path, json=json_body)

        assert response.status_code == 403
        list_mock.assert_not_called()
        disable_mock.assert_not_called()
        create_grant_mock.assert_not_called()
        update_grant_mock.assert_not_called()
        revoke_grant_mock.assert_not_called()
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_list_platform_operators_success(monkeypatch):
    app = create_application()
    context = _make_context()
    grant = _make_active_grant(context.user.id)
    now = datetime.now(UTC)
    identity_id = uuid4()
    grant_id = uuid4()

    app.dependency_overrides[get_current_platform_operator] = lambda: context
    app.dependency_overrides[get_db_session] = lambda: _make_grant_db(grant)
    app.dependency_overrides[get_platform_operator_session_factory] = lambda: object()

    record = PlatformOperatorRecord(
        user_id=context.user.id,
        email="operator@example.com",
        full_name="Platform Operator",
        is_active=True,
        identities=(
            PlatformOperatorIdentityRecord(
                id=identity_id,
                user_id=context.user.id,
                issuer="https://issuer.example/",
                subject="auth0|op-1",
                last_seen_at=None,
                disabled_at=None,
                created_at=now,
                updated_at=now,
            ),
        ),
        grants=(
            PlatformOperatorGrantRecord(
                id=grant_id,
                user_id=context.user.id,
                permission=PlatformOperatorPermission.OPERATORS_MANAGE.value,
                granted_by_user_id=context.user.id,
                granted_at=now,
                expires_at=now + timedelta(hours=1),
                revoked_at=None,
                revoked_by_user_id=None,
                created_at=now,
                updated_at=now,
            ),
        ),
    )
    monkeypatch.setattr(
        "app.api.platform_operators.list_platform_operators",
        AsyncMock(return_value=[record]),
    )

    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(
            transport=transport,
            base_url="http://testserver",
        ) as client:
            response = await client.get("/api/v1/platform/operators")

        assert response.status_code == 200
        body = response.json()
        assert len(body["operators"]) == 1
        assert body["operators"][0]["user_id"] == str(context.user.id)
        assert body["operators"][0]["identities"][0]["id"] == str(identity_id)
        assert body["operators"][0]["grants"][0]["id"] == str(grant_id)
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_link_identity_is_disabled_until_challenge_enrollment(monkeypatch):
    app = create_application()
    context = _make_context()
    grant = _make_active_grant(context.user.id)

    app.dependency_overrides[get_current_platform_operator] = lambda: context
    app.dependency_overrides[get_db_session] = lambda: _make_grant_db(grant)
    app.dependency_overrides[get_platform_operator_session_factory] = lambda: object()

    link_mock = AsyncMock()
    monkeypatch.setattr(
        "app.services.platform_operator_admin.link_platform_operator_identity",
        link_mock,
    )

    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(
            transport=transport,
            base_url="http://testserver",
        ) as client:
            response = await client.post(
                "/api/v1/platform/operators/identities",
                json={
                    "user_id": str(uuid4()),
                    "identity_proof_token": "valid-oidc-token",
                },
            )

        assert response.status_code == 501
        link_mock.assert_not_called()
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_lockout_conflicts_return_409(monkeypatch):
    app = create_application()
    context = _make_context()
    grant = _make_active_grant(context.user.id)
    identity_id = uuid4()
    grant_id = uuid4()

    app.dependency_overrides[get_current_platform_operator] = lambda: context
    app.dependency_overrides[get_db_session] = lambda: _make_grant_db(grant)
    app.dependency_overrides[get_platform_operator_session_factory] = lambda: object()

    monkeypatch.setattr(
        "app.api.platform_operators.set_platform_operator_identity_disabled",
        AsyncMock(
            side_effect=PlatformOperatorConflictError(
                "Cannot disable the final active platform operator management identity."
            )
        ),
    )
    monkeypatch.setattr(
        "app.api.platform_operators.revoke_platform_operator_grant",
        AsyncMock(
            side_effect=PlatformOperatorGrantConflictError(
                "Cannot revoke the final active platform operator management grant."
            )
        ),
    )

    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(
            transport=transport,
            base_url="http://testserver",
        ) as client:
            disable_resp = await client.patch(
                f"/api/v1/platform/operators/identities/{identity_id}",
                json={"disabled": True},
            )
            revoke_resp = await client.post(
                f"/api/v1/platform/operators/grants/{grant_id}/revoke"
            )

        assert disable_resp.status_code == 409
        assert revoke_resp.status_code == 409
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_disable_and_reenable_identity(monkeypatch):
    app = create_application()
    context = _make_context()
    grant = _make_active_grant(context.user.id)
    identity_id = uuid4()

    app.dependency_overrides[get_current_platform_operator] = lambda: context
    app.dependency_overrides[get_db_session] = lambda: _make_grant_db(grant)
    app.dependency_overrides[get_platform_operator_session_factory] = lambda: object()

    set_disabled_mock = AsyncMock(return_value=identity_id)
    monkeypatch.setattr(
        "app.api.platform_operators.set_platform_operator_identity_disabled",
        set_disabled_mock,
    )

    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(
            transport=transport,
            base_url="http://testserver",
        ) as client:
            disable_resp = await client.patch(
                f"/api/v1/platform/operators/identities/{identity_id}",
                json={"disabled": True},
            )
            reenable_resp = await client.patch(
                f"/api/v1/platform/operators/identities/{identity_id}",
                json={"disabled": False},
            )

        assert disable_resp.status_code == 200
        assert disable_resp.json() == {"identity_id": str(identity_id)}
        assert reenable_resp.status_code == 200
        assert reenable_resp.json() == {"identity_id": str(identity_id)}
        assert set_disabled_mock.await_args_list[0].kwargs["disabled"] is True
        assert set_disabled_mock.await_args_list[1].kwargs["disabled"] is False
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_create_update_and_revoke_grant(monkeypatch):
    app = create_application()
    context = _make_context()
    grant = _make_active_grant(context.user.id)
    target_user_id = uuid4()
    grant_id = uuid4()
    expires_at = datetime.now(UTC) + timedelta(hours=2)

    app.dependency_overrides[get_current_platform_operator] = lambda: context
    app.dependency_overrides[get_db_session] = lambda: _make_grant_db(grant)
    app.dependency_overrides[get_platform_operator_session_factory] = lambda: object()

    create_mock = AsyncMock(return_value=grant_id)
    update_mock = AsyncMock(return_value=grant_id)
    revoke_mock = AsyncMock(return_value=grant_id)
    monkeypatch.setattr(
        "app.api.platform_operators.create_platform_operator_grant",
        create_mock,
    )
    monkeypatch.setattr(
        "app.api.platform_operators.update_platform_operator_grant",
        update_mock,
    )
    monkeypatch.setattr(
        "app.api.platform_operators.revoke_platform_operator_grant",
        revoke_mock,
    )

    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(
            transport=transport,
            base_url="http://testserver",
        ) as client:
            create_resp = await client.post(
                "/api/v1/platform/operators/grants",
                json={
                    "user_id": str(target_user_id),
                    "permission": PlatformOperatorPermission.PURGE_PREVIEW.value,
                    "expires_at": expires_at.isoformat(),
                },
            )
            update_resp = await client.patch(
                f"/api/v1/platform/operators/grants/{grant_id}",
                json={"expires_at": (expires_at + timedelta(hours=1)).isoformat()},
            )
            revoke_resp_1 = await client.post(
                f"/api/v1/platform/operators/grants/{grant_id}/revoke"
            )
            revoke_resp_2 = await client.post(
                f"/api/v1/platform/operators/grants/{grant_id}/revoke"
            )

        assert create_resp.status_code == 201
        assert create_resp.json() == {"grant_id": str(grant_id)}
        assert update_resp.status_code == 200
        assert update_resp.json() == {"grant_id": str(grant_id)}
        assert revoke_resp_1.status_code == 200
        assert revoke_resp_1.json() == {"grant_id": str(grant_id)}
        assert revoke_resp_2.status_code == 200
        assert revoke_resp_2.json() == {"grant_id": str(grant_id)}
    finally:
        app.dependency_overrides.clear()
