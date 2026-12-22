"""Administrator-only moderation and audit endpoints (``/api/v1/admin/*``)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Body, Depends, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

from app.api.auth import AdminCsrfSessionDep, AdminRateLimitDep, AdminUserDep
from app.api.styles import get_public_read_cache
from app.application.moderation_service import ModerationService
from app.core.config import get_settings
from app.domain.annotations import AnnotationKind
from app.domain.auth import UserRole, UserStatus
from app.domain.comments import ModerationStatus
from app.domain.moderation import (
    DEFAULT_ADMIN_PAGE_LIMIT,
    MAX_ADMIN_PAGE_LIMIT,
    AdminAnnotationSummary,
    AdminCommentSummary,
    AdminUserSummary,
    AuditEventSummary,
    CommentStatusFilter,
    UserRoleFilter,
    UserStatusFilter,
)

router = APIRouter(prefix="/api/v1/admin", tags=["admin"])

_NO_STORE_HEADERS = {"Cache-Control": "no-store"}


class AdminCommentResponse(BaseModel):
    """Moderatable comment entry with passage snippet and author metadata."""

    id: UUID
    annotation_id: UUID
    body: str
    moderation_status: ModerationStatus
    selected_text: str
    author_id: UUID
    author_username: str
    author_display_name: str
    author_status: UserStatus
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_domain(cls, item: AdminCommentSummary) -> AdminCommentResponse:
        return cls(
            id=item.id,
            annotation_id=item.annotation_id,
            body=item.body,
            moderation_status=item.moderation_status,
            selected_text=item.selected_text,
            author_id=item.author_id,
            author_username=item.author_username,
            author_display_name=item.author_display_name,
            author_status=item.author_status,
            created_at=item.created_at,
            updated_at=item.updated_at,
        )


class AdminCommentListResponse(BaseModel):
    """Paginated list of comments for moderation."""

    items: list[AdminCommentResponse]
    total: int
    limit: int
    offset: int


class AdminAnnotationResponse(BaseModel):
    """Active annotation entry for administrative review."""

    id: UUID
    paragraph_id: UUID
    kind: AnnotationKind
    selected_text: str
    body: str | None
    author_id: UUID
    author_username: str
    author_display_name: str
    author_status: UserStatus
    comment_count: int
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_domain(cls, item: AdminAnnotationSummary) -> AdminAnnotationResponse:
        return cls(
            id=item.id,
            paragraph_id=item.paragraph_id,
            kind=item.kind,
            selected_text=item.selected_text,
            body=item.body,
            author_id=item.author_id,
            author_username=item.author_username,
            author_display_name=item.author_display_name,
            author_status=item.author_status,
            comment_count=item.comment_count,
            created_at=item.created_at,
            updated_at=item.updated_at,
        )


class AdminAnnotationListResponse(BaseModel):
    """Paginated list of active annotations."""

    items: list[AdminAnnotationResponse]
    total: int
    limit: int
    offset: int


class AdminUserResponse(BaseModel):
    """Application user account summary without Keycloak subjects or secrets."""

    id: UUID
    username: str
    display_name: str
    role: UserRole
    status: UserStatus
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_domain(cls, item: AdminUserSummary) -> AdminUserResponse:
        return cls(
            id=item.id,
            username=item.username,
            display_name=item.display_name,
            role=item.role,
            status=item.status,
            created_at=item.created_at,
            updated_at=item.updated_at,
        )


class AdminUserListResponse(BaseModel):
    """Paginated list of application users."""

    items: list[AdminUserResponse]
    total: int
    limit: int
    offset: int


class AuditEventResponse(BaseModel):
    """Read-only audit event record."""

    id: UUID
    actor_user_id: UUID | None
    actor_username: str | None
    action: str
    target_type: str
    target_id: UUID | None
    metadata: dict[str, object] | None
    created_at: datetime

    @classmethod
    def from_domain(cls, item: AuditEventSummary) -> AuditEventResponse:
        return cls(
            id=item.id,
            actor_user_id=item.actor_user_id,
            actor_username=item.actor_username,
            action=item.action,
            target_type=item.target_type,
            target_id=item.target_id,
            metadata=item.metadata,
            created_at=item.created_at,
        )


class AuditEventListResponse(BaseModel):
    """Paginated list of append-only audit events."""

    items: list[AuditEventResponse]
    total: int
    limit: int
    offset: int


class ModerateCommentRequest(BaseModel):
    """Strict payload to hide or restore an active comment."""

    model_config = ConfigDict(extra="forbid")

    moderation_status: ModerationStatus
    reason: str | None = None


class AdminDeleteAnnotationRequest(BaseModel):
    """Optional strict payload carrying an internal moderation reason."""

    model_config = ConfigDict(extra="forbid")

    reason: str | None = None


class UpdateUserStatusRequest(BaseModel):
    """Strict payload to suspend or reactivate an application user."""

    model_config = ConfigDict(extra="forbid")

    status: UserStatus
    reason: str | None = None


class UpdateUserRoleRequest(BaseModel):
    """Strict payload to change an application user's role."""

    model_config = ConfigDict(extra="forbid")

    role: UserRole
    reason: str | None = None


