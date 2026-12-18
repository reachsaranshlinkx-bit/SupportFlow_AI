"""Interactive CLI for first platform operator bootstrap."""

from __future__ import annotations

import argparse
import asyncio
import getpass
import hmac
import sys
from datetime import datetime
from typing import Any
from uuid import UUID

import httpx
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from app.cli.oidc_device_flow import (
    Auth0DeviceFlowClient,
    DeviceAuthorizationFlowError,
)
from app.core.config import Settings, settings
from app.db.session import async_session_factory, engine
from app.security.oidc import (
    OIDCDiscoveryClient,
    OIDCError,
    OIDCJWKSManager,
)
from app.security.oidc_tokens import (
    OIDCTokenError,
    PlatformAccessTokenVerifier,
    PlatformIDTokenVerifier,
)
from app.services.platform_operator_admin import (
    PlatformOperatorAdminError,
    bootstrap_first_platform_operator,
)


class BootstrapCLIError(Exception):
    """Raised when bootstrap CLI configuration or input is invalid."""


def _parse_expiration(value: str) -> datetime:
    """Parse an ISO-8601 timezone-aware expiration timestamp."""

    try:
        result = datetime.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            "Expiration must be a valid ISO-8601 timestamp."
        ) from exc

    if result.tzinfo is None or result.utcoffset() is None:
        raise argparse.ArgumentTypeError("Expiration must include a timezone offset.")

    return result


def _build_cli_oidc_settings() -> Settings:
    """Build an independently validated OIDC-enabled CLI configuration."""

    if settings.PLATFORM_OPERATOR_BOOTSTRAP_SECRET is None:
        raise BootstrapCLIError("PLATFORM_OPERATOR_BOOTSTRAP_SECRET is not configured.")

    bootstrap_client_id = settings.PLATFORM_OPERATOR_BOOTSTRAP_CLIENT_ID

    if (
        not isinstance(bootstrap_client_id, str)
        or not bootstrap_client_id
        or bootstrap_client_id != bootstrap_client_id.strip()
    ):
        raise BootstrapCLIError(
            "PLATFORM_OPERATOR_BOOTSTRAP_CLIENT_ID is not configured."
        )

    values = settings.model_dump()
    values["PLATFORM_OIDC_ENABLED"] = True
    values["PLATFORM_OIDC_CLIENT_ID"] = bootstrap_client_id

    try:
        return Settings(**values)
    except ValidationError as exc:
        raise BootstrapCLIError(
            "The isolated CLI OIDC configuration is invalid."
        ) from exc

async def _execute_bootstrap(
    *,
    user_id: UUID,
    expires_at: datetime,
    dry_run: bool = False,
) -> tuple[UUID, UUID] | None:
    """Authenticate using Auth0 Device Flow and provision the first operator."""

    cli_settings = _build_cli_oidc_settings()

    try:
        issuer = cli_settings.PLATFORM_OIDC_ISSUER
        audience = cli_settings.PLATFORM_OIDC_AUDIENCE
        client_id = cli_settings.PLATFORM_OIDC_CLIENT_ID

        if not issuer or not audience or not client_id:
            raise BootstrapCLIError("Isolated CLI OIDC configuration is incomplete.")

        async with httpx.AsyncClient(
            timeout=httpx.Timeout(cli_settings.PLATFORM_OIDC_DISCOVERY_TIMEOUT_SECONDS),
            follow_redirects=False,
        ) as http_client:
            discovery = OIDCDiscoveryClient(
                cli_settings,
                http_client,
            )

            metadata = await discovery.discover()

            jwks_manager = OIDCJWKSManager(
                cli_settings,
                http_client,
            )

            await jwks_manager.warm_cache(metadata)

            # Start the Native application Device Authorization Flow.
            device_client = Auth0DeviceFlowClient(
                http_client,
                issuer=issuer,
                client_id=client_id,
                audience=audience,
            )

            authorization = await device_client.request_device_authorization()

            print("\n========== AUTH0 DEVICE LOGIN ==========")
            print(f"Open this URL: {authorization.verification_uri}")
            print(f"Enter this code: {authorization.user_code}")
            print(f"Code expires in approximately {authorization.expires_in} seconds.")
            print("Waiting for Auth0 authorization...\n", flush=True)

            # Tokens are held in memory only. Never print them.
            tokens = await device_client.poll_for_tokens(authorization)

            access_verifier = PlatformAccessTokenVerifier(
                cli_settings,
                jwks_manager,
                metadata,
            )

            id_verifier = PlatformIDTokenVerifier(
                cli_settings,
                jwks_manager,
                metadata,
            )

            access_claims: dict[
                str, Any
            ] = await access_verifier.verify_access_token_profile(tokens.access_token)

            id_claims: dict[str, Any] = await id_verifier.verify_id_token(
                tokens.id_token
            )

        # Both independently verified tokens must represent the same identity.
        access_issuer = access_claims.get("iss")
        access_subject = access_claims.get("sub")

        id_issuer = id_claims.get("iss")
        id_subject = id_claims.get("sub")

        if (
            not isinstance(id_issuer, str)
            or not isinstance(id_subject, str)
            or not id_issuer
            or not id_subject
        ):
            raise BootstrapCLIError(
                "The verified ID token lacks valid identity claims."
            )

        if access_issuer != id_issuer or access_subject != id_subject:
            raise BootstrapCLIError(
                "The access token and ID token identify different accounts."
            )

        email = id_claims.get("email")

        if (
            not isinstance(email, str)
            or not email
            or id_claims.get("email_verified") is not True
        ):
            raise BootstrapCLIError(
                "The Auth0 identity does not have a verified email."
            )
        # A dry-run must finish before confirmation or database provisioning.
        if dry_run:
            print("\n========== DRY RUN PREVIEW ==========")
            print("OIDC authentication and token validation successful.")
            print(f"SupportFlow user UUID: {user_id}")
            print(f"Verified Auth0 email: {email}")
            print(f"OIDC issuer: {id_issuer}")
            print(f"OIDC subject: {id_subject}")
            print(f"Grant expires at: {expires_at.isoformat()}")
            print("\nDRY RUN COMPLETE.")
            print("No database provisioning was attempted.")
            return None

        # Explicitly confirm the account-to-user association.
        print("\n========== IDENTITY LINK CONFIRMATION ==========")
        print(f"Verified Auth0 email: {email}")
        print(f"SupportFlow user UUID: {user_id}")
        print(
            "\nConfirm that this Auth0 account belongs to "
            "the SupportFlow user shown above."
        )

        confirmation = input("Type LINK to authorize this association: ").strip()

        if confirmation != "LINK":
            raise BootstrapCLIError(
                "Identity association was not confirmed. No operator was provisioned."
            )

        # Provision only after both tokens and the user association pass.
        return await bootstrap_first_platform_operator(
            user_id=user_id,
            issuer=id_issuer,
            subject=id_subject,
            expires_at=expires_at,
            session_factory=async_session_factory,
        )

    finally:
        await engine.dispose()


