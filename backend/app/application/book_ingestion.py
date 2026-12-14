"""Book ingestion use cases and filesystem loader for canonical book sources."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol
from uuid import UUID

from app.domain.book_content import (
    BookContentError,
    CanonicalBook,
    IngestionAction,
    build_canonical_book,
    parse_book_metadata,
)

logger = logging.getLogger("app.application.book_ingestion")


class ContentDriftError(RuntimeError):
    """Raised when normalized source content differs from the active published version."""

    def __init__(self, *, slug: str, existing_hash: str, incoming_hash: str) -> None:
        self.slug = slug
        self.existing_hash = existing_hash
        self.incoming_hash = incoming_hash
        super().__init__(
            f"canonical content drift detected for '{slug}': "
            f"published_hash={existing_hash} incoming_hash={incoming_hash}; "
            "run 'python -m app.cli.ingest_books --publish-new-version' "
            "to explicitly publish a new immutable book version"
        )


@dataclass(frozen=True)
class IngestionResult:
    """Outcome of ingesting a single canonical book."""

    slug: str
    action: IngestionAction
    version_number: int
    content_hash: str
    book_version_id: UUID


class BookIngestionStore(Protocol):
    """Persistence port for atomic, concurrency-safe book ingestion."""

    async def ingest_canonical_book(
        self,
        book: CanonicalBook,
        *,
        allow_new_version: bool,
    ) -> IngestionResult:
        """Persist or skip ``book`` according to ``decide_ingestion_action``."""


class BookCacheInvalidator(Protocol):
    """Optional cache invalidation port invoked after publishing a new version."""

    async def invalidate_book(self, slug: str) -> None:
        """Evict cached catalog/book/chapter entries affected by ``slug``."""


def load_canonical_book_dir(book_dir: Path) -> CanonicalBook:
    """Load and normalize a single book directory containing ``book.json`` and ``source.txt``."""
    manifest_path = book_dir / "book.json"
    source_path = book_dir / "source.txt"

    if not manifest_path.is_file():
        raise BookContentError(f"missing book manifest: {manifest_path}")
    if not source_path.is_file():
        raise BookContentError(f"missing source text: {source_path}")

    try:
        raw_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise BookContentError(f"invalid book manifest '{manifest_path}': {exc}") from exc

    if not isinstance(raw_manifest, dict):
        raise BookContentError(f"book manifest '{manifest_path}' must be a JSON object")

    metadata = parse_book_metadata(raw_manifest)
    try:
        raw_source = source_path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise BookContentError(f"failed to read source text '{source_path}': {exc}") from exc

    return build_canonical_book(metadata, raw_source)


def load_canonical_books_from_directory(content_dir: Path) -> list[CanonicalBook]:
    """Discover, validate, and normalize every book directory under ``content_dir``."""
    if not content_dir.is_dir():
        raise BookContentError(f"content directory does not exist: {content_dir}")

    book_dirs = sorted(
        (
            entry
            for entry in content_dir.iterdir()
            if entry.is_dir() and not entry.name.startswith(".")
        ),
        key=lambda p: p.name,
    )
    if not book_dirs:
        raise BookContentError(f"no book directories found under: {content_dir}")

    books = [load_canonical_book_dir(book_dir) for book_dir in book_dirs]
    seen_slugs: set[str] = set()
    for book in books:
        if book.metadata.slug in seen_slugs:
            raise BookContentError(
                f"duplicate book slug in content directory: {book.metadata.slug}"
            )
        seen_slugs.add(book.metadata.slug)
    return books


class BookIngestionService:
    """Coordinate offline content loading, atomic persistence, and fail-open cache eviction."""

    def __init__(
        self,
        store: BookIngestionStore,
        *,
        cache_invalidator: BookCacheInvalidator | None = None,
    ) -> None:
        self._store = store
        self._cache_invalidator = cache_invalidator

    async def ingest_book(
        self,
        book: CanonicalBook,
        *,
        allow_new_version: bool = False,
    ) -> IngestionResult:
        """Ingest one canonical book and evict derived cache entries if published."""
        result = await self._store.ingest_canonical_book(
            book,
            allow_new_version=allow_new_version,
        )
        if result.action in ("publish_initial", "publish_new_version") and (
            self._cache_invalidator is not None
        ):
            try:
                await self._cache_invalidator.invalidate_book(result.slug)
            except Exception as exc:  # noqa: BLE001 - Redis failure must not fail committed writes
                logger.warning(
                    "cache invalidation skipped after publishing '%s': %s",
                    result.slug,
                    exc,
                )
        return result

    async def ingest_directory(
        self,
        content_dir: Path,
        *,
        allow_new_version: bool = False,
    ) -> list[IngestionResult]:
        """Validate all books under ``content_dir`` and ingest each one."""
        # Validate every source before writing so broken content fails fast.
        books = load_canonical_books_from_directory(content_dir)
        results: list[IngestionResult] = []
        for book in books:
            results.append(
                await self.ingest_book(book, allow_new_version=allow_new_version)
            )
        return results
