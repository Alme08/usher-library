"""Integration tests for canonical book ingestion, versioning, API, and Redis cache.

Runs against the disposable PostgreSQL and Redis containers provisioned by
``scripts/verify.sh database`` (opt-in via ``USHER_RUN_INTEGRATION=1``).
Every test cleans up its inserted rows in reverse foreign-key order so the
migration round trip and sibling schema tests always observe a clean state.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
import sqlalchemy as sa

from app.api.books import get_book_reading_service
from app.application.book_ingestion import BookIngestionService, ContentDriftError
from app.application.book_reading import BookReadingService
from app.domain.book_content import (
    BookMetadata,
    build_canonical_book,
    compute_text_hash,
)
from app.infrastructure.book_cache import RedisBookCache
from app.infrastructure.book_repository import (
    PostgresBookRepository,
    book_versions_table,
    books_table,
    chapters_table,
    paragraphs_table,
)
from app.infrastructure.database import create_async_db_engine
from app.main import create_app

pytestmark = pytest.mark.integration


def _require_env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        pytest.skip(f"{name} is not set; integration suite requires disposable services")
    return value


def _resolve_content_dir() -> Path:
    configured = os.environ.get("CONTENT_DIR")
    if configured:
        return Path(configured)
    backend_root = Path(__file__).resolve().parents[2]
    container_dir = backend_root / "content"
    return container_dir if container_dir.is_dir() else backend_root.parent / "content"


async def _cleanup_books(engine, slugs: list[str]) -> None:
    """Delete rows for test slugs in reverse FK order (respecting RESTRICT)."""
    async with engine.begin() as conn:
        book_ids = list(
            (
                await conn.execute(
                    sa.select(books_table.c.id).where(books_table.c.slug.in_(slugs))
                )
            ).scalars()
        )
        if not book_ids:
            return
        version_ids = list(
            (
                await conn.execute(
                    sa.select(book_versions_table.c.id).where(
                        book_versions_table.c.book_id.in_(book_ids)
                    )
                )
            ).scalars()
        )
        if version_ids:
            chapter_ids = list(
                (
                    await conn.execute(
                        sa.select(chapters_table.c.id).where(
                            chapters_table.c.book_version_id.in_(version_ids)
                        )
                    )
                ).scalars()
            )
            if chapter_ids:
                await conn.execute(
                    sa.delete(paragraphs_table).where(
                        paragraphs_table.c.chapter_id.in_(chapter_ids)
                    )
                )
                await conn.execute(
                    sa.delete(chapters_table).where(chapters_table.c.id.in_(chapter_ids))
                )
            await conn.execute(
                sa.delete(book_versions_table).where(
                    book_versions_table.c.id.in_(version_ids)
                )
            )
        await conn.execute(sa.delete(books_table).where(books_table.c.id.in_(book_ids)))


def _sample_gutenberg(body: str) -> str:
    return (
        "*** START OF THE PROJECT GUTENBERG EBOOK TEST ***\n\n"
        f"{body}\n\n"
        "*** END OF THE PROJECT GUTENBERG EBOOK TEST ***\n"
    )


class TestBookIngestionAndReadingIntegration:
    @pytest.mark.asyncio
    async def test_real_usher_ingestion_idempotency_http_etag_and_redis_fail_open(
        self,
    ) -> None:
        db_url = _require_env("DATABASE_URL")
        redis_url = _require_env("REDIS_URL")
        content_dir = _resolve_content_dir()
        slug = "the-fall-of-the-house-of-usher"

        engine = create_async_db_engine(db_url)
        cache = RedisBookCache(redis_url=redis_url, ttl_seconds=60, timeout_seconds=1.0)
        try:
            await _cleanup_books(engine, [slug])
            await cache.invalidate_book(slug)

            repo = PostgresBookRepository(engine)
            ingestion = BookIngestionService(repo, cache_invalidator=cache)

            first = await ingestion.ingest_directory(content_dir)
            assert len(first) == 1
            assert first[0].slug == slug
            assert first[0].action == "publish_initial"
            assert first[0].version_number == 1

            # Re-ingesting identical content is a no-op preserving the exact version UUID.
            second = await ingestion.ingest_directory(content_dir)
            assert second[0].action == "skip"
            assert second[0].book_version_id == first[0].book_version_id

            # Exercise the full HTTP API against real PostgreSQL + Redis.
            app = create_app()
            app.dependency_overrides[get_book_reading_service] = lambda: BookReadingService(
                repo, cache=cache
            )
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                list_res = await client.get("/api/v1/books")
                assert list_res.status_code == 200
                list_etag = list_res.headers["ETag"]
                assert len(list_res.json()["books"]) == 1
                assert list_res.json()["books"][0]["slug"] == slug

                list_304 = await client.get(
                    "/api/v1/books", headers={"If-None-Match": list_etag}
                )
                assert list_304.status_code == 304

                book_res = await client.get(f"/api/v1/books/{slug}")
                assert book_res.status_code == 200
                book_data = book_res.json()
                assert book_data["active_version"]["version_number"] == 1
                assert len(book_data["chapters"]) == 1
                assert book_data["chapters"][0]["paragraph_count"] == 51

                chapter_res = await client.get(f"/api/v1/books/{slug}/chapters/1")
                assert chapter_res.status_code == 200
                chapter_etag = chapter_res.headers["ETag"]
                chapter_data = chapter_res.json()
                assert chapter_data["book_version_id"] == str(first[0].book_version_id)
                assert len(chapter_data["paragraphs"]) == 51
                assert chapter_data["paragraphs"][0]["text"].startswith(
                    "Son coeur est un luth suspendu;\n"
                )
                assert chapter_data["paragraphs"][1]["text"].startswith(
                    "During the whole of a dull, dark, and soundless day"
                )

                # Second request exercises the populated Redis cache + ETag 304.
                chapter_304 = await client.get(
                    f"/api/v1/books/{slug}/chapters/1",
                    headers={"If-None-Match": chapter_etag},
                )
                assert chapter_304.status_code == 304

            # Verify cached entry actually landed in Redis.
            cached_chapter = await cache.get_chapter(slug, 1)
            assert cached_chapter is not None
            assert len(cached_chapter.paragraphs) == 51

            # Fail-open: with an unreachable Redis endpoint, public reads still return 200.
            down_cache = RedisBookCache(
                redis_url="redis://127.0.0.1:1/0",
                ttl_seconds=60,
                timeout_seconds=0.5,
            )
            try:
                app.dependency_overrides[get_book_reading_service] = lambda: BookReadingService(
                    repo, cache=down_cache
                )
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app),
                    base_url="http://test",
                ) as client:
                    assert (await client.get("/api/v1/books")).status_code == 200
                    assert (await client.get(f"/api/v1/books/{slug}")).status_code == 200
                    assert (
                        await client.get(f"/api/v1/books/{slug}/chapters/1")
                    ).status_code == 200
            finally:
                await down_cache.close()
        finally:
            await cache.invalidate_book(slug)
            await _cleanup_books(engine, [slug])
            await cache.close()
            await engine.dispose()

    @pytest.mark.asyncio
    async def test_drift_abort_explicit_v2_archiving_and_draft_isolation(self) -> None:
        db_url = _require_env("DATABASE_URL")
        redis_url = _require_env("REDIS_URL")
        published_slug = f"integration-versioned-{uuid4().hex[:8]}"
        draft_slug = f"integration-draft-{uuid4().hex[:8]}"
        archived_slug = f"integration-archived-{uuid4().hex[:8]}"

        engine = create_async_db_engine(db_url)
        cache = RedisBookCache(redis_url=redis_url, ttl_seconds=60, timeout_seconds=1.0)
        try:
            repo = PostgresBookRepository(engine)
            ingestion = BookIngestionService(repo, cache_invalidator=cache)
            reading = BookReadingService(repo, cache=cache)

            meta = BookMetadata(
                slug=published_slug,
                title="Versioned Story",
                author="Test Author",
                source_name="Project Gutenberg",
                source_url="https://www.gutenberg.org/ebooks/932",
                license="Public Domain",
            )
            v1_book = build_canonical_book(meta, _sample_gutenberg("Original text."))
            v2_book = build_canonical_book(meta, _sample_gutenberg("Revised canonical text."))

            res_v1 = await ingestion.ingest_book(v1_book, allow_new_version=False)
            assert res_v1.action == "publish_initial"
            assert res_v1.version_number == 1

            # Prime Redis cache with v1.
            ch_v1 = await reading.get_published_chapter(published_slug, 1)
            assert ch_v1.paragraphs[0].text == "Original text."

            # Drift with allow_new_version=False must abort without mutating v1.
            with pytest.raises(ContentDriftError):
                await ingestion.ingest_book(v2_book, allow_new_version=False)

            # Explicit new version archives v1, publishes v2, and invalidates Redis cache.
            res_v2 = await ingestion.ingest_book(v2_book, allow_new_version=True)
            assert res_v2.action == "publish_new_version"
            assert res_v2.version_number == 2

            async with engine.connect() as conn:
                statuses = list(
                    (
                        await conn.execute(
                            sa.select(
                                book_versions_table.c.version_number,
                                book_versions_table.c.status,
                            )
                            .select_from(
                                books_table.join(
                                    book_versions_table,
                                    book_versions_table.c.book_id == books_table.c.id,
                                )
                            )
                            .where(books_table.c.slug == published_slug)
                            .order_by(book_versions_table.c.version_number.asc())
                        )
                    ).all()
                )
            assert [(r.version_number, r.status) for r in statuses] == [
                (1, "archived"),
                (2, "published"),
            ]

            # Reading after publish returns v2 (cache was invalidated).
            ch_v2 = await reading.get_published_chapter(published_slug, 1)
            assert ch_v2.book_version_id == res_v2.book_version_id
            assert ch_v2.paragraphs[0].text == "Revised canonical text."

            # Insert draft-only and archived-only books directly; public API must hide both.
            now = datetime.now(UTC)
            async with engine.begin() as conn:
                for slug_val, status_val in ((draft_slug, "draft"), (archived_slug, "archived")):
                    bid = (
                        await conn.execute(
                            sa.insert(books_table)
                            .values(
                                slug=slug_val,
                                title=slug_val,
                                author="Hidden",
                                source_name="Test",
                                source_url="https://example.invalid",
                                license="Public Domain",
                                created_at=now,
                                updated_at=now,
                            )
                            .returning(books_table.c.id)
                        )
                    ).scalar_one()
                    vid = (
                        await conn.execute(
                            sa.insert(book_versions_table)
                            .values(
                                book_id=bid,
                                version_number=1,
                                content_hash=compute_text_hash(slug_val),
                                status=status_val,
                                published_at=None if status_val == "draft" else now,
                                created_at=now,
                            )
                            .returning(book_versions_table.c.id)
                        )
                    ).scalar_one()
                    cid = (
                        await conn.execute(
                            sa.insert(chapters_table)
                            .values(
                                book_version_id=vid,
                                chapter_number=1,
                                title=slug_val,
                                position=1,
                                created_at=now,
                            )
                            .returning(chapters_table.c.id)
                        )
                    ).scalar_one()
                    await conn.execute(
                        sa.insert(paragraphs_table).values(
                            chapter_id=cid,
                            position=1,
                            text="Must not be publicly visible.",
                            text_hash=compute_text_hash("Must not be publicly visible."),
                            created_at=now,
                        )
                    )

            app = create_app()
            app.dependency_overrides[get_book_reading_service] = lambda: reading
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://test",
            ) as client:
                catalog = (await client.get("/api/v1/books")).json()["books"]
                catalog_slugs = {b["slug"] for b in catalog}
                assert published_slug in catalog_slugs
                assert draft_slug not in catalog_slugs
                assert archived_slug not in catalog_slugs

                for hidden_slug in (draft_slug, archived_slug):
                    r_book = await client.get(f"/api/v1/books/{hidden_slug}")
                    assert r_book.status_code == 404
                    assert r_book.json()["error"]["code"] == "book_not_found"

                    r_ch = await client.get(f"/api/v1/books/{hidden_slug}/chapters/1")
                    assert r_ch.status_code == 404
                    assert r_ch.json()["error"]["code"] == "book_not_found"
        finally:
            for slug_val in (published_slug, draft_slug, archived_slug):
                await cache.invalidate_book(slug_val)
            await _cleanup_books(engine, [published_slug, draft_slug, archived_slug])
            await cache.close()
            await engine.dispose()
