"""SupportFlow Local Development-Only First User Bootstrap CLI.

Provisions the first registered development user in `supportflow_dev` without
weakening production authentication, verification dependencies, or workspace RBAC.

Mandatory security guards:
1. settings.is_production must be False.
2. settings.ENVIRONMENT must be exactly 'development'.
3. Configured database name and active PostgreSQL `SELECT current_database()`
   must both strictly equal 'supportflow_dev'.
4. Target user must exist, not be soft-deleted, and have is_active=True.
5. Passwords are never accepted via CLI args, logged, or stored in plaintext.
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import logging
import sys
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final

from sqlalchemy import func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import DISALLOWED_PRODUCTION_DATABASES, Settings
from app.core.config import settings as default_settings
from app.core.security import get_password_hash
from app.db.session import async_session_factory
from app.models.membership import MembershipStatus, WorkspaceMembership, WorkspaceRole
from app.models.token import RefreshToken
from app.models.user import User
from app.models.workspace import Workspace
from app.schemas.auth import UserRegisterRequest
from app.schemas.workspace import WorkspaceCreateRequest

logger = logging.getLogger("supportflow.cli.bootstrap")

ALLOWED_DEV_DATABASE: Final[str] = "supportflow_dev"
FORBIDDEN_BOOTSTRAP_DATABASES: Final[frozenset[str]] = (
    DISALLOWED_PRODUCTION_DATABASES
    | frozenset({"supportflow", "supportflow_prod", "supportflow_staging"})
) - frozenset({ALLOWED_DEV_DATABASE})

DEFAULT_WORKSPACE_NAME: Final[str] = "SupportFlow Dev"
DEFAULT_WORKSPACE_SLUG: Final[str] = "supportflow-dev"


class BootstrapError(RuntimeError):
    """Raised when a security guard, validation check, or bootstrap invariant fails."""


@dataclass(frozen=True)
class BootstrapResult:
    """Sanitized result summary of a bootstrap execution (contains zero PII/secrets)."""

    user_id: uuid.UUID
    verified_changed: bool
    password_rotated: bool
    workspace_id: uuid.UUID
    workspace_slug: str
    workspace_created: bool
    membership_created: bool


def validate_development_settings(settings_obj: Settings) -> None:
    """Enforce strict configuration guards before connecting to any database."""
    if settings_obj.is_production:
        raise BootstrapError(
            "Security guard failure: development bootstrap is strictly forbidden when is_production is True."
        )

    env_normalized = (settings_obj.ENVIRONMENT or "").strip().lower()
    if env_normalized != "development":
        raise BootstrapError(
            f"Security guard failure: ENVIRONMENT must be 'development', got '{settings_obj.ENVIRONMENT}'."
        )

    db_url = settings_obj.get_database_url()
    configured_db = (db_url.database or "").strip().lower()
    if (
        configured_db in FORBIDDEN_BOOTSTRAP_DATABASES
        or configured_db != ALLOWED_DEV_DATABASE
    ):
        raise BootstrapError(
            f"Security guard failure: configured database '{db_url.database}' is not permitted. "
            f"Bootstrap only allows '{ALLOWED_DEV_DATABASE}'."
        )


async def verify_active_database(session: AsyncSession) -> str:
    """Verify the actual database catalog on the active SQLAlchemy connection."""
    result = await session.execute(text("SELECT current_database();"))
    current_db = result.scalar_one_or_none()

    if not isinstance(current_db, str) or not current_db.strip():
        raise BootstrapError(
            "Security guard failure: could not determine active database via current_database()."
        )

    normalized_db = current_db.strip().lower()
    if (
        normalized_db in FORBIDDEN_BOOTSTRAP_DATABASES
        or normalized_db != ALLOWED_DEV_DATABASE
    ):
        raise BootstrapError(
            f"Security guard failure: active connection database '{current_db}' is forbidden. "
            f"Expected '{ALLOWED_DEV_DATABASE}'."
        )

    return normalized_db


def validate_password_policy(password: str) -> str:
    """Validate a password against the project's canonical registration password policy."""
    if not isinstance(password, str) or not password:
        raise BootstrapError("Password cannot be empty.")
    try:
        return UserRegisterRequest.validate_password(password)
    except ValueError as exc:
        raise BootstrapError(f"Password policy violation: {exc}") from exc


