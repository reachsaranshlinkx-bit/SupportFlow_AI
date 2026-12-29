"""Offline unit tests for the first platform operator bootstrap CLI."""

import argparse
from datetime import UTC, datetime, timedelta
from io import StringIO
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from pydantic import SecretStr

from app.cli import bootstrap_platform_operator as cli

TEST_SECRET = "unit-test-only-bootstrap-secret-" + ("x" * 20)


def _arguments() -> list[str]:
    """Return valid CLI arguments without using real credentials."""

    return [
        "--user-id",
        str(uuid4()),
        "--expires-at",
        (datetime.now(UTC) + timedelta(days=30)).isoformat(),
    ]


def _configured_settings(secret: str | None):
    """Create minimal settings for CLI prompt tests."""

    return SimpleNamespace(
        PLATFORM_OPERATOR_BOOTSTRAP_SECRET=(
            SecretStr(secret) if secret is not None else None
        )
    )


def _install_oidc_mocks(
    monkeypatch: pytest.MonkeyPatch,
    *,
    access_claims: dict | None = None,
    id_claims: dict | None = None,
    access_error: Exception | None = None,
    id_error: Exception | None = None,
    confirmation: str = "LINK",
):
    """Mock Auth0 Device Flow, OIDC verification and database lifecycle."""

    cli_settings = SimpleNamespace(
        PLATFORM_OIDC_DISCOVERY_TIMEOUT_SECONDS=5.0,
        PLATFORM_OIDC_ISSUER="https://issuer.example/",
        PLATFORM_OIDC_AUDIENCE="https://api.example/",
        PLATFORM_OIDC_CLIENT_ID="native-client-id",
    )

    monkeypatch.setattr(
        cli,
        "_build_cli_oidc_settings",
        lambda: cli_settings,
    )

    class FakeHTTPClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return None

    monkeypatch.setattr(
        cli.httpx,
        "AsyncClient",
        lambda **kwargs: FakeHTTPClient(),
    )

    class FakeDiscovery:
        def __init__(self, settings, http_client):
            pass

        async def discover(self):
            return SimpleNamespace(
                issuer="https://issuer.example/",
                jwks_uri="https://issuer.example/.well-known/jwks.json",
            )

    monkeypatch.setattr(cli, "OIDCDiscoveryClient", FakeDiscovery)

    class FakeJWKS:
        def __init__(self, settings, http_client):
            pass

        async def warm_cache(self, metadata):
            return None

    monkeypatch.setattr(cli, "OIDCJWKSManager", FakeJWKS)

    class FakeDeviceFlow:
        def __init__(self, http_client, **kwargs):
            pass

        async def request_device_authorization(self):
            return SimpleNamespace(
                verification_uri="https://issuer.example/activate",
                user_code="ABCD-EFGH",
                expires_in=600,
            )

        async def poll_for_tokens(self, authorization):
            return SimpleNamespace(
                access_token="fake-test-access-token",
                id_token="fake-test-id-token",
            )

    monkeypatch.setattr(
        cli,
        "Auth0DeviceFlowClient",
        FakeDeviceFlow,
    )

    default_access_claims = {
        "iss": "https://issuer.example/",
        "sub": "auth0|verified-test-user",
        "client_id": "native-client-id",
        "scope": "platform:access",
    }

    default_id_claims = {
        "iss": "https://issuer.example/",
        "sub": "auth0|verified-test-user",
        "email": "operator@example.test",
        "email_verified": True,
    }

    class FakeAccessVerifier:
        def __init__(self, settings, jwks_manager, metadata):
            pass

        async def verify_access_token_profile(self, token):
            if access_error is not None:
                raise access_error

            return access_claims if access_claims is not None else default_access_claims

    class FakeIDVerifier:
        def __init__(self, settings, jwks_manager, metadata):
            pass

        async def verify_id_token(self, token):
            if id_error is not None:
                raise id_error

            return id_claims if id_claims is not None else default_id_claims

    monkeypatch.setattr(
        cli,
        "PlatformAccessTokenVerifier",
        FakeAccessVerifier,
    )
    monkeypatch.setattr(
        cli,
        "PlatformIDTokenVerifier",
        FakeIDVerifier,
    )

    monkeypatch.setattr(
        "builtins.input",
        lambda prompt: confirmation,
    )

    dispose = AsyncMock()

    monkeypatch.setattr(
        cli,
        "engine",
        SimpleNamespace(dispose=dispose),
    )

    return dispose


