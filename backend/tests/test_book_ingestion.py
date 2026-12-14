"""Offline unit tests for book ingestion use cases and CLI behavior."""

from __future__ import annotations

import json
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from app.application.book_ingestion import (
    BookIngestionService,
    ContentDriftError,
    IngestionResult,
    load_canonical_books_from_directory,
)
from app.cli import ingest_books
from app.domain.book_content import (
    BookContentError,
    CanonicalBook,
    decide_ingestion_action,
)


def _write_sample_book(
    root: Path,
    *,
    slug: str = "sample-book",
    body: str = "Hello world.",
) -> Path:
    book_dir = root / slug
    book_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "slug": slug,
        "title": "Sample Book",
        "author": "Test Author",
        "source_name": "Project Gutenberg",
        "source_url": "https://www.gutenberg.org/ebooks/999",
        "license": "Public Domain",
    }
    (book_dir / "book.json").write_text(json.dumps(manifest), encoding="utf-8")
    source = (
        "*** START OF THE PROJECT GUTENBERG EBOOK SAMPLE BOOK ***\n\n"
        f"{body}\n\n"
        "*** END OF THE PROJECT GUTENBERG EBOOK SAMPLE BOOK ***\n"
    )
    (book_dir / "source.txt").write_text(source, encoding="utf-8")
    return book_dir


class _InMemoryBookStore:
    """In-memory ingestion store mirroring PostgreSQL version immutability rules."""

    def __init__(self) -> None:
        self.versions_by_slug: dict[str, list[tuple[int, str, str, UUID]]] = {}

    async def ingest_canonical_book(
        self,
        book: CanonicalBook,
        *,
        allow_new_version: bool,
    ) -> IngestionResult:
        slug = book.metadata.slug
        versions = self.versions_by_slug.setdefault(slug, [])
        published = next((v for v in reversed(versions) if v[2] == "published"), None)
        existing_hash = published[1] if published is not None else None

        action = decide_ingestion_action(
            existing_hash,
            book.content_hash,
            allow_new_version=allow_new_version,
        )
        if action == "skip":
            assert published is not None
            return IngestionResult(
                slug=slug,
                action="skip",
                version_number=published[0],
                content_hash=published[1],
                book_version_id=published[3],
            )
        if action == "abort_drift":
            assert existing_hash is not None
            raise ContentDriftError(
                slug=slug,
                existing_hash=existing_hash,
                incoming_hash=book.content_hash,
            )

        if action == "publish_new_version":
            self.versions_by_slug[slug] = [
                (num, digest, "archived" if status == "published" else status, vid)
                for num, digest, status, vid in versions
            ]
            versions = self.versions_by_slug[slug]

        next_version = max((v[0] for v in versions), default=0) + 1
        version_id = uuid4()
        versions.append((next_version, book.content_hash, "published", version_id))
        return IngestionResult(
            slug=slug,
            action=action,
            version_number=next_version,
            content_hash=book.content_hash,
            book_version_id=version_id,
        )


class _RecordingCacheInvalidator:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.invalidated: list[str] = []

    async def invalidate_book(self, slug: str) -> None:
        if self.fail:
            raise ConnectionError("redis unavailable")
        self.invalidated.append(slug)


class TestDirectoryLoader:
    def test_missing_content_dir_raises(self, tmp_path: Path) -> None:
        with pytest.raises(BookContentError, match="does not exist"):
            load_canonical_books_from_directory(tmp_path / "missing")

    def test_empty_content_dir_raises(self, tmp_path: Path) -> None:
        with pytest.raises(BookContentError, match="no book directories"):
            load_canonical_books_from_directory(tmp_path)

    def test_missing_source_file_raises(self, tmp_path: Path) -> None:
        book_dir = _write_sample_book(tmp_path)
        (book_dir / "source.txt").unlink()
        with pytest.raises(BookContentError, match="missing source text"):
            load_canonical_books_from_directory(tmp_path)

    def test_duplicate_slugs_across_directories_raises(self, tmp_path: Path) -> None:
        _write_sample_book(tmp_path, slug="dir-a")
        dir_b = _write_sample_book(tmp_path, slug="dir-b")
        manifest = json.loads((dir_b / "book.json").read_text("utf-8"))
        manifest["slug"] = "dir-a"
        (dir_b / "book.json").write_text(json.dumps(manifest), encoding="utf-8")

        with pytest.raises(BookContentError, match="duplicate book slug"):
            load_canonical_books_from_directory(tmp_path)