class AdminDeleteResponse(BaseModel):
    """Confirmation payload after soft-deleting an annotation."""

    status: str


def get_moderation_service(request: Request) -> ModerationService:
    """Resolve or lazily initialize ``ModerationService`` on ``app.state``."""
    service: ModerationService | None = getattr(request.app.state, "moderation_service", None)
    if service is None:
        from app.infrastructure.database import create_async_db_engine
        from app.infrastructure.moderation_repository import PostgresModerationRepository
        from app.infrastructure.session_store import RedisSessionStore

        settings = get_settings()
        engine = getattr(request.app.state, "db_engine", None)
        if engine is None:
            engine = create_async_db_engine(settings.database_url)
            request.app.state.db_engine = engine

        session_store = getattr(request.app.state, "session_store", None)
        if session_store is None:
            session_store = RedisSessionStore(
                redis_url=settings.redis_url,
                absolute_timeout_seconds=settings.session_absolute_timeout_seconds,
                timeout_seconds=settings.probe_timeout_seconds,
            )
            request.app.state.session_store = session_store

        service = ModerationService(
            repository=PostgresModerationRepository(engine),
            session_revoker=session_store,
            cache=get_public_read_cache(request),
        )
        request.app.state.moderation_service = service
    return service


ModerationServiceDep = Annotated[ModerationService, Depends(get_moderation_service)]


def _no_store_json(payload: BaseModel) -> JSONResponse:
    return JSONResponse(content=payload.model_dump(mode="json"), headers=_NO_STORE_HEADERS)


