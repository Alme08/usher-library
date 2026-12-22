"""Public read and CSRF-protected CRUD endpoints for book annotations."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

from app.api.auth import AnnotationsRateLimitDep, CsrfVerifiedSessionDep
from app.api.styles import StyleOptionResponse, get_public_read_cache
from app.application.annotation_service import MAX_ANNOTATIONS_LIMIT, AnnotationService
from app.core.config import get_settings
from app.domain.annotations import AnnotationAuthor, AnnotationKind, AnnotationRecord

router = APIRouter(prefix="/api/v1", tags=["annotations"])

_NO_STORE_HEADERS = {"Cache-Control": "no-store"}


class AnnotationAuthorResponse(BaseModel):
    """Public visual identity of an annotation's author."""

    username: str
    display_name: str
    handwriting_font: StyleOptionResponse | None
    ink_style: StyleOptionResponse | None

    @classmethod
    def from_domain(cls, author: AnnotationAuthor) -> AnnotationAuthorResponse:
        return cls(
            username=author.username,
            display_name=author.display_name,
            handwriting_font=(
                StyleOptionResponse.from_domain(author.handwriting_font)
                if author.handwriting_font is not None
                else None
            ),
            ink_style=(
                StyleOptionResponse.from_domain(author.ink_style)
                if author.ink_style is not None
                else None
            ),
        )


class AnnotationResponse(BaseModel):
    """Serialized annotation anchored to canonical UTF-16 paragraph offsets."""

    id: UUID
    paragraph_id: UUID
    start_offset: int
    end_offset: int
    selected_text: str
    kind: AnnotationKind
    body: str | None
    created_at: datetime
    updated_at: datetime
    author: AnnotationAuthorResponse
    comment_count: int = 0

    @classmethod
    def from_domain(cls, record: AnnotationRecord) -> AnnotationResponse:
        return cls(
            id=record.id,
            paragraph_id=record.paragraph_id,
            start_offset=record.start_offset,
            end_offset=record.end_offset,
            selected_text=record.selected_text,
            kind=record.kind,
            body=record.body,
            created_at=record.created_at,
            updated_at=record.updated_at,
            author=AnnotationAuthorResponse.from_domain(record.author),
            comment_count=record.comment_count,
        )


class ChapterAnnotationsResponse(BaseModel):
    """Collection of active public annotations for a chapter."""

    annotations: list[AnnotationResponse]


class CreateAnnotationRequest(BaseModel):
    """Strict payload for creating a highlight or note (blocks mass assignment)."""

    model_config = ConfigDict(extra="forbid")

    paragraph_id: UUID
    start_offset: int
    end_offset: int
    kind: AnnotationKind
    body: str | None = None


class UpdateAnnotationRequest(BaseModel):
    """Strict payload for editing a note or promoting a highlight to a note."""

    model_config = ConfigDict(extra="forbid")

    body: str


class DeleteAnnotationResponse(BaseModel):
    """Confirmation payload after soft-deleting an annotation."""

    status: str


def get_annotation_service(request: Request) -> AnnotationService:
    """Resolve or lazily initialize ``AnnotationService`` on ``app.state``."""
    service: AnnotationService | None = getattr(request.app.state, "annotation_service", None)
    if service is None:
        from app.infrastructure.annotation_repository import PostgresAnnotationRepository
        from app.infrastructure.database import create_async_db_engine

        settings = get_settings()
        engine = getattr(request.app.state, "db_engine", None)
        if engine is None:
            engine = create_async_db_engine(settings.database_url)
            request.app.state.db_engine = engine

        service = AnnotationService(
            repository=PostgresAnnotationRepository(engine),
            cache=get_public_read_cache(request),
        )
        request.app.state.annotation_service = service
    return service


AnnotationServiceDep = Annotated[AnnotationService, Depends(get_annotation_service)]


@router.get(
    "/books/{slug}/chapters/{chapter_number}/annotations",
    response_model=ChapterAnnotationsResponse,
)
async def list_chapter_annotations(
    slug: str,
    chapter_number: int,
    service: AnnotationServiceDep,
    paragraph_id: Annotated[UUID | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_ANNOTATIONS_LIMIT)] = MAX_ANNOTATIONS_LIMIT,
) -> ChapterAnnotationsResponse:
    """Return active public annotations of active readers for a published chapter."""
    records = await service.list_chapter_annotations(
        slug=slug,
        chapter_number=chapter_number,
        paragraph_id=paragraph_id,
        limit=limit,
    )
    return ChapterAnnotationsResponse(
        annotations=[AnnotationResponse.from_domain(item) for item in records]
    )


@router.post(
    "/annotations",
    response_model=AnnotationResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_annotation(
    body: CreateAnnotationRequest,
    resolved: CsrfVerifiedSessionDep,
    service: AnnotationServiceDep,
    _rate_limit: AnnotationsRateLimitDep,
) -> JSONResponse:
    """Create a highlight or note anchored to canonical UTF-16 paragraph offsets."""
    created = await service.create_annotation(
        resolved.user,
        paragraph_id=body.paragraph_id,
        start_offset=body.start_offset,
        end_offset=body.end_offset,
        kind=body.kind,
        body=body.body,
    )
    payload = AnnotationResponse.from_domain(created)
    return JSONResponse(
        status_code=status.HTTP_201_CREATED,
        content=payload.model_dump(mode="json"),
        headers=_NO_STORE_HEADERS,
    )


@router.patch("/annotations/{annotation_id}", response_model=AnnotationResponse)
async def update_annotation(
    annotation_id: UUID,
    body: UpdateAnnotationRequest,
    resolved: CsrfVerifiedSessionDep,
    service: AnnotationServiceDep,
) -> JSONResponse:
    """Edit the note body or promote the owner's highlight to a note."""
    updated = await service.update_annotation(
        resolved.user,
        annotation_id,
        body=body.body,
    )
    payload = AnnotationResponse.from_domain(updated)
    return JSONResponse(content=payload.model_dump(mode="json"), headers=_NO_STORE_HEADERS)


@router.delete("/annotations/{annotation_id}", response_model=DeleteAnnotationResponse)
async def delete_annotation(
    annotation_id: UUID,
    resolved: CsrfVerifiedSessionDep,
    service: AnnotationServiceDep,
) -> JSONResponse:
    """Soft-delete an active annotation (owner or ADMIN)."""
    await service.delete_annotation(resolved.user, annotation_id)
    return JSONResponse(content={"status": "deleted"}, headers=_NO_STORE_HEADERS)
