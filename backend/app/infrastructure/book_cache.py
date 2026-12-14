"""Fail-open Redis read-through cache for published book content.

Redis stores only derived copies of immutable public book data. Any connection
failure, timeout, or corrupt payload is logged and treated as a cache miss so
public reads continue seamlessly against PostgreSQL.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any
from uuid import UUID

from app.domain.book_content import (
    PublishedBookDetail,
    PublishedBookSummary,
    PublishedChapterDetail,
    PublishedChapterSummary,
    PublishedParagraph,
    PublishedVersionSummary,
)

logger = logging.getLogger("app.infrastructure.book_cache")

_KEY_PREFIX = "usher:books:v1"
_CATALOG_KEY = f"{_KEY_PREFIX}:catalog"


def _book_key(slug: str) -> str:
    return f"{_KEY_PREFIX}:book:{slug}"


def _chapter_key(slug: str, chapter_number: int) -> str:
    return f"{_KEY_PREFIX}:chapter:{slug}:{chapter_number}"


def _serialize_book_summary(book: PublishedBookSummary) -> dict[str, Any]:
    return {
        "id": str(book.id),
        "slug": book.slug,
        "title": book.title,
        "author": book.author,
        "source_name": book.source_name,
        "source_url": book.source_url,
        "license": book.license,
        "active_version": {
            "id": str(book.active_version.id),
            "version_number": book.active_version.version_number,
            "content_hash": book.active_version.content_hash,
            "published_at": book.active_version.published_at.isoformat(),
        },
    }


def _deserialize_book_summary(data: dict[str, Any]) -> PublishedBookSummary:
    version = data["active_version"]
    return PublishedBookSummary(
        id=UUID(data["id"]),
        slug=str(data["slug"]),
        title=str(data["title"]),
        author=str(data["author"]),
        source_name=str(data["source_name"]),
        source_url=str(data["source_url"]),
        license=str(data["license"]),
        active_version=PublishedVersionSummary(
            id=UUID(version["id"]),
            version_number=int(version["version_number"]),
            content_hash=str(version["content_hash"]),
            published_at=datetime.fromisoformat(version["published_at"]),
        ),
    )


def _serialize_book_detail(detail: PublishedBookDetail) -> dict[str, Any]:
    return {
        "book": _serialize_book_summary(detail.book),
        "chapters": [
            {
                "id": str(ch.id),
                "chapter_number": ch.chapter_number,
                "title": ch.title,
                "position": ch.position,
                "paragraph_count": ch.paragraph_count,
            }
            for ch in detail.chapters
        ],
    }


def _deserialize_book_detail(data: dict[str, Any]) -> PublishedBookDetail:
    return PublishedBookDetail(
        book=_deserialize_book_summary(data["book"]),
        chapters=tuple(
            PublishedChapterSummary(
                id=UUID(ch["id"]),
                chapter_number=int(ch["chapter_number"]),
                title=str(ch["title"]),
                position=int(ch["position"]),
                paragraph_count=int(ch["paragraph_count"]),
            )
            for ch in data["chapters"]
        ),
    )


def _serialize_chapter_detail(detail: PublishedChapterDetail) -> dict[str, Any]:
    return {
        "book_slug": detail.book_slug,
        "book_version_id": str(detail.book_version_id),
        "content_hash": detail.content_hash,
        "id": str(detail.id),
        "chapter_number": detail.chapter_number,
        "title": detail.title,
        "position": detail.position,
        "paragraphs": [
            {"id": str(p.id), "position": p.position, "text": p.text}
            for p in detail.paragraphs
        ],
    }


def _deserialize_chapter_detail(data: dict[str, Any]) -> PublishedChapterDetail:
    return PublishedChapterDetail(
        book_slug=str(data["book_slug"]),
        book_version_id=UUID(data["book_version_id"]),
        content_hash=str(data["content_hash"]),
        id=UUID(data["id"]),
        chapter_number=int(data["chapter_number"]),
        title=str(data["title"]),
        position=int(data["position"]),
        paragraphs=tuple(
            PublishedParagraph(
                id=UUID(p["id"]),
                position=int(p["position"]),
                text=str(p["text"]),
            )
            for p in data["paragraphs"]
        ),
    )


class RedisBookCache:
    """Async Redis cache adapter implementing read, write, and invalidation ports."""

    def __init__(
        self,
        *,
        redis_url: str,
        ttl_seconds: int = 300,
        timeout_seconds: float = 1.0,
    ) -> None:
        self._redis_url = redis_url
        self._ttl_seconds = ttl_seconds
        self._timeout_seconds = timeout_seconds
        self._client: Any | None = None

    def _get_client(self) -> Any:
        if self._client is None:
            import redis.asyncio as aioredis

            self._client = aioredis.from_url(
                self._redis_url,
                decode_responses=True,
                socket_connect_timeout=self._timeout_seconds,
                socket_timeout=self._timeout_seconds,
            )
        return self._client

    async def _read_json(self, key: str) -> Any | None:
        try:
            raw = await self._get_client().get(key)
        except Exception as exc:  # noqa: BLE001 - fail open when Redis is unreachable
            logger.warning("redis GET failed for key '%s': %s", key, exc)
            return None
        if raw is None:
            return None
        try:
            return json.loads(raw)
        except (TypeError, json.JSONDecodeError) as exc:
            logger.warning("corrupt JSON in redis key '%s'; treating as miss: %s", key, exc)
            return None

    async def _write_json(self, key: str, value: Any) -> None:
        try:
            payload = json.dumps(value, separators=(",", ":"), ensure_ascii=False)
            await self._get_client().set(key, payload, ex=self._ttl_seconds)
        except Exception as exc:  # noqa: BLE001 - fail open when Redis is unreachable
            logger.warning("redis SET failed for key '%s': %s", key, exc)

    async def get_catalog(self) -> tuple[PublishedBookSummary, ...] | None:
        data = await self._read_json(_CATALOG_KEY)
        if data is None:
            return None
        try:
            return tuple(_deserialize_book_summary(item) for item in data)
        except (KeyError, TypeError, ValueError) as exc:
            logger.warning("invalid cached catalog payload; treating as miss: %s", exc)
            return None

    async def set_catalog(self, books: tuple[PublishedBookSummary, ...]) -> None:
        await self._write_json(_CATALOG_KEY, [_serialize_book_summary(b) for b in books])

    async def get_book(self, slug: str) -> PublishedBookDetail | None:
        data = await self._read_json(_book_key(slug))
        if data is None:
            return None
        try:
            return _deserialize_book_detail(data)
        except (KeyError, TypeError, ValueError) as exc:
            logger.warning("invalid cached book payload for '%s'; treating as miss: %s", slug, exc)
            return None

    async def set_book(self, detail: PublishedBookDetail) -> None:
        await self._write_json(_book_key(detail.book.slug), _serialize_book_detail(detail))

    async def get_chapter(
        self,
        slug: str,
        chapter_number: int,
    ) -> PublishedChapterDetail | None:
        data = await self._read_json(_chapter_key(slug, chapter_number))
        if data is None:
            return None
        try:
            return _deserialize_chapter_detail(data)
        except (KeyError, TypeError, ValueError) as exc:
            logger.warning(
                "invalid cached chapter payload for '%s' #%d; treating as miss: %s",
                slug,
                chapter_number,
                exc,
            )
            return None

    async def set_chapter(self, detail: PublishedChapterDetail) -> None:
        await self._write_json(
            _chapter_key(detail.book_slug, detail.chapter_number),
            _serialize_chapter_detail(detail),
        )

    async def invalidate_book(self, slug: str) -> None:
        """Delete catalog, book, and chapter cache entries for ``slug``."""
        try:
            client = self._get_client()
            keys = [_CATALOG_KEY, _book_key(slug)]
            pattern = f"{_KEY_PREFIX}:chapter:{slug}:*"
            async for key in client.scan_iter(match=pattern):
                keys.append(key)
            if keys:
                await client.delete(*keys)
        except Exception as exc:  # noqa: BLE001 - invalidation is best-effort
            logger.warning("redis invalidation failed for '%s': %s", slug, exc)

    async def close(self) -> None:
        """Close the underlying Redis client if one was created."""
        if self._client is not None:
            try:
                await self._client.aclose()
            except Exception as exc:  # noqa: BLE001 - best-effort shutdown cleanup
                logger.warning("redis client close failed: %s", exc)
            finally:
                self._client = None