@router.get("/comments", response_model=AdminCommentListResponse)
async def list_admin_comments(
    _admin: AdminUserDep,
    service: ModerationServiceDep,
    status_filter: Annotated[CommentStatusFilter, Query(alias="status")] = "all",
    limit: Annotated[int, Query(ge=1, le=MAX_ADMIN_PAGE_LIMIT)] = DEFAULT_ADMIN_PAGE_LIMIT,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> JSONResponse:
    """List active comments for moderation with optional visibility filter."""
    page = await service.list_comments(status_filter=status_filter, limit=limit, offset=offset)
    payload = AdminCommentListResponse(
        items=[AdminCommentResponse.from_domain(i) for i in page.items],
        total=page.total,
        limit=page.limit,
        offset=page.offset,
    )
    return _no_store_json(payload)


@router.patch("/comments/{comment_id}/moderation", response_model=AdminCommentResponse)
async def moderate_comment(
    comment_id: UUID,
    body: ModerateCommentRequest,
    resolved: AdminCsrfSessionDep,
    service: ModerationServiceDep,
    _rate_limit: AdminRateLimitDep,
) -> JSONResponse:
    """Hide or restore an active comment with audit logging."""
    updated = await service.set_comment_moderation_status(
        resolved.user,
        comment_id,
        moderation_status=body.moderation_status,
        reason=body.reason,
    )
    return _no_store_json(AdminCommentResponse.from_domain(updated))


@router.get("/annotations", response_model=AdminAnnotationListResponse)
async def list_admin_annotations(
    _admin: AdminUserDep,
    service: ModerationServiceDep,
    limit: Annotated[int, Query(ge=1, le=MAX_ADMIN_PAGE_LIMIT)] = DEFAULT_ADMIN_PAGE_LIMIT,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> JSONResponse:
    """List recent active annotations for administrative review."""
    page = await service.list_annotations(limit=limit, offset=offset)
    payload = AdminAnnotationListResponse(
        items=[AdminAnnotationResponse.from_domain(i) for i in page.items],
        total=page.total,
        limit=page.limit,
        offset=page.offset,
    )
    return _no_store_json(payload)


@router.delete("/annotations/{annotation_id}", response_model=AdminDeleteResponse)
async def admin_delete_annotation(
    annotation_id: UUID,
    resolved: AdminCsrfSessionDep,
    service: ModerationServiceDep,
    _rate_limit: AdminRateLimitDep,
    body: Annotated[AdminDeleteAnnotationRequest | None, Body()] = None,
) -> JSONResponse:
    """Soft-delete an active annotation from the moderation panel."""
    await service.delete_annotation(
        resolved.user,
        annotation_id,
        reason=body.reason if body is not None else None,
    )
    return _no_store_json(AdminDeleteResponse(status="deleted"))


@router.get("/users", response_model=AdminUserListResponse)
async def list_admin_users(
    _admin: AdminUserDep,
    service: ModerationServiceDep,
    q: Annotated[str | None, Query(max_length=80)] = None,
    status_filter: Annotated[UserStatusFilter, Query(alias="status")] = "all",
    role_filter: Annotated[UserRoleFilter, Query(alias="role")] = "all",
    limit: Annotated[int, Query(ge=1, le=MAX_ADMIN_PAGE_LIMIT)] = DEFAULT_ADMIN_PAGE_LIMIT,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> JSONResponse:
    """List and search application users without exposing Keycloak subjects."""
    page = await service.list_users(
        query=q,
        status_filter=status_filter,
        role_filter=role_filter,
        limit=limit,
        offset=offset,
    )
    payload = AdminUserListResponse(
        items=[AdminUserResponse.from_domain(i) for i in page.items],
        total=page.total,
        limit=page.limit,
        offset=page.offset,
    )
    return _no_store_json(payload)


@router.patch("/users/{user_id}/status", response_model=AdminUserResponse)
async def update_user_status(
    user_id: UUID,
    body: UpdateUserStatusRequest,
    resolved: AdminCsrfSessionDep,
    service: ModerationServiceDep,
    _rate_limit: AdminRateLimitDep,
) -> JSONResponse:
    """Suspend (revoking sessions) or reactivate an application user."""
    updated = await service.set_user_status(
        resolved.user,
        user_id,
        next_status=body.status,
        reason=body.reason,
    )
    return _no_store_json(AdminUserResponse.from_domain(updated))


@router.patch("/users/{user_id}/role", response_model=AdminUserResponse)
async def update_user_role(
    user_id: UUID,
    body: UpdateUserRoleRequest,
    resolved: AdminCsrfSessionDep,
    service: ModerationServiceDep,
    _rate_limit: AdminRateLimitDep,
) -> JSONResponse:
    """Change an application user's role between READER and ADMIN."""
    updated = await service.set_user_role(
        resolved.user,
        user_id,
        next_role=body.role,
        reason=body.reason,
    )
    return _no_store_json(AdminUserResponse.from_domain(updated))


@router.get("/audit-events", response_model=AuditEventListResponse)
async def list_audit_events(
    _admin: AdminUserDep,
    service: ModerationServiceDep,
    action: Annotated[str | None, Query(max_length=80)] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_ADMIN_PAGE_LIMIT)] = DEFAULT_ADMIN_PAGE_LIMIT,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> JSONResponse:
    """List append-only audit events in reverse chronological order."""
    page = await service.list_audit_events(action_filter=action, limit=limit, offset=offset)
    payload = AuditEventListResponse(
        items=[AuditEventResponse.from_domain(i) for i in page.items],
        total=page.total,
        limit=page.limit,
        offset=page.offset,
    )
    return _no_store_json(payload)