def test_missing_bootstrap_secret_is_rejected(
    monkeypatch,
    capsys,
):
    monkeypatch.setattr(
        cli,
        "settings",
        _configured_settings(None),
    )

    def unexpected_prompt(prompt):
        pytest.fail("CLI must not prompt without configured secret.")

    monkeypatch.setattr(
        cli.getpass,
        "getpass",
        unexpected_prompt,
    )

    result = cli.main(_arguments())

    assert result == 1
    assert "not configured" in capsys.readouterr().err


def test_incorrect_bootstrap_secret_is_rejected(
    monkeypatch,
    capsys,
):
    monkeypatch.setattr(
        cli,
        "settings",
        _configured_settings(TEST_SECRET),
    )

    monkeypatch.setattr(
        cli.getpass,
        "getpass",
        lambda prompt: "incorrect-test-secret",
    )

    execute = AsyncMock()
    monkeypatch.setattr(
        cli,
        "_execute_bootstrap",
        execute,
    )

    result = cli.main(_arguments())

    assert result == 1
    execute.assert_not_awaited()

    output = capsys.readouterr()

    assert "authorization failed" in output.err
    assert TEST_SECRET not in output.out + output.err


def test_cli_does_not_prompt_for_access_token(
    monkeypatch,
):
    monkeypatch.setattr(
        cli,
        "settings",
        _configured_settings(TEST_SECRET),
    )

    prompts = []

    def fake_getpass(prompt):
        prompts.append(prompt)
        return TEST_SECRET

    monkeypatch.setattr(cli.getpass, "getpass", fake_getpass)

    identity_id = uuid4()
    grant_id = uuid4()

    execute = AsyncMock(return_value=(identity_id, grant_id))

    monkeypatch.setattr(
        cli,
        "_execute_bootstrap",
        execute,
    )

    result = cli.main(_arguments())

    assert result == 0
    assert prompts == ["Bootstrap authorization secret: "]
    execute.assert_awaited_once()


def test_successful_cli_invokes_bootstrap(
    monkeypatch,
    capsys,
):
    monkeypatch.setattr(
        cli,
        "settings",
        _configured_settings(TEST_SECRET),
    )

    prompts = iter([TEST_SECRET])

    monkeypatch.setattr(
        cli.getpass,
        "getpass",
        lambda prompt: next(prompts),
    )

    identity_id = uuid4()
    grant_id = uuid4()

    execute = AsyncMock(return_value=(identity_id, grant_id))

    monkeypatch.setattr(
        cli,
        "_execute_bootstrap",
        execute,
    )

    arguments = _arguments()
    result = cli.main(arguments)

    assert result == 0
    execute.assert_awaited_once()

    output = capsys.readouterr()

    assert str(identity_id) in output.out
    assert str(grant_id) in output.out
    assert TEST_SECRET not in output.out + output.err


def test_cli_rejects_invalid_user_uuid():
    arguments = [
        "--user-id",
        "not-a-uuid",
        "--expires-at",
        (datetime.now(UTC) + timedelta(days=30)).isoformat(),
    ]

    with pytest.raises(SystemExit):
        cli.main(arguments)


def test_expiration_requires_timezone():
    with pytest.raises(
        argparse.ArgumentTypeError,
        match="include a timezone offset",
    ):
        cli._parse_expiration("2027-01-01T12:00:00")

    parsed = cli._parse_expiration("2027-01-01T12:00:00Z")

    assert parsed.tzinfo is not None
    assert parsed.utcoffset().total_seconds() == 0


@pytest.mark.asyncio
async def test_execute_bootstrap_uses_verified_issuer_and_subject(
    monkeypatch,
):
    user_id = uuid4()
    identity_id = uuid4()
    grant_id = uuid4()

    access_claims = {
        "iss": "https://issuer.example/",
        "sub": "auth0|verified-test-user",
    }

    id_claims = {
        "iss": "https://issuer.example/",
        "sub": "auth0|verified-test-user",
        "email": "operator@example.test",
        "email_verified": True,
    }

    dispose = _install_oidc_mocks(
        monkeypatch,
        access_claims=access_claims,
        id_claims=id_claims,
    )

    service = AsyncMock(return_value=(identity_id, grant_id))

    monkeypatch.setattr(
        cli,
        "bootstrap_first_platform_operator",
        service,
    )

    result = await cli._execute_bootstrap(
        user_id=user_id,
        expires_at=datetime.now(UTC) + timedelta(days=30),
    )

    assert result == (identity_id, grant_id)
    service.assert_awaited_once()

    kwargs = service.await_args.kwargs

    assert kwargs["user_id"] == user_id
    assert kwargs["issuer"] == id_claims["iss"]
    assert kwargs["subject"] == id_claims["sub"]
    assert kwargs["auth0_verified_email"] == id_claims["email"]

    dispose.assert_awaited_once()


