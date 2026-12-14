"""Public book reading use cases with repository and fail-open cache ports."""

from __future__ import annotations

import logging
from typing import Protocol

from app.domain.book_content import (
    PublishedBookDetail,
    PublishedBookSummary,
    PublishedChapterDetail,
)

logger = logging.getLogger("app.application.book_reading")


class BookNotFoundError(LookupError):
    """Raised when a requested book slug does not exist or has no published version."""

    def __init__(self, slug: str) -> None:
        self.slug = slug
        super().__init__(f"Book '{slug}' was not found.")


class ChapterNotFoundError(LookupError):
    """Raised when a chapter number does not exist in the active published version."""

    def __init__(self, slug: str, chapter_number: int) -> None:
        self.slug = slug
        self.chapter_number = chapter_number
        super().__init__(f"Chapter {chapter_number} of book '{slug}' was not found.")


class DatabaseUnavailableError(RuntimeError):
    """Raised when PostgreSQL cannot serve a public read request."""


class BookReadRepository(Protocol):
    """Authoritative persistence port for public book reads."""

    async def list_published_books(self) -> tuple[PublishedBookSummary, ...]:
        """Return all books with an active published version."""

    async def get_published_book(self, slug: str) -> PublishedBookDetail | None:
        """Return a published book and its ordered chapter summaries, or None."""

    async def get_published_chapter(
        self,
        slug: str,
        chapter_number: int,
    ) -> PublishedChapterDetail | None:
        """Return a published chapter with its ordered paragraphs, or None."""


class BookReadCache(Protocol):
    """Derived cache port for public book reads (never authoritative)."""

    async def get_catalog(self) -> tuple[PublishedBookSummary, ...] | None:
        """Return cached published book summaries, or None on miss/error."""

    async def set_catalog(self, books: tuple[PublishedBookSummary, ...]) -> None:
        """Store published book summaries in cache."""

    async def get_book(self, slug: str) -> PublishedBookDetail | None:
        """Return cached published book detail, or None on miss/error."""

    async def set_book(self, detail: PublishedBookDetail) -> None:
        """Store published book detail in cache."""

    async def get_chapter(
        self,
        slug: str,
        chapter_number: int,
    ) -> PublishedChapterDetail | None:
        """Return cached published chapter detail, or None on miss/error."""

    async def set_chapter(self, detail: PublishedChapterDetail) -> None:
        """Store published chapter detail in cache."""


class BookReadingService:
    """Serve published book content via read-through caching with fail-open fallback."""

    def __init__(
        self,
        repository: BookReadRepository,
        *,
        cache: BookReadCache | None = None,
    ) -> None:
        self._repository = repository
        self._cache = cache

    async def list_published_books(self) -> tuple[PublishedBookSummary, ...]:
        """Return all published books, consulting cache first and failing open on cache errors."""
        if self._cache is not None:
            try:
                cached = await self._cache.get_catalog()
            except Exception as exc:  # noqa: BLE001 - Redis failure must fail open
                logger.warning("book catalog cache read failed; falling back to database: %s", exc)
            else:
                if cached is not None:
                    return cached

        books = await self._repository.list_published_books()

        if self._cache is not None:
            try:
                await self._cache.set_catalog(books)
            except Exception as exc:  # noqa: BLE001 - cache write errors are non-fatal
                logger.warning("book catalog cache write failed: %s", exc)
        return books

    async def get_published_book(self, slug: str) -> PublishedBookDetail:
        """Return a published book and chapter index, or raise ``BookNotFoundError``."""
        if self._cache is not None:
            try:
                cached = await self._cache.get_book(slug)
            except Exception as exc:  # noqa: BLE001 - Redis failure must fail open
                logger.warning("book cache read failed for '%s'; falling back: %s", slug, exc)
            else:
                if cached is not None:
                    return cached

        detail = await self._repository.get_published_book(slug)
        if detail is None:
            raise BookNotFoundError(slug)

        if self._cache is not None:
            try:
                await self._cache.set_book(detail)
            except Exception as exc:  # noqa: BLE001 - cache write errors are non-fatal
                logger.warning("book cache write failed for '%s': %s", slug, exc)
        return detail

    async def get_published_chapter(
        self,
        slug: str,
        chapter_number: int,
    ) -> PublishedChapterDetail:
        """Return a published chapter with ordered paragraphs, or raise a 404 domain error."""
        if self._cache is not None:
            try:
                cached = await self._cache.get_chapter(slug, chapter_number)
            except Exception as exc:  # noqa: BLE001 - Redis failure must fail open
                logger.warning(
                    "chapter cache read failed for '%s' #%d; falling back: %s",
                    slug,
                    chapter_number,
                    exc,
                )
            else:
                if cached is not None:
                    return cached

        detail = await self._repository.get_published_chapter(slug, chapter_number)
        if detail is None:
            # Distinguish missing/unpublished book from missing chapter on an existing book.
            book = await self._repository.get_published_book(slug)
            if book is None:
                raise BookNotFoundError(slug)
            raise ChapterNotFoundError(slug, chapter_number)

        if self._cache is not None:
            try:
                await self._cache.set_chapter(detail)
            except Exception as exc:  # noqa: BLE001 - cache write errors are non-fatal
                logger.warning(
                    "chapter cache write failed for '%s' #%d: %s",
                    slug,
                    chapter_number,
                    exc,
                )
        return detail
