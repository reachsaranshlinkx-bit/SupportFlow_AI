"""Platform operator API endpoints."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from app.api.deps import (
    PlatformOperatorContext,
    get_current_platform_operator,
    require_platform_permission,
)
from app.db.session import async_session_factory
from app.models.platform_operator import PlatformOperatorPermission
from app.services.platform_operator_admin import (
    PlatformOperatorConflictError,
    PlatformOperatorGrantConflictError,
    PlatformOperatorGrantNotFoundError,
    PlatformOperatorIdentityNotFoundError,
    PlatformOperatorUserUnavailableError,
    SessionFactory,
    create_platform_operator_grant,
    list_platform_operators,
    revoke_platform_operator_grant,
    set_platform_operator_identity_disabled,
    update_platform_operator_grant,
)

router = APIRouter()

_require_operators_manage = require_platform_permission(
    PlatformOperatorPermission.OPERATORS_MANAGE
)


def get_platform_operator_session_factory() -> SessionFactory:
    """Return the async session factory used by operator admin endpoints."""

    return async_session_factory


class PlatformOperatorMeResponse(BaseModel):
    """Public profile fields for the authenticated platform operator."""

    user_id: uuid.UUID
    email: str
    full_name: str


class PlatformOperatorIdentityResponse(BaseModel):
    """Public metadata for a provisioned platform operator identity."""

    id: uuid.UUID
    user_id: uuid.UUID
    issuer: str
    subject: str
    last_seen_at: datetime | None
    disabled_at: datetime | None
    created_at: datetime
    updated_at: datetime


class PlatformOperatorGrantResponse(BaseModel):
    """Public metadata for a platform operator permission grant."""

    id: uuid.UUID
    user_id: uuid.UUID
    permission: str
    granted_by_user_id: uuid.UUID
    granted_at: datetime
    expires_at: datetime
    revoked_at: datetime | None
    revoked_by_user_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


class PlatformOperatorListItemResponse(BaseModel):
    """Summary of a platform operator, its identities, and its grants."""

    user_id: uuid.UUID
    email: str
    full_name: str
    is_active: bool
    identities: list[PlatformOperatorIdentityResponse]
    grants: list[PlatformOperatorGrantResponse]


class PlatformOperatorListResponse(BaseModel):
    """Response payload for listing platform operators."""

    operators: list[PlatformOperatorListItemResponse]


class LinkPlatformOperatorIdentityRequest(BaseModel):
    """Request payload for linking a verified OIDC identity to a user."""

    user_id: uuid.UUID
    identity_proof_token: str = Field(min_length=1)


class PlatformOperatorIdentityActionResponse(BaseModel):
    """Response payload for identity mutation endpoints."""

    identity_id: uuid.UUID


class UpdatePlatformOperatorIdentityRequest(BaseModel):
    """Request payload for disabling or re-enabling an operator identity."""

    disabled: bool


class CreatePlatformOperatorGrantRequest(BaseModel):
    """Request payload for creating or renewing a platform permission grant."""

    user_id: uuid.UUID
    permission: PlatformOperatorPermission
    expires_at: datetime


class UpdatePlatformOperatorGrantRequest(BaseModel):
    """Request payload for updating a platform permission grant expiration."""

    expires_at: datetime


class PlatformOperatorGrantActionResponse(BaseModel):
    """Response payload for grant mutation endpoints."""

    grant_id: uuid.UUID


@router.get(
    "/operators/me",
    response_model=PlatformOperatorMeResponse,
    summary="Get the authenticated platform operator profile",
)
async def read_current_platform_operator(
    context: Annotated[
        PlatformOperatorContext,
        Depends(get_current_platform_operator),
    ],
) -> PlatformOperatorMeResponse:
    """Return the profile of the authenticated platform operator."""

    return PlatformOperatorMeResponse(
        user_id=context.user.id,
        email=context.user.email,
        full_name=context.user.full_name,
    )


@router.get(
    "/operators",
    response_model=PlatformOperatorListResponse,
    summary="List platform operators, identities, and grants",
)
async def read_platform_operators(
    _context: Annotated[
        PlatformOperatorContext,
        Depends(_require_operators_manage),
    ],
    session_factory: Annotated[
        SessionFactory,
        Depends(get_platform_operator_session_factory),
    ],
) -> PlatformOperatorListResponse:
    """List all provisioned platform operators with their identities and grants."""

    records = await list_platform_operators(session_factory=session_factory)
    return PlatformOperatorListResponse(
        operators=[
            PlatformOperatorListItemResponse(
                user_id=record.user_id,
                email=record.email,
                full_name=record.full_name,
                is_active=record.is_active,
                identities=[
                    PlatformOperatorIdentityResponse(
                        id=identity.id,
                        user_id=identity.user_id,
                        issuer=identity.issuer,
                        subject=identity.subject,
                        last_seen_at=identity.last_seen_at,
                        disabled_at=identity.disabled_at,
                        created_at=identity.created_at,
                        updated_at=identity.updated_at,
                    )
                    for identity in record.identities
                ],
                grants=[
                    PlatformOperatorGrantResponse(
                        id=grant.id,
                        user_id=grant.user_id,
                        permission=grant.permission,
                        granted_by_user_id=grant.granted_by_user_id,
                        granted_at=grant.granted_at,
                        expires_at=grant.expires_at,
                        revoked_at=grant.revoked_at,
                        revoked_by_user_id=grant.revoked_by_user_id,
                        created_at=grant.created_at,
                        updated_at=grant.updated_at,
                    )
                    for grant in record.grants
                ],
            )
            for record in records
        ]
    )


@router.post(
    "/operators/identities",
    response_model=PlatformOperatorIdentityActionResponse,
    status_code=status.HTTP_501_NOT_IMPLEMENTED,
    summary="Link a verified external OIDC identity to a SupportFlow user (disabled)",
)
async def create_platform_operator_identity_endpoint(
    _payload: LinkPlatformOperatorIdentityRequest,
    _context: Annotated[
        PlatformOperatorContext,
        Depends(_require_operators_manage),
    ],
) -> PlatformOperatorIdentityActionResponse:
    """Reject identity linking until challenge-bound OIDC enrollment is implemented."""

    raise HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail=(
            "Platform operator identity linking is disabled until a "
            "challenge-bound OIDC enrollment flow is implemented."
        ),
    )


@router.patch(
    "/operators/identities/{identity_id}",
    response_model=PlatformOperatorIdentityActionResponse,
    summary="Disable or re-enable a platform operator identity",
)
async def update_platform_operator_identity_endpoint(
    identity_id: uuid.UUID,
    payload: UpdatePlatformOperatorIdentityRequest,
    context: Annotated[
        PlatformOperatorContext,
        Depends(_require_operators_manage),
    ],
    session_factory: Annotated[
        SessionFactory,
        Depends(get_platform_operator_session_factory),
    ],
) -> PlatformOperatorIdentityActionResponse:
    """Disable or re-enable a provisioned platform operator identity."""

    try:
        updated_id = await set_platform_operator_identity_disabled(
            identity_id=identity_id,
            actor_user_id=context.user.id,
            disabled=payload.disabled,
            session_factory=session_factory,
        )
    except PlatformOperatorIdentityNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except PlatformOperatorConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except PlatformOperatorUserUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc

    return PlatformOperatorIdentityActionResponse(identity_id=updated_id)


@router.post(
    "/operators/grants",
    response_model=PlatformOperatorGrantActionResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create or renew a platform operator permission grant",
)
async def create_platform_operator_grant_endpoint(
    payload: CreatePlatformOperatorGrantRequest,
    context: Annotated[
        PlatformOperatorContext,
        Depends(_require_operators_manage),
    ],
    session_factory: Annotated[
        SessionFactory,
        Depends(get_platform_operator_session_factory),
    ],
) -> PlatformOperatorGrantActionResponse:
    """Create a new grant or renew an expired/revoked grant."""

    try:
        grant_id = await create_platform_operator_grant(
            user_id=payload.user_id,
            actor_user_id=context.user.id,
            permission=payload.permission,
            expires_at=payload.expires_at,
            session_factory=session_factory,
        )
    except (
        PlatformOperatorUserUnavailableError,
        PlatformOperatorIdentityNotFoundError,
    ) as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except PlatformOperatorGrantConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    return PlatformOperatorGrantActionResponse(grant_id=grant_id)


@router.patch(
    "/operators/grants/{grant_id}",
    response_model=PlatformOperatorGrantActionResponse,
    summary="Update a platform operator permission grant expiration",
)
async def update_platform_operator_grant_endpoint(
    grant_id: uuid.UUID,
    payload: UpdatePlatformOperatorGrantRequest,
    context: Annotated[
        PlatformOperatorContext,
        Depends(_require_operators_manage),
    ],
    session_factory: Annotated[
        SessionFactory,
        Depends(get_platform_operator_session_factory),
    ],
) -> PlatformOperatorGrantActionResponse:
    """Update the expiration timestamp of an active platform permission grant."""

    try:
        updated_id = await update_platform_operator_grant(
            grant_id=grant_id,
            actor_user_id=context.user.id,
            expires_at=payload.expires_at,
            session_factory=session_factory,
        )
    except (
        PlatformOperatorGrantNotFoundError,
        PlatformOperatorUserUnavailableError,
    ) as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except PlatformOperatorGrantConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    return PlatformOperatorGrantActionResponse(grant_id=updated_id)


@router.post(
    "/operators/grants/{grant_id}/revoke",
    response_model=PlatformOperatorGrantActionResponse,
    summary="Revoke a platform operator permission grant",
)
async def revoke_platform_operator_grant_endpoint(
    grant_id: uuid.UUID,
    context: Annotated[
        PlatformOperatorContext,
        Depends(_require_operators_manage),
    ],
    session_factory: Annotated[
        SessionFactory,
        Depends(get_platform_operator_session_factory),
    ],
) -> PlatformOperatorGrantActionResponse:
    """Revoke a platform operator permission grant (idempotent)."""

    try:
        revoked_id = await revoke_platform_operator_grant(
            grant_id=grant_id,
            actor_user_id=context.user.id,
            session_factory=session_factory,
        )
    except (
        PlatformOperatorGrantNotFoundError,
        PlatformOperatorUserUnavailableError,
    ) as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except PlatformOperatorGrantConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    return PlatformOperatorGrantActionResponse(grant_id=revoked_id)


__all__ = [
    "CreatePlatformOperatorGrantRequest",
    "LinkPlatformOperatorIdentityRequest",
    "PlatformOperatorGrantActionResponse",
    "PlatformOperatorGrantResponse",
    "PlatformOperatorIdentityActionResponse",
    "PlatformOperatorIdentityResponse",
    "PlatformOperatorListItemResponse",
    "PlatformOperatorListResponse",
    "PlatformOperatorMeResponse",
    "UpdatePlatformOperatorGrantRequest",
    "UpdatePlatformOperatorIdentityRequest",
    "get_platform_operator_session_factory",
    "router",
]