@pytest.mark.asyncio
async def test_execute_bootstrap_rejects_invalid_access_token(
    monkeypatch,
):
    from app.security.oidc_tokens import OIDCTokenError

    dispose = _install_oidc_mocks(
        monkeypatch,
        access_error=OIDCTokenError("Invalid test token"),
    )

    service = AsyncMock()

    monkeypatch.setattr(
        cli,
        "bootstrap_first_platform_operator",
        service,
    )

    with pytest.raises(OIDCTokenError):
        await cli._execute_bootstrap(
            user_id=uuid4(),
            expires_at=datetime.now(UTC) + timedelta(days=30),
        )

    service.assert_not_awaited()
    dispose.assert_awaited_once()


@pytest.mark.asyncio
async def test_execute_bootstrap_rejects_missing_verified_identity_claims(
    monkeypatch,
):
    dispose = _install_oidc_mocks(
        monkeypatch,
        id_claims={
            "iss": "https://issuer.example/",
        },
    )

    service = AsyncMock()

    monkeypatch.setattr(
        cli,
        "bootstrap_first_platform_operator",
        service,
    )

    with pytest.raises(
        cli.BootstrapCLIError,
        match="identity claims",
    ):
        await cli._execute_bootstrap(
            user_id=uuid4(),
            expires_at=datetime.now(UTC) + timedelta(days=30),
        )

    service.assert_not_awaited()
    dispose.assert_awaited_once()


def test_cli_oidc_settings_use_native_client_id(monkeypatch):
    """CLI OIDC must use the Native client, not the Web client."""

    source_values = {
        "PLATFORM_OIDC_ENABLED": False,
        "PLATFORM_OIDC_ISSUER": "https://issuer.example/",
        "PLATFORM_OIDC_AUDIENCE": "https://api.example/",
        "PLATFORM_OIDC_CLIENT_ID": "web-client-id",
        "PLATFORM_OIDC_ALLOWED_ALGORITHMS": ("RS256",),
    }

    source_settings = SimpleNamespace(
        PLATFORM_OPERATOR_BOOTSTRAP_SECRET=SecretStr(TEST_SECRET),
        PLATFORM_OPERATOR_BOOTSTRAP_CLIENT_ID="native-client-id",
        PLATFORM_OIDC_CLIENT_ID="web-client-id",
        model_dump=lambda: source_values.copy(),
    )

    monkeypatch.setattr(cli, "settings", source_settings)

    monkeypatch.setattr(
        cli,
        "Settings",
        lambda **values: SimpleNamespace(**values),
    )

    result = cli._build_cli_oidc_settings()

    assert result.PLATFORM_OIDC_ENABLED is True
    assert result.PLATFORM_OIDC_CLIENT_ID == "native-client-id"

    # The original application configuration remains unchanged.
    assert source_settings.PLATFORM_OIDC_CLIENT_ID == "web-client-id"
    assert source_values["PLATFORM_OIDC_ENABLED"] is False


@pytest.mark.asyncio
async def test_execute_bootstrap_rejects_mismatched_token_identity(
    monkeypatch,
):
    access_claims = {
        "iss": "https://issuer.example/",
        "sub": "auth0|account-one",
    }

    id_claims = {
        "iss": "https://issuer.example/",
        "sub": "auth0|account-two",
        "email": "operator@example.test",
        "email_verified": True,
    }

    dispose = _install_oidc_mocks(
        monkeypatch,
        access_claims=access_claims,
        id_claims=id_claims,
    )

    service = AsyncMock()

    monkeypatch.setattr(
        cli,
        "bootstrap_first_platform_operator",
        service,
    )

    with pytest.raises(
        cli.BootstrapCLIError,
        match="different accounts",
    ):
        await cli._execute_bootstrap(
            user_id=uuid4(),
            expires_at=datetime.now(UTC) + timedelta(days=30),
        )

    service.assert_not_awaited()
    dispose.assert_awaited_once()