def main(argv: list[str] | None = None) -> int:
    """Run the interactive first-operator bootstrap command."""

    parser = argparse.ArgumentParser(
        description="Provision the first SupportFlow platform operator."
    )

    parser.add_argument(
        "--user-id",
        required=True,
        type=UUID,
        help="Existing verified SupportFlow user UUID.",
    )

    parser.add_argument(
        "--expires-at",
        required=True,
        type=_parse_expiration,
        help="Grant expiration in ISO-8601 format with timezone.",
    )

    parser.add_argument(
        "--dry-run",
        action="store_true",
        help=(
            "Validate the OIDC identity and preview the bootstrap "
            "without writing to the database."
        ),
    )

    parser.add_argument(
        "--secret-stdin",
        action="store_true",
        help="Read the bootstrap authorization secret from standard input.",
    )

    args = parser.parse_args(argv)

    configured_secret = settings.PLATFORM_OPERATOR_BOOTSTRAP_SECRET

    if configured_secret is None:
        print(
            "Bootstrap secret is not configured.",
            file=sys.stderr,
        )
        return 1

    try:
        if args.secret_stdin:
            supplied_secret = sys.stdin.readline().rstrip("\r\n")

            if not supplied_secret:
                print(
                    "Bootstrap authorization secret was not provided.",
                    file=sys.stderr,
                )
                return 1
        else:
            supplied_secret = getpass.getpass(
                "Bootstrap authorization secret: "
            )

        expected_secret = configured_secret.get_secret_value()

        if not hmac.compare_digest(
            supplied_secret.encode("utf-8"),
            expected_secret.encode("utf-8"),
        ):
            print(
                "Bootstrap authorization failed.",
                file=sys.stderr,
            )
            return 1
            print(
                "Bootstrap authorization failed.",
                file=sys.stderr,
            )
            return 1

        result = asyncio.run(
            _execute_bootstrap(
                user_id=args.user_id,
                expires_at=args.expires_at,
                dry_run=args.dry_run,
            )
        )

        if args.dry_run:
            print("\nDry-run completed successfully. No operator was provisioned.")
            return 0

        if result is None:
            raise BootstrapCLIError(
                "Bootstrap returned no provisioning result."
            )

        identity_id, grant_id = result

    except (EOFError, KeyboardInterrupt):
        print("\nBootstrap cancelled.", file=sys.stderr)
        return 130

    except (
        BootstrapCLIError,
        DeviceAuthorizationFlowError,
        OIDCError,
        OIDCTokenError,
        PlatformOperatorAdminError,
        ValueError,
    ) as exc:
        print(f"Bootstrap failed: {exc}", file=sys.stderr)
        return 1

    except (SQLAlchemyError, OSError, httpx.HTTPError):
        print(
            "Bootstrap failed due to a database, network, or system error.",
            file=sys.stderr,
        )
        return 1

    print("First platform operator provisioned successfully.")
    print(f"Identity ID: {identity_id}")
    print(f"Grant ID: {grant_id}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
