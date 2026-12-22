"""Public read and CSRF-protected CRUD endpoints for flat annotation comments."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

from app.api.auth import CommentsRateLimitDep, CsrfVerifiedSessionDep
from app.api.styles import StyleOptionResponse, get_public_read_cache
from app.application.comment_service import CommentService
from app.core.config import get_settings
from app.domain.comments import CommentAuthor, CommentItem

router = APIRouter(prefix="/api/v1", tags=["comments"])

_NO_STORE_HEADERS = {"Cache-Control": "no-store"}


class CommentAuthorResponse(BaseModel):
    """Public visual identity of a comment's author."""

    username: str
    display_name: str
    ink_style: StyleOptionResponse | None

    @classmethod
    def from_domain(cls, author: CommentAuthor) -> CommentAuthorResponse:
        return cls(
            username=author.username,
            display_name=author.display_name,
            ink_style=(
                StyleOptionResponse.from_domain(author.ink_style)
                if author.ink_style is not None
                else None
            ),
        )


class CommentResponse(BaseModel):
    """Serialized visible comment attached directly to an annotation."""

    id: UUID
    annotation_id: UUID
    body: str
    created_at: datetime
    updated_at: datetime
    author: CommentAuthorResponse

    @classmethod
    def from_domain(cls, item: CommentItem) -> CommentResponse:
        return cls(
            id=item.id,
            annotation_id=item.annotation_id,
            body=item.body,
            created_at=item.created_at,
            updated_at=item.updated_at,
            author=CommentAuthorResponse.from_domain(item.author),
        )


class CommentListResponse(BaseModel):
    """Chronologically ordered flat list of visible comments for an annotation."""

    comments: list[CommentResponse]


class CreateCommentRequest(BaseModel):
    """Strict payload for creating a comment on an annotation (blocks mass assignment)."""

    model_config = ConfigDict(extra="forbid")

    body: str


class UpdateCommentRequest(BaseModel):
    """Strict payload for editing a comment body."""

    model_config = ConfigDict(extra="forbid")

    body: str


class DeleteCommentResponse(BaseModel):
    """Confirmation payload after soft-deleting a comment."""

    status: str


def get_comment_service(request: Request) -> CommentService:
    """Resolve or lazily initialize ``CommentService`` on ``app.state``."""
    service: CommentService | None = getattr(request.app.state, "comment_service", None)
    if service is None:
        from app.infrastructure.comment_repository import PostgresCommentRepository
        from app.infrastructure.database import create_async_db_engine

        settings = get_settings()
        engine = getattr(request.app.state, "db_engine", None)
        if engine is None:
            engine = create_async_db_engine(settings.database_url)
            request.app.state.db_engine = engine

        service = CommentService(
            repository=PostgresCommentRepository(engine),
            cache=get_public_read_cache(request),
        )
        request.app.state.comment_service = service
    return service


CommentServiceDep = Annotated[CommentService, Depends(get_comment_service)]


@router.get(
    "/annotations/{annotation_id}/comments",
    response_model=CommentListResponse,
)
async def list_annotation_comments(
    annotation_id: UUID,
    service: CommentServiceDep,
) -> CommentListResponse:
    """Return visible flat comments for an active annotation."""
    comments = await service.list_annotation_comments(annotation_id)
    return CommentListResponse(
        comments=[CommentResponse.from_domain(item) for item in comments]
    )


@router.post(
    "/annotations/{annotation_id}/comments",
    response_model=CommentResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_comment(
    annotation_id: UUID,
    body: CreateCommentRequest,
    resolved: CsrfVerifiedSessionDep,
    service: CommentServiceDep,
    _rate_limit: CommentsRateLimitDep,
) -> JSONResponse:
    """Create a direct comment on an active annotation."""
    created = await service.create_comment(
        resolved.user,
        annotation_id,
        body=body.body,
    )
    payload = CommentResponse.from_domain(created)
    return JSONResponse(
        status_code=status.HTTP_201_CREATED,
        content=payload.model_dump(mode="json"),
        headers=_NO_STORE_HEADERS,
    )


@router.patch("/comments/{comment_id}", response_model=CommentResponse)
async def update_comment(
    comment_id: UUID,
    body: UpdateCommentRequest,
    resolved: CsrfVerifiedSessionDep,
    service: CommentServiceDep,
) -> JSONResponse:
    """Edit the prose body of the owner's active visible comment."""
    updated = await service.update_comment(resolved.user, comment_id, body=body.body)
    payload = CommentResponse.from_domain(updated)
    return JSONResponse(content=payload.model_dump(mode="json"), headers=_NO_STORE_HEADERS)


@router.delete("/comments/{comment_id}", response_model=DeleteCommentResponse)
async def delete_comment(
    comment_id: UUID,
    resolved: CsrfVerifiedSessionDep,
    service: CommentServiceDep,
) -> JSONResponse:
    """Soft-delete an active comment (owner or ADMIN)."""
    await service.delete_comment(resolved.user, comment_id)
    return JSONResponse(content={"status": "deleted"}, headers=_NO_STORE_HEADERS)
