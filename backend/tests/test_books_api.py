"""Offline API, cache, and error-envelope tests for ``/api/v1/books``."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from fastapi.testclient import TestClient

from app.api.books import get_book_reading_service
from app.application.book_reading import BookReadingService, DatabaseUnavailableError
from app.domain.book_content import (
    PublishedBookDetail,
    PublishedBookSummary,
    PublishedChapterDetail,
    PublishedChapterSummary,
    PublishedParagraph,
    PublishedVersionSummary,
)
from app.infrastructure.book_cache import RedisBookCache
from app.main import create_app


def _sample_fixtures() -> tuple[PublishedBookSummary, PublishedBookDetail, PublishedChapterDetail]:
    book_id = uuid4()
    version_id = uuid4()
    chapter_id = uuid4()
    published_at = datetime(2026, 12, 13, 20, 0, 0, tzinfo=UTC)
    content_hash = "a" * 64

    summary = PublishedBookSummary(
        id=book_id,
        slug="the-fall-of-the-house-of-usher",
        title="The Fall of the House of Usher",
        author="Edgar Allan Poe",
        source_name="Project Gutenberg",
        source_url="https://www.gutenberg.org/ebooks/932",
        license="Public Domain",
        active_version=PublishedVersionSummary(
            id=version_id,
            version_number=1,
            content_hash=content_hash,
            published_at=published_at,
        ),
    )
    book_detail = PublishedBookDetail(
        book=summary,
        chapters=(
            PublishedChapterSummary(
                id=chapter_id,
                chapter_number=1,
                title="The Fall of the House of Usher",
                position=1,
                paragraph_count=2,
            ),
        ),
    )
    chapter_detail = PublishedChapterDetail(
        book_slug=summary.slug,
        book_version_id=version_id,
        content_hash=content_hash,
        id=chapter_id,
        chapter_number=1,
        title="The Fall of the House of Usher",
        position=1,
        paragraphs=(
            PublishedParagraph(id=uuid4(), position=1, text="Epigraph line 1\nEpigraph line 2"),
            PublishedParagraph(id=uuid4(), position=2, text="During the whole of a dull day."),
        ),
    )
    return summary, book_detail, chapter_detail


class _FakeBookRepository:
    def __init__(
        self,
        *,
        books: list[PublishedBookDetail] | None = None,
        chapters: dict[tuple[str, int], PublishedChapterDetail] | None = None,
        error: Exception | None = None,
    ) -> None:
        self._books = {b.book.slug: b for b in (books or [])}
        self._chapters = chapters or {}
        self._error = error
        self.list_calls = 0
        self.book_calls = 0
        self.chapter_calls = 0

    async def list_published_books(self) -> tuple[PublishedBookSummary, ...]:
        self.list_calls += 1
        if self._error is not None:
            raise self._error
        return tuple(self._books[slug].book for slug in sorted(self._books))

    async def get_published_book(self, slug: str) -> PublishedBookDetail | None:
        self.book_calls += 1
        if self._error is not None:
            raise self._error
        return self._books.get(slug)

    async def get_published_chapter(
        self,
        slug: str,
        chapter_number: int,
    ) -> PublishedChapterDetail | None:
        self.chapter_calls += 1
        if self._error is not None:
            raise self._error
        return self._chapters.get((slug, chapter_number))


class _FakeBookCache:
    def __init__(self, *, fail_reads: bool = False, fail_writes: bool = False) -> None:
        self.fail_reads = fail_reads
        self.fail_writes = fail_writes
        self.catalog: tuple[PublishedBookSummary, ...] | None = None
        self.books: dict[str, PublishedBookDetail] = {}
        self.chapters: dict[tuple[str, int], PublishedChapterDetail] = {}

    async def get_catalog(self) -> tuple[PublishedBookSummary, ...] | None:
        if self.fail_reads:
            raise ConnectionError("redis down on read")
        return self.catalog

    async def set_catalog(self, books: tuple[PublishedBookSummary, ...]) -> None:
        if self.fail_writes:
            raise ConnectionError("redis down on write")
        self.catalog = books

    async def get_book(self, slug: str) -> PublishedBookDetail | None:
        if self.fail_reads:
            raise ConnectionError("redis down on read")
        return self.books.get(slug)

    async def set_book(self, detail: PublishedBookDetail) -> None:
        if self.fail_writes:
            raise ConnectionError("redis down on write")
        self.books[detail.book.slug] = detail

    async def get_chapter(
        self,
        slug: str,
        chapter_number: int,
    ) -> PublishedChapterDetail | None:
        if self.fail_reads:
            raise ConnectionError("redis down on read")
        return self.chapters.get((slug, chapter_number))

    async def set_chapter(self, detail: PublishedChapterDetail) -> None:
        if self.fail_writes:
            raise ConnectionError("redis down on write")
        self.chapters[(detail.book_slug, detail.chapter_number)] = detail


def _build_client(
    repo: _FakeBookRepository,
    cache: _FakeBookCache | None = None,
    *,
    raise_server_exceptions: bool = True,
) -> TestClient:
    app = create_app()
    service = BookReadingService(repo, cache=cache)
    app.dependency_overrides[get_book_reading_service] = lambda: service
    return TestClient(app, raise_server_exceptions=raise_server_exceptions)


class TestBooksReadEndpoints:
    def test_list_books_returns_catalog_with_etag_and_304(self) -> None:
        summary, book_detail, chapter_detail = _sample_fixtures()
        repo = _FakeBookRepository(
            books=[book_detail],
            chapters={(summary.slug, 1): chapter_detail},
        )
        cache = _FakeBookCache()
        client = _build_client(repo, cache)

        res = client.get("/api/v1/books")
        assert res.status_code == 200
        assert "ETag" in res.headers
        assert "public" in res.headers["Cache-Control"]
        body = res.json()
        assert len(body["books"]) == 1
        assert body["books"][0]["slug"] == summary.slug
        assert body["books"][0]["active_version"]["version_number"] == 1
        assert body["books"][0]["active_version"]["content_hash"] == "a" * 64
        assert repo.list_calls == 1

        # Second call hits cache and matches If-None-Match -> 304 without body.
        etag = res.headers["ETag"]
        res_304 = client.get("/api/v1/books", headers={"If-None-Match": etag})
        assert res_304.status_code == 304
        assert res_304.content == b""
        assert res_304.headers["ETag"] == etag
        assert repo.list_calls == 1

    def test_get_book_detail_returns_chapters_and_supports_weak_etag_304(self) -> None:
        summary, book_detail, chapter_detail = _sample_fixtures()
        repo = _FakeBookRepository(
            books=[book_detail],
            chapters={(summary.slug, 1): chapter_detail},
        )
        client = _build_client(repo, _FakeBookCache())

        res = client.get(f"/api/v1/books/{summary.slug}")
        assert res.status_code == 200
        assert res.headers["ETag"] == f'"{summary.active_version.content_hash}"'
        data = res.json()
        assert data["slug"] == summary.slug
        assert len(data["chapters"]) == 1
        assert data["chapters"][0]["chapter_number"] == 1
        assert data["chapters"][0]["paragraph_count"] == 2

        weak = f'W/"{summary.active_version.content_hash}"'
        res_304 = client.get(f"/api/v1/books/{summary.slug}", headers={"If-None-Match": weak})
        assert res_304.status_code == 304

        res_200 = client.get(
            f"/api/v1/books/{summary.slug}",
            headers={"If-None-Match": '"different-etag"'},
        )
        assert res_200.status_code == 200

    def test_get_chapter_returns_ordered_paragraphs_and_version_id(self) -> None:
        summary, book_detail, chapter_detail = _sample_fixtures()
        repo = _FakeBookRepository(
            books=[book_detail],
            chapters={(summary.slug, 1): chapter_detail},
        )
        cache = _FakeBookCache()
        client = _build_client(repo, cache)

        res = client.get(f"/api/v1/books/{summary.slug}/chapters/1")
        assert res.status_code == 200
        assert res.headers["ETag"] == f'"{summary.active_version.content_hash}"'
        data = res.json()
        assert data["book_slug"] == summary.slug
        assert data["book_version_id"] == str(summary.active_version.id)
        assert data["chapter_number"] == 1
        assert [p["position"] for p in data["paragraphs"]] == [1, 2]
        assert data["paragraphs"][0]["text"] == "Epigraph line 1\nEpigraph line 2"
        assert repo.chapter_calls == 1

        # Second call served from cache.
        res2 = client.get(f"/api/v1/books/{summary.slug}/chapters/1")
        assert res2.status_code == 200
        assert repo.chapter_calls == 1


class TestFailOpenCacheAndErrors:
    def test_redis_read_and_write_failures_fail_open_to_repository(self) -> None:
        summary, book_detail, chapter_detail = _sample_fixtures()
        repo = _FakeBookRepository(
            books=[book_detail],
            chapters={(summary.slug, 1): chapter_detail},
        )
        broken_cache = _FakeBookCache(fail_reads=True, fail_writes=True)
        client = _build_client(repo, broken_cache)

        assert client.get("/api/v1/books").status_code == 200
        assert client.get(f"/api/v1/books/{summary.slug}").status_code == 200
        assert client.get(f"/api/v1/books/{summary.slug}/chapters/1").status_code == 200
        assert repo.list_calls == 1
        assert repo.book_calls == 1
        assert repo.chapter_calls == 1

    def test_unknown_book_returns_404_with_structured_envelope(self) -> None:
        client = _build_client(_FakeBookRepository())

        res_book = client.get("/api/v1/books/does-not-exist")
        assert res_book.status_code == 404
        assert res_book.json()["error"]["code"] == "book_not_found"

        res_chapter = client.get("/api/v1/books/does-not-exist/chapters/1")
        assert res_chapter.status_code == 404
        assert res_chapter.json()["error"]["code"] == "book_not_found"

    def test_unknown_chapter_on_existing_book_returns_404_chapter_not_found(self) -> None:
        summary, book_detail, chapter_detail = _sample_fixtures()
        repo = _FakeBookRepository(
            books=[book_detail],
            chapters={(summary.slug, 1): chapter_detail},
        )
        client = _build_client(repo)

        res = client.get(f"/api/v1/books/{summary.slug}/chapters/99")
        assert res.status_code == 404
        assert res.json()["error"]["code"] == "chapter_not_found"

    def test_invalid_chapter_number_returns_422_validation_error(self) -> None:
        client = _build_client(_FakeBookRepository())

        for bad_chapter in ("0", "-1", "abc"):
            res = client.get(f"/api/v1/books/the-fall-of-the-house-of-usher/chapters/{bad_chapter}")
            assert res.status_code == 422
            body = res.json()
            assert body["error"]["code"] == "validation_error"
            assert isinstance(body["error"]["message"], str)

    def test_mutating_methods_rejected_with_405_structured_error(self) -> None:
        client = _build_client(_FakeBookRepository())

        res = client.post("/api/v1/books", json={})
        assert res.status_code == 405
        assert res.json()["error"]["code"] == "method_not_allowed"

    def test_database_unavailable_returns_503_without_leaking_internals(self) -> None:
        repo = _FakeBookRepository(error=DatabaseUnavailableError("secret_password_dsn"))
        client = _build_client(repo)

        res = client.get("/api/v1/books")
        assert res.status_code == 503
        body = res.json()
        assert body["error"]["code"] == "service_unavailable"
        assert "secret_password_dsn" not in res.text

    def test_unexpected_exception_returns_500_without_stack_trace(self) -> None:
        repo = _FakeBookRepository(error=RuntimeError("boom internal sql detail"))
        client = _build_client(repo, raise_server_exceptions=False)

        res = client.get("/api/v1/books")
        assert res.status_code == 500
        body = res.json()
        assert body["error"]["code"] == "internal_error"
        assert "boom internal sql detail" not in res.text
        assert "Traceback" not in res.text


class _FakeAsyncRedis:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.store: dict[str, str] = {}
        self.closed = False

    async def get(self, key: str) -> str | None:
        if self.fail:
            raise ConnectionError("redis unreachable")
        return self.store.get(key)

    async def set(self, key: str, value: str, *, ex: int) -> None:
        if self.fail:
            raise ConnectionError("redis unreachable")
        self.store[key] = value

    async def scan_iter(self, *, match: str):
        prefix = match.rstrip("*")
        for key in list(self.store):
            if key.startswith(prefix):
                yield key

    async def delete(self, *keys: str) -> None:
        for key in keys:
            self.store.pop(key, None)

    async def aclose(self) -> None:
        self.closed = True


class TestRedisBookCacheAdapter:
    async def test_round_trip_and_invalidation(self) -> None:
        summary, book_detail, chapter_detail = _sample_fixtures()
        fake_redis = _FakeAsyncRedis()
        cache = RedisBookCache(redis_url="redis://unused:6379/0", ttl_seconds=60)
        cache._client = fake_redis

        await cache.set_catalog((summary,))
        await cache.set_book(book_detail)
        await cache.set_chapter(chapter_detail)

        assert await cache.get_catalog() == (summary,)
        assert await cache.get_book(summary.slug) == book_detail
        assert await cache.get_chapter(summary.slug, 1) == chapter_detail

        await cache.invalidate_book(summary.slug)
        assert await cache.get_catalog() is None
        assert await cache.get_book(summary.slug) is None
        assert await cache.get_chapter(summary.slug, 1) is None

        await cache.close()
        assert fake_redis.closed is True

    async def test_corrupt_json_and_connection_errors_return_none(self) -> None:
        fake_redis = _FakeAsyncRedis()
        fake_redis.store["usher:books:v1:catalog"] = "{not-valid-json"
        fake_redis.store["usher:books:v1:book:usher"] = '{"missing": "fields"}'
        cache = RedisBookCache(redis_url="redis://unused:6379/0")
        cache._client = fake_redis

        assert await cache.get_catalog() is None
        assert await cache.get_book("usher") is None

        fake_redis.fail = True
        assert await cache.get_catalog() is None
        await cache.set_catalog(())  # Must not raise
        await cache.invalidate_book("usher")  # Must not raise
