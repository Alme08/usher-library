"""Public read-only HTTP endpoints for canonical book content (``/api/v1/books``)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Path, Request, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.application.book_reading import BookReadingService
from app.domain.book_content import (
    PublishedBookSummary,
    compute_catalog_etag,
    format_etag,
)

router = APIRouter(prefix="/api/v1/books", tags=["books"])

_PUBLIC_CACHE_CONTROL = "public, max-age=60, must-revalidate"


class VersionSummaryResponse(BaseModel):
    """Public summary of the active published version of a book."""

    id: UUID
    version_number: int
    content_hash: str
    published_at: datetime


class BookSummaryResponse(BaseModel):
    """Catalog representation of a published book."""

    id: UUID
    slug: str
    title: str
    author: str
    source_name: str
    source_url: str
    license: str
    active_version: VersionSummaryResponse


class BookListResponse(BaseModel):
    """Response envelope for ``GET /api/v1/books``."""

    books: list[BookSummaryResponse]


class ChapterSummaryResponse(BaseModel):
    """Chapter index entry returned inside ``GET /api/v1/books/{slug}``."""

    id: UUID
    chapter_number: int
    title: str
    position: int
    paragraph_count: int


class BookDetailResponse(BaseModel):
    """Response payload for ``GET /api/v1/books/{slug}``."""

    id: UUID
    slug: str
    title: str
    author: str
    source_name: str
    source_url: str
    license: str
    active_version: VersionSummaryResponse
    chapters: list[ChapterSummaryResponse]


class ParagraphResponse(BaseModel):
    """Canonical plain-text paragraph entry."""

    id: UUID
    position: int
    text: str


class ChapterDetailResponse(BaseModel):
    """Response payload for ``GET /api/v1/books/{slug}/chapters/{chapter_number}``."""

    book_slug: str
    book_version_id: UUID
    id: UUID
    chapter_number: int
    title: str
    position: int
    paragraphs: list[ParagraphResponse]


def _serialize_book_summary(book: PublishedBookSummary) -> BookSummaryResponse:
    return BookSummaryResponse(
        id=book.id,
        slug=book.slug,
        title=book.title,
        author=book.author,
        source_name=book.source_name,
        source_url=book.source_url,
        license=book.license,
        active_version=VersionSummaryResponse(
            id=book.active_version.id,
            version_number=book.active_version.version_number,
            content_hash=book.active_version.content_hash,
            published_at=book.active_version.published_at,
        ),
    )


def _etag_matches(if_none_match: str | None, etag: str) -> bool:
    """Return True if an ``If-None-Match`` header matches ``etag`` per RFC 9110."""
    if not if_none_match:
        return False
    for raw_candidate in if_none_match.split(","):
        candidate = raw_candidate.strip()
        if candidate == "*":
            return True
        if candidate.startswith("W/"):
            candidate = candidate[2:].strip()
        if candidate == etag:
            return True
    return False


def _cached_json_response(
    payload: BaseModel,
    *,
    etag: str,
    if_none_match: str | None,
) -> Response:
    headers = {
        "ETag": etag,
        "Cache-Control": _PUBLIC_CACHE_CONTROL,
    }
    if _etag_matches(if_none_match, etag):
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=headers)
    return JSONResponse(
        status_code=status.HTTP_200_OK,
        content=payload.model_dump(mode="json"),
        headers=headers,
    )


def get_book_reading_service(request: Request) -> BookReadingService:
    """Resolve the ``BookReadingService`` attached to the FastAPI application state.

    Tests override this dependency to inject in-memory repositories and fake caches
    without initializing PostgreSQL or Redis connections.
    """
    service: BookReadingService | None = getattr(request.app.state, "book_reading_service", None)
    if service is None:
        from app.core.config import get_settings
        from app.infrastructure.book_cache import RedisBookCache
        from app.infrastructure.book_repository import PostgresBookRepository
        from app.infrastructure.database import create_async_db_engine

        settings = get_settings()
        engine = create_async_db_engine(settings.database_url)
        cache = RedisBookCache(
            redis_url=settings.redis_url,
            ttl_seconds=settings.book_cache_ttl_seconds,
            timeout_seconds=settings.probe_timeout_seconds,
        )
        service = BookReadingService(PostgresBookRepository(engine), cache=cache)
        request.app.state.db_engine = engine
        request.app.state.book_cache = cache
        request.app.state.book_reading_service = service
    return service


BookReadingServiceDependency = Annotated[BookReadingService, Depends(get_book_reading_service)]
IfNoneMatchHeader = Annotated[str | None, Header(alias="If-None-Match")]


@router.get("", response_model=BookListResponse)
async def list_books(
    service: BookReadingServiceDependency,
    if_none_match: IfNoneMatchHeader = None,
) -> Response:
    """List all books that have an active published version."""
    books = await service.list_published_books()
    etag = compute_catalog_etag(books)
    payload = BookListResponse(books=[_serialize_book_summary(b) for b in books])
    return _cached_json_response(payload, etag=etag, if_none_match=if_none_match)


@router.get("/{slug}", response_model=BookDetailResponse)
async def get_book(
    slug: str,
    service: BookReadingServiceDependency,
    if_none_match: IfNoneMatchHeader = None,
) -> Response:
    """Return metadata, active published version, and chapter index for a book."""
    detail = await service.get_published_book(slug)
    etag = format_etag(detail.book.active_version.content_hash)
    summary = _serialize_book_summary(detail.book)
    payload = BookDetailResponse(
        **summary.model_dump(),
        chapters=[
            ChapterSummaryResponse(
                id=ch.id,
                chapter_number=ch.chapter_number,
                title=ch.title,
                position=ch.position,
                paragraph_count=ch.paragraph_count,
            )
            for ch in detail.chapters
        ],
    )
    return _cached_json_response(payload, etag=etag, if_none_match=if_none_match)


@router.get("/{slug}/chapters/{chapter_number}", response_model=ChapterDetailResponse)
async def get_chapter(
    slug: str,
    chapter_number: Annotated[int, Path(ge=1)],
    service: BookReadingServiceDependency,
    if_none_match: IfNoneMatchHeader = None,
) -> Response:
    """Return a published chapter and its ordered canonical paragraphs."""
    detail = await service.get_published_chapter(slug, chapter_number)
    etag = format_etag(detail.content_hash)
    payload = ChapterDetailResponse(
        book_slug=detail.book_slug,
        book_version_id=detail.book_version_id,
        id=detail.id,
        chapter_number=detail.chapter_number,
        title=detail.title,
        position=detail.position,
        paragraphs=[
            ParagraphResponse(id=p.id, position=p.position, text=p.text)
            for p in detail.paragraphs
        ],
    )
    return _cached_json_response(payload, etag=etag, if_none_match=if_none_match)