@pytest.mark.asyncio
async def test_execute_bootstrap_rejects_declined_identity_link(
    monkeypatch,
):
    dispose = _install_oidc_mocks(
        monkeypatch,
        confirmation="NO",
    )

    service = AsyncMock()

    monkeypatch.setattr(
        cli,
        "bootstrap_first_platform_operator",
        service,
    )

    with pytest.raises(
        cli.BootstrapCLIError,
        match="not confirmed",
    ):
        await cli._execute_bootstrap(
            user_id=uuid4(),
            expires_at=datetime.now(UTC) + timedelta(days=30),
        )

    service.assert_not_awaited()
    dispose.assert_awaited_once()


@pytest.mark.asyncio
async def test_execute_bootstrap_dry_run_never_provisions(
    monkeypatch,
    capsys,
):
    dispose = _install_oidc_mocks(monkeypatch)

    def unexpected_confirmation(prompt):
        pytest.fail("Dry-run must not request LINK confirmation.")

    monkeypatch.setattr(
        "builtins.input",
        unexpected_confirmation,
    )

    service = AsyncMock()

    monkeypatch.setattr(
        cli,
        "bootstrap_first_platform_operator",
        service,
    )

    result = await cli._execute_bootstrap(
        user_id=uuid4(),
        expires_at=datetime.now(UTC) + timedelta(days=30),
        dry_run=True,
    )

    assert result is None
    service.assert_not_awaited()
    dispose.assert_awaited_once()

    output = capsys.readouterr()

    assert "DRY RUN PREVIEW" in output.out
    assert "No database provisioning was attempted." in output.out
    assert "operator@example.test" in output.out

    assert "fake-test-access-token" not in output.out
    assert "fake-test-id-token" not in output.out


def test_cli_passes_dry_run_flag(
    monkeypatch,
    capsys,
):
    monkeypatch.setattr(
        cli,
        "settings",
        _configured_settings(TEST_SECRET),
    )

    monkeypatch.setattr(
        cli.getpass,
        "getpass",
        lambda prompt: TEST_SECRET,
    )

    execute = AsyncMock(return_value=None)

    monkeypatch.setattr(
        cli,
        "_execute_bootstrap",
        execute,
    )

    result = cli.main(_arguments() + ["--dry-run"])

    assert result == 0
    execute.assert_awaited_once()

    assert execute.await_args.kwargs["dry_run"] is True

    output = capsys.readouterr()

    assert "No operator was provisioned" in output.out


def test_non_ascii_incorrect_bootstrap_secret_is_rejected(
    monkeypatch,
    capsys,
):
    monkeypatch.setattr(
        cli,
        "settings",
        _configured_settings(TEST_SECRET),
    )

    monkeypatch.setattr(
        cli.getpass,
        "getpass",
        lambda prompt: "incorrect-secret-é",
    )

    execute = AsyncMock()

    monkeypatch.setattr(
        cli,
        "_execute_bootstrap",
        execute,
    )

    result = cli.main(_arguments())

    assert result == 1
    execute.assert_not_awaited()

    output = capsys.readouterr()

    assert "authorization failed" in output.err


def test_cli_accepts_bootstrap_secret_from_stdin(
    monkeypatch,
    capsys,
):
    monkeypatch.setattr(
        cli,
        "settings",
        _configured_settings(TEST_SECRET),
    )

    monkeypatch.setattr(
        cli.sys,
        "stdin",
        StringIO(TEST_SECRET + "\n"),
    )

    def unexpected_prompt(prompt):
        pytest.fail("CLI should not call getpass in stdin mode.")

    monkeypatch.setattr(
        cli.getpass,
        "getpass",
        unexpected_prompt,
    )

    execute = AsyncMock(return_value=None)

    monkeypatch.setattr(
        cli,
        "_execute_bootstrap",
        execute,
    )

    result = cli.main(_arguments() + ["--dry-run", "--secret-stdin"])

    assert result == 0
    execute.assert_awaited_once()
    assert execute.await_args.kwargs["dry_run"] is True

    output = capsys.readouterr()

    assert "No operator was provisioned" in output.out
    assert TEST_SECRET not in output.out + output.err
