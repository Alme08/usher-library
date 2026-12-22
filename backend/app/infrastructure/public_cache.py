"""Fail-open Redis read-through cache for derived public styles, profiles, and annotations.

Redis never holds authoritative domain state or private account metadata. Any
connection error, timeout, or malformed cached payload is logged and treated as
a cache miss so public reads fall back seamlessly to PostgreSQL.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Sequence
from datetime import datetime
from typing import Any, cast
from uuid import UUID

from app.domain.annotations import AnnotationAuthor, AnnotationKind, AnnotationRecord
from app.domain.reader_profile import PublicReaderProfile, StyleCatalog, StyleOption

logger = logging.getLogger("app.infrastructure.public_cache")

_KEY_PREFIX = "usher:cache:v1"
_STYLES_KEY = f"{_KEY_PREFIX}:styles:active"
_ANNOTATIONS_GEN_KEY = f"{_KEY_PREFIX}:annotations:gen"


def _public_profile_key(username: str) -> str:
    return f"{_KEY_PREFIX}:profile:{username.strip().lower()}"


def _chapter_annotations_key(generation: str, slug: str, chapter_number: int) -> str:
    return f"{_KEY_PREFIX}:annotations:v{generation}:{slug}:{chapter_number}"


def _serialize_style_option(option: StyleOption | None) -> dict[str, Any] | None:
    if option is None:
        return None
    return {
        "id": str(option.id),
        "slug": option.slug,
        "display_name": option.display_name,
        "asset_path": option.asset_path,
    }


def _deserialize_style_option(data: dict[str, Any] | None) -> StyleOption | None:
    if data is None:
        return None
    return StyleOption(
        id=UUID(data["id"]),
        slug=str(data["slug"]),
        display_name=str(data["display_name"]),
        asset_path=str(data["asset_path"]),
    )


def _serialize_style_catalog(catalog: StyleCatalog) -> dict[str, Any]:
    return {
        "handwriting_fonts": [_serialize_style_option(i) for i in catalog.handwriting_fonts],
        "ink_styles": [_serialize_style_option(i) for i in catalog.ink_styles],
        "paper_textures": [_serialize_style_option(i) for i in catalog.paper_textures],
    }


def _deserialize_style_catalog(data: dict[str, Any]) -> StyleCatalog:
    return StyleCatalog(
        handwriting_fonts=tuple(
            opt
            for item in data["handwriting_fonts"]
            if (opt := _deserialize_style_option(item)) is not None
        ),
        ink_styles=tuple(
            opt
            for item in data["ink_styles"]
            if (opt := _deserialize_style_option(item)) is not None
        ),
        paper_textures=tuple(
            opt
            for item in data["paper_textures"]
            if (opt := _deserialize_style_option(item)) is not None
        ),
    )


def _serialize_public_profile(profile: PublicReaderProfile) -> dict[str, Any]:
    return {
        "username": profile.username,
        "display_name": profile.display_name,
        "handwriting_font": _serialize_style_option(profile.handwriting_font),
        "ink_style": _serialize_style_option(profile.ink_style),
        "paper_texture": _serialize_style_option(profile.paper_texture),
    }


def _deserialize_public_profile(data: dict[str, Any]) -> PublicReaderProfile:
    return PublicReaderProfile(
        username=str(data["username"]),
        display_name=str(data["display_name"]),
        handwriting_font=_deserialize_style_option(data.get("handwriting_font")),
        ink_style=_deserialize_style_option(data.get("ink_style")),
        paper_texture=_deserialize_style_option(data.get("paper_texture")),
    )


def _serialize_annotation(record: AnnotationRecord) -> dict[str, Any]:
    return {
        "id": str(record.id),
        "paragraph_id": str(record.paragraph_id),
        "start_offset": record.start_offset,
        "end_offset": record.end_offset,
        "selected_text": record.selected_text,
        "kind": record.kind,
        "body": record.body,
        "created_at": record.created_at.isoformat(),
        "updated_at": record.updated_at.isoformat(),
        "comment_count": record.comment_count,
        "author": {
            "username": record.author.username,
            "display_name": record.author.display_name,
            "handwriting_font": _serialize_style_option(record.author.handwriting_font),
            "ink_style": _serialize_style_option(record.author.ink_style),
        },
    }


def _deserialize_annotation(data: dict[str, Any]) -> AnnotationRecord:
    author_data = data["author"]
    kind_raw = str(data["kind"])
    if kind_raw not in ("highlight", "note"):
        raise ValueError(f"Unexpected annotation kind in cache: {kind_raw!r}")
    return AnnotationRecord(
        id=UUID(data["id"]),
        paragraph_id=UUID(data["paragraph_id"]),
        start_offset=int(data["start_offset"]),
        end_offset=int(data["end_offset"]),
        selected_text=str(data["selected_text"]),
        kind=cast(AnnotationKind, kind_raw),
        body=str(data["body"]) if data.get("body") is not None else None,
        created_at=datetime.fromisoformat(data["created_at"]),
        updated_at=datetime.fromisoformat(data["updated_at"]),
        comment_count=int(data.get("comment_count", 0)),
        author=AnnotationAuthor(
            username=str(author_data["username"]),
            display_name=str(author_data["display_name"]),
            handwriting_font=_deserialize_style_option(author_data.get("handwriting_font")),
            ink_style=_deserialize_style_option(author_data.get("ink_style")),
        ),
    )


class RedisPublicReadCache:
    """Async fail-open Redis cache for public styles, reader identities, and chapter marks."""

    def __init__(
        self,
        *,
        redis_url: str,
        styles_ttl_seconds: int = 300,
        profile_ttl_seconds: int = 120,
        annotations_ttl_seconds: int = 60,
        timeout_seconds: float = 1.0,
    ) -> None:
        self._redis_url = redis_url
        self._styles_ttl = styles_ttl_seconds
        self._profile_ttl = profile_ttl_seconds
        self._annotations_ttl = annotations_ttl_seconds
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
        except Exception as exc:  # noqa: BLE001 - public cache must fail open
            logger.warning("public_cache_read_failed key=%s error=%s", key, type(exc).__name__)
            return None
        if raw is None:
            return None
        try:
            return json.loads(raw)
        except ValueError as exc:
            logger.warning("public_cache_corrupt_json key=%s error=%s", key, type(exc).__name__)
            return None

    async def _write_json(self, key: str, payload: Any, *, ttl_seconds: int) -> None:
        try:
            serialized = json.dumps(payload, separators=(",", ":"))
            await self._get_client().set(key, serialized, ex=ttl_seconds)
        except Exception as exc:  # noqa: BLE001 - cache writes are non-fatal
            logger.warning("public_cache_write_failed key=%s error=%s", key, type(exc).__name__)

    async def _get_annotations_generation(self) -> str | None:
        try:
            raw = await self._get_client().get(_ANNOTATIONS_GEN_KEY)
        except Exception as exc:  # noqa: BLE001 - public cache must fail open
            logger.warning("annotations_gen_read_failed error=%s", type(exc).__name__)
            return None
        return str(raw) if raw is not None else "0"

    async def get_styles(self) -> StyleCatalog | None:
        data = await self._read_json(_STYLES_KEY)
        if not isinstance(data, dict):
            return None
        try:
            return _deserialize_style_catalog(data)
        except (KeyError, TypeError, ValueError) as exc:
            logger.warning("styles_cache_deserialize_failed error=%s", type(exc).__name__)
            return None

    async def set_styles(self, catalog: StyleCatalog) -> None:
        await self._write_json(
            _STYLES_KEY,
            _serialize_style_catalog(catalog),
            ttl_seconds=self._styles_ttl,
        )

    async def get_public_profile(self, username: str) -> PublicReaderProfile | None:
        data = await self._read_json(_public_profile_key(username))
        if not isinstance(data, dict):
            return None
        try:
            return _deserialize_public_profile(data)
        except (KeyError, TypeError, ValueError) as exc:
            logger.warning("profile_cache_deserialize_failed error=%s", type(exc).__name__)
            return None

    async def set_public_profile(self, profile: PublicReaderProfile) -> None:
        await self._write_json(
            _public_profile_key(profile.username),
            _serialize_public_profile(profile),
            ttl_seconds=self._profile_ttl,
        )

    async def invalidate_public_profile(self, username: str) -> None:
        key = _public_profile_key(username)
        try:
            await self._get_client().delete(key)
        except Exception as exc:  # noqa: BLE001 - best-effort invalidation
            logger.warning(
                "profile_cache_invalidate_failed key=%s error=%s",
                key,
                type(exc).__name__,
            )

    async def get_chapter_annotations(
        self,
        slug: str,
        chapter_number: int,
    ) -> list[AnnotationRecord] | None:
        generation = await self._get_annotations_generation()
        if generation is None:
            return None
        data = await self._read_json(_chapter_annotations_key(generation, slug, chapter_number))
        if not isinstance(data, list):
            return None
        try:
            return [_deserialize_annotation(item) for item in data]
        except (KeyError, TypeError, ValueError) as exc:
            logger.warning("annotations_cache_deserialize_failed error=%s", type(exc).__name__)
            return None

    async def set_chapter_annotations(
        self,
        slug: str,
        chapter_number: int,
        records: Sequence[AnnotationRecord],
    ) -> None:
        generation = await self._get_annotations_generation()
        if generation is None:
            return
        await self._write_json(
            _chapter_annotations_key(generation, slug, chapter_number),
            [_serialize_annotation(item) for item in records],
            ttl_seconds=self._annotations_ttl,
        )

    async def invalidate_chapter_annotations(self) -> None:
        """Advance the O(1) annotations cache generation so stale chapter entries are bypassed."""
        try:
            await self._get_client().incr(_ANNOTATIONS_GEN_KEY)
        except Exception as exc:  # noqa: BLE001 - best-effort invalidation
            logger.warning("annotations_cache_invalidate_failed error=%s", type(exc).__name__)

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None
