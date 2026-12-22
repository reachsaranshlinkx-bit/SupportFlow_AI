"""Unit tests for Auth0 Device Authorization Flow."""

from unittest.mock import AsyncMock

import httpx
import pytest

from app.cli import oidc_device_flow as device_flow

ISSUER = "https://supportflowi.jp.auth0.com/"
CLIENT_ID = "native-test-client"
AUDIENCE = "https://supportflow-ai.example/platform-operator"


def build_client(http_client):
    return device_flow.Auth0DeviceFlowClient(
        http_client,
        issuer=ISSUER,
        client_id=CLIENT_ID,
        audience=AUDIENCE,
    )


@pytest.mark.asyncio
async def test_device_flow_pending_then_success(monkeypatch):
    calls = 0
    sleep_mock = AsyncMock()
    monkeypatch.setattr(device_flow, "sleep", sleep_mock)

    async def handler(request):
        nonlocal calls

        if request.url.path == "/oauth/device/code":
            return httpx.Response(
                200,
                json={
                    "device_code": "private-device-code",
                    "user_code": "ABCD-EFGH",
                    "verification_uri": ("https://supportflowi.jp.auth0.com/activate"),
                    "expires_in": 600,
                    "interval": 5,
                },
            )

        calls += 1

        if calls == 1:
            return httpx.Response(
                400,
                json={"error": "authorization_pending"},
            )

        return httpx.Response(
            200,
            json={
                "access_token": "test-access-token",
                "id_token": "test-id-token",
                "token_type": "Bearer",
                "expires_in": 3600,
                "scope": "openid platform:access",
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        client = build_client(http_client)

        authorization = await client.request_device_authorization()
        tokens = await client.poll_for_tokens(authorization)

    assert authorization.user_code == "ABCD-EFGH"
    assert authorization.interval == 5
    assert tokens.access_token == "test-access-token"
    assert tokens.id_token == "test-id-token"
    assert calls == 2
    assert sleep_mock.await_count == 2


@pytest.mark.asyncio
async def test_slow_down_increases_polling_interval(monkeypatch):
    calls = 0
    sleep_mock = AsyncMock()
    monkeypatch.setattr(device_flow, "sleep", sleep_mock)

    async def handler(request):
        nonlocal calls

        if request.url.path == "/oauth/device/code":
            return httpx.Response(
                200,
                json={
                    "device_code": "device-code",
                    "user_code": "ABCD",
                    "verification_uri": ("https://supportflowi.jp.auth0.com/activate"),
                    "expires_in": 600,
                    "interval": 5,
                },
            )

        calls += 1

        if calls == 1:
            return httpx.Response(
                400,
                json={"error": "slow_down"},
            )

        return httpx.Response(
            200,
            json={
                "access_token": "access",
                "id_token": "identity",
                "token_type": "Bearer",
                "expires_in": 3600,
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        client = build_client(http_client)
        authorization = await client.request_device_authorization()
        await client.poll_for_tokens(authorization)

    assert [call.args[0] for call in sleep_mock.await_args_list] == [
        5,
        10,
    ]


@pytest.mark.asyncio
async def test_device_flow_rejects_access_denied(monkeypatch):
    monkeypatch.setattr(device_flow, "sleep", AsyncMock())

    async def handler(request):
        if request.url.path == "/oauth/device/code":
            return httpx.Response(
                200,
                json={
                    "device_code": "device-code",
                    "user_code": "ABCD",
                    "verification_uri": ("https://supportflowi.jp.auth0.com/activate"),
                    "expires_in": 600,
                    "interval": 5,
                },
            )

        return httpx.Response(
            400,
            json={"error": "access_denied"},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        client = build_client(http_client)
        authorization = await client.request_device_authorization()

        with pytest.raises(
            device_flow.DeviceAuthorizationFlowError,
            match="denied",
        ):
            await client.poll_for_tokens(authorization)


@pytest.mark.asyncio
async def test_device_flow_rejects_untrusted_verification_url():
    async def handler(request):
        return httpx.Response(
            200,
            json={
                "device_code": "device-code",
                "user_code": "ABCD",
                "verification_uri": "https://evil.example/activate",
                "expires_in": 600,
                "interval": 5,
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        client = build_client(http_client)

        with pytest.raises(
            device_flow.DeviceAuthorizationFlowError,
            match="trusted issuer",
        ):
            await client.request_device_authorization()
