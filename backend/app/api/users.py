"""Reader profile endpoints (``/api/v1/users/me`` and ``/api/v1/users/{username}``)."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

from app.api.auth import CsrfVerifiedSessionDep, CurrentUserDep, ProfileRateLimitDep
from app.api.styles import ReaderProfileServiceDep, StyleOptionResponse
from app.application.reader_profile_service import UNSET, ProfileUpdate
from app.domain.auth import UserRole, UserStatus
from app.domain.reader_profile import (
    ProfileValidationError,
    PublicReaderProfile,
    ReaderProfile,
)

router = APIRouter(prefix="/api/v1/users", tags=["users"])

_NO_STORE_HEADERS = {"Cache-Control": "no-store"}
_PUBLIC_PROFILE_CACHE = {"Cache-Control": "public, max-age=60"}


class ReaderProfileResponse(BaseModel):
    """Authenticated reader's full profile without Keycloak subject or session metadata."""

    id: UUID
    username: str
    display_name: str
    role: UserRole
    status: UserStatus
    handwriting_font: StyleOptionResponse | None
    ink_style: StyleOptionResponse | None
    paper_texture: StyleOptionResponse | None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_domain(cls, profile: ReaderProfile) -> ReaderProfileResponse:
        return cls(
            id=profile.id,
            username=profile.username,
            display_name=profile.display_name,
            role=profile.role,
            status=profile.status,
            handwriting_font=(
                StyleOptionResponse.from_domain(profile.handwriting_font)
                if profile.handwriting_font is not None
                else None
            ),
            ink_style=(
                StyleOptionResponse.from_domain(profile.ink_style)
                if profile.ink_style is not None
                else None
            ),
            paper_texture=(
                StyleOptionResponse.from_domain(profile.paper_texture)
                if profile.paper_texture is not None
                else None
            ),
            created_at=profile.created_at,
            updated_at=profile.updated_at,
        )


class PublicReaderProfileResponse(BaseModel):
    """Minimal public Reader Identity without internal IDs, roles, or account status."""

    username: str
    display_name: str
    handwriting_font: StyleOptionResponse | None
    ink_style: StyleOptionResponse | None
    paper_texture: StyleOptionResponse | None

    @classmethod
    def from_domain(cls, profile: PublicReaderProfile) -> PublicReaderProfileResponse:
        return cls(
            username=profile.username,
            display_name=profile.display_name,
            handwriting_font=(
                StyleOptionResponse.from_domain(profile.handwriting_font)
                if profile.handwriting_font is not None
                else None
            ),
            ink_style=(
                StyleOptionResponse.from_domain(profile.ink_style)
                if profile.ink_style is not None
                else None
            ),
            paper_texture=(
                StyleOptionResponse.from_domain(profile.paper_texture)
                if profile.paper_texture is not None
                else None
            ),
        )


class UpdateMyProfileRequest(BaseModel):
    """Strict partial update payload for ``PATCH /api/v1/users/me``.

    ``extra="forbid"`` rejects mass-assignment attempts (e.g. ``role`` or ``status``).
    """

    model_config = ConfigDict(extra="forbid")

    username: str | None = None
    display_name: str | None = None
    handwriting_font_id: UUID | None = None
    ink_style_id: UUID | None = None
    paper_texture_id: UUID | None = None


@router.get("/me", response_model=ReaderProfileResponse)
async def get_my_profile(
    user: CurrentUserDep,
    service: ReaderProfileServiceDep,
) -> JSONResponse:
    """Return the authenticated reader's current profile and style selections."""
    profile = await service.get_my_profile(user.id)
    payload = ReaderProfileResponse.from_domain(profile)
    return JSONResponse(content=payload.model_dump(mode="json"), headers=_NO_STORE_HEADERS)


@router.patch("/me", response_model=ReaderProfileResponse)
async def update_my_profile(
    body: UpdateMyProfileRequest,
    resolved: CsrfVerifiedSessionDep,
    service: ReaderProfileServiceDep,
    _rate_limit: ProfileRateLimitDep,
) -> JSONResponse:
    """Update the authenticated reader's identity and style preferences (CSRF protected)."""
    provided = body.model_fields_set
    if "username" in provided and body.username is None:
        raise ProfileValidationError("Username cannot be null.")
    if "display_name" in provided and body.display_name is None:
        raise ProfileValidationError("Display name cannot be null.")

    update = ProfileUpdate(
        username=body.username if "username" in provided else UNSET,
        display_name=body.display_name if "display_name" in provided else UNSET,
        handwriting_font_id=(
            body.handwriting_font_id if "handwriting_font_id" in provided else UNSET
        ),
        ink_style_id=body.ink_style_id if "ink_style_id" in provided else UNSET,
        paper_texture_id=body.paper_texture_id if "paper_texture_id" in provided else UNSET,
    )
    updated = await service.update_my_profile(resolved.user.id, update)
    payload = ReaderProfileResponse.from_domain(updated)
    return JSONResponse(content=payload.model_dump(mode="json"), headers=_NO_STORE_HEADERS)


@router.get("/{username}", response_model=PublicReaderProfileResponse)
async def get_public_profile(
    username: str,
    service: ReaderProfileServiceDep,
) -> JSONResponse:
    """Return public Reader Identity for an active reader by username."""
    profile = await service.get_public_profile(username)
    payload = PublicReaderProfileResponse.from_domain(profile)
    return JSONResponse(content=payload.model_dump(mode="json"), headers=_PUBLIC_PROFILE_CACHE)