def prompt_new_password(
    prompt_fn: Callable[[str], str] = getpass.getpass,
) -> str:
    """Interactively prompt for and validate a replacement password using getpass."""
    new_password = prompt_fn("Enter new development password: ")
    confirm_password = prompt_fn("Confirm new development password: ")

    if new_password != confirm_password:
        raise BootstrapError("Password confirmation does not match.")

    return validate_password_policy(new_password)


async def _find_eligible_user(session: AsyncSession, email: str) -> User:
    """Resolve an existing, active, non-deleted user by normalized email."""
    if not isinstance(email, str) or not email.strip():
        raise BootstrapError("User email must be a non-empty string.")

    normalized_email = email.strip().lower()
    stmt = select(User).where(func.lower(User.email) == normalized_email)
    user = (await session.execute(stmt)).scalar_one_or_none()

    if user is None:
        raise BootstrapError("Target user does not exist.")
    if user.deleted_at is not None:
        raise BootstrapError(
            "Target user account is soft-deleted and ineligible for bootstrap."
        )
    if not user.is_active:
        raise BootstrapError(
            "Target user account is inactive and ineligible for bootstrap."
        )

    return user


async def _ensure_workspace_and_owner_membership(
    session: AsyncSession,
    *,
    user: User,
    workspace_name: str,
    workspace_slug: str,
    now: datetime,
) -> tuple[Workspace, bool, bool]:
    """Idempotently provision the workspace and active OWNER membership for user."""
    try:
        ws_req = WorkspaceCreateRequest(name=workspace_name, slug=workspace_slug)
    except Exception as exc:
        raise BootstrapError(f"Invalid workspace configuration: {exc}") from exc

    ws_stmt = select(Workspace).where(func.lower(Workspace.slug) == ws_req.slug.lower())
    existing_workspace = (await session.execute(ws_stmt)).scalar_one_or_none()

    if existing_workspace is not None:
        if existing_workspace.deleted_at is not None:
            raise BootstrapError(
                f"Workspace slug '{ws_req.slug}' exists but is soft-deleted."
            )

        mem_stmt = select(WorkspaceMembership).where(
            WorkspaceMembership.workspace_id == existing_workspace.id
        )
        memberships = (await session.execute(mem_stmt)).scalars().all()

        user_membership = next((m for m in memberships if m.user_id == user.id), None)
        other_owner = next(
            (
                m
                for m in memberships
                if m.user_id != user.id
                and m.role == WorkspaceRole.OWNER
                and m.status == MembershipStatus.ACTIVE
            ),
            None,
        )

        if other_owner is not None:
            raise BootstrapError(
                f"Workspace slug '{ws_req.slug}' already exists and is owned by another user."
            )

        if user_membership is None:
            raise BootstrapError(
                f"Workspace slug '{ws_req.slug}' already exists without an active owner membership for this user."
            )

        if (
            user_membership.role != WorkspaceRole.OWNER
            or user_membership.status != MembershipStatus.ACTIVE
        ):
            raise BootstrapError(
                f"User has an existing conflicting membership in workspace '{ws_req.slug}' "
                f"(role={user_membership.role}, status={user_membership.status}); refusing to alter ownership."
            )

        return existing_workspace, False, False

    workspace = Workspace(
        name=ws_req.name,
        slug=ws_req.slug,
    )
    session.add(workspace)
    await session.flush()

    membership = WorkspaceMembership(
        workspace_id=workspace.id,
        user_id=user.id,
        role=WorkspaceRole.OWNER,
        status=MembershipStatus.ACTIVE,
        joined_at=now,
    )
    session.add(membership)
    return workspace, True, True