class TestBookIngestionService:
    async def test_initial_ingest_then_idempotent_skip(self, tmp_path: Path) -> None:
        _write_sample_book(tmp_path)
        store = _InMemoryBookStore()
        cache = _RecordingCacheInvalidator()
        service = BookIngestionService(store, cache_invalidator=cache)

        first = await service.ingest_directory(tmp_path)
        assert len(first) == 1
        assert first[0].action == "publish_initial"
        assert first[0].version_number == 1
        assert cache.invalidated == ["sample-book"]

        second = await service.ingest_directory(tmp_path)
        assert second[0].action == "skip"
        assert second[0].book_version_id == first[0].book_version_id
        # Skipping does not trigger unnecessary cache eviction.
        assert cache.invalidated == ["sample-book"]

    async def test_content_drift_aborts_by_default_and_publishes_v2_when_allowed(
        self,
        tmp_path: Path,
    ) -> None:
        _write_sample_book(tmp_path, body="Version one text.")
        store = _InMemoryBookStore()
        cache = _RecordingCacheInvalidator()
        service = BookIngestionService(store, cache_invalidator=cache)

        first = await service.ingest_directory(tmp_path)
        assert first[0].version_number == 1

        _write_sample_book(tmp_path, body="Version two text.")

        with pytest.raises(ContentDriftError, match="publish-new-version"):
            await service.ingest_directory(tmp_path, allow_new_version=False)

        # Published v1 stays untouched after drift abort.
        assert len(store.versions_by_slug["sample-book"]) == 1
        assert store.versions_by_slug["sample-book"][0][2] == "published"

        second = await service.ingest_directory(tmp_path, allow_new_version=True)
        assert second[0].action == "publish_new_version"
        assert second[0].version_number == 2
        assert [v[2] for v in store.versions_by_slug["sample-book"]] == ["archived", "published"]
        assert cache.invalidated == ["sample-book", "sample-book"]

        # Explicitly asking to publish again with identical text is still a no-op.
        third = await service.ingest_directory(tmp_path, allow_new_version=True)
        assert third[0].action == "skip"
        assert third[0].version_number == 2

    async def test_cache_invalidation_failure_does_not_fail_publish(self, tmp_path: Path) -> None:
        _write_sample_book(tmp_path)
        store = _InMemoryBookStore()
        failing_cache = _RecordingCacheInvalidator(fail=True)
        service = BookIngestionService(store, cache_invalidator=failing_cache)

        results = await service.ingest_directory(tmp_path)
        assert results[0].action == "publish_initial"


class TestIngestBooksCli:
    def test_cli_returns_zero_on_success(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        async def fake_run_ingest(**kwargs):
            assert kwargs["content_dir"] == tmp_path
            assert kwargs["allow_new_version"] is True
            return [
                IngestionResult(
                    slug="sample-book",
                    action="publish_initial",
                    version_number=1,
                    content_hash="a" * 64,
                    book_version_id=uuid4(),
                )
            ]

        monkeypatch.setattr(ingest_books, "run_ingest", fake_run_ingest)
        code = ingest_books.main(["--content-dir", str(tmp_path), "--publish-new-version"])
        assert code == 0

    def test_cli_returns_two_on_content_drift(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        async def fake_run_ingest(**kwargs):
            raise ContentDriftError(slug="sample", existing_hash="a" * 64, incoming_hash="b" * 64)

        monkeypatch.setattr(ingest_books, "run_ingest", fake_run_ingest)
        code = ingest_books.main(["--content-dir", str(tmp_path)])
        assert code == 2

    def test_cli_returns_one_on_invalid_content(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        async def fake_run_ingest(**kwargs):
            raise BookContentError("bad manifest")

        monkeypatch.setattr(ingest_books, "run_ingest", fake_run_ingest)
        code = ingest_books.main(["--content-dir", str(tmp_path)])
        assert code == 1