async def bootstrap_development_account(
    session: AsyncSession,
    *,
    email: str,
    workspace_name: str = DEFAULT_WORKSPACE_NAME,
    workspace_slug: str = DEFAULT_WORKSPACE_SLUG,
    settings_obj: Settings | None = None,
    password_provider: Callable[[], str] | None = None,
) -> BootstrapResult:
    """Verify an existing development user and provision their first OWNER workspace.

    Executes atomically within a single database transaction and rolls back all
    mutations if any guard, lookup, or constraint fails.
    """
    cfg = settings_obj or default_settings

    try:
        validate_development_settings(cfg)
        await verify_active_database(session)

        user = await _find_eligible_user(session, email)

        verified_changed = False
        if not user.is_verified:
            user.is_verified = True
            verified_changed = True

        password_rotated = False
        if password_provider is not None:
            new_password = password_provider()
            validated_password = validate_password_policy(new_password)
            user.hashed_password = get_password_hash(validated_password)
            # Revoke existing active refresh tokens when rotating credentials
            await session.execute(
                update(RefreshToken)
                .where(
                    RefreshToken.user_id == user.id,
                    RefreshToken.is_revoked.is_(False),
                )
                .values(is_revoked=True)
            )
            password_rotated = True

        now = datetime.now(UTC)
        (
            workspace,
            workspace_created,
            membership_created,
        ) = await _ensure_workspace_and_owner_membership(
            session,
            user=user,
            workspace_name=workspace_name,
            workspace_slug=workspace_slug,
            now=now,
        )

        await session.commit()

        logger.info(
            "Development bootstrap completed (user_id=%s, verified_changed=%s, "
            "password_rotated=%s, workspace_id=%s, workspace_slug=%s, "
            "workspace_created=%s, membership_created=%s).",
            user.id,
            verified_changed,
            password_rotated,
            workspace.id,
            workspace.slug,
            workspace_created,
            membership_created,
        )

        return BootstrapResult(
            user_id=user.id,
            verified_changed=verified_changed,
            password_rotated=password_rotated,
            workspace_id=workspace.id,
            workspace_slug=workspace.slug,
            workspace_created=workspace_created,
            membership_created=membership_created,
        )
    except Exception:
        await session.rollback()
        raise


def build_arg_parser() -> argparse.ArgumentParser:
    """Construct CLI parser without accepting any plaintext password argument."""
    parser = argparse.ArgumentParser(
        prog="python -m app.cli.bootstrap",
        description=(
            "Development-only CLI to verify an existing user and provision their first "
            "SupportFlow workspace in supportflow_dev."
        ),
    )
    parser.add_argument(
        "--email",
        required=True,
        help="Registered user email address to verify and assign as workspace owner.",
    )
    parser.add_argument(
        "--workspace-name",
        default=DEFAULT_WORKSPACE_NAME,
        help=f"Workspace display name (default: '{DEFAULT_WORKSPACE_NAME}').",
    )
    parser.add_argument(
        "--workspace-slug",
        default=DEFAULT_WORKSPACE_SLUG,
        help=f"URL-safe workspace slug (default: '{DEFAULT_WORKSPACE_SLUG}').",
    )
    parser.add_argument(
        "--rotate-password",
        action="store_true",
        help="Interactively rotate the user's password via hidden getpass prompt.",
    )
    return parser


async def _run_from_args(args: argparse.Namespace) -> BootstrapResult:
    """Run bootstrap against the configured async_session_factory."""
    validate_development_settings(default_settings)
    password_provider = prompt_new_password if args.rotate_password else None

    async with async_session_factory() as session:
        try:
            return await bootstrap_development_account(
                session,
                email=args.email,
                workspace_name=args.workspace_name,
                workspace_slug=args.workspace_slug,
                settings_obj=default_settings,
                password_provider=password_provider,
            )
        except IntegrityError as exc:
            raise BootstrapError(
                f"Database constraint violation during bootstrap: {type(exc).__name__}"
            ) from exc


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint returning process exit code."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    try:
        result = asyncio.run(_run_from_args(args))
    except BootstrapError as exc:
        logger.error("Bootstrap aborted: %s", exc)
        return 1
    except KeyboardInterrupt:
        logger.error("Bootstrap cancelled by user.")
        return 130
    except Exception as exc:  # noqa: BLE001
        logger.error("Unexpected bootstrap failure: %s", type(exc).__name__)
        return 1

    print(
        f"Bootstrap succeeded: user_id={result.user_id} "
        f"workspace_id={result.workspace_id} slug={result.workspace_slug} "
        f"verified_changed={result.verified_changed} "
        f"workspace_created={result.workspace_created} "
        f"membership_created={result.membership_created} "
        f"password_rotated={result.password_rotated}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
