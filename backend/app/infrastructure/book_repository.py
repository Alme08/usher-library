"""PostgreSQL repository for canonical book ingestion and public reading.

Uses SQLAlchemy Core table definitions mapped explicitly to immutable domain
dataclasses so business logic and API contracts stay decoupled from ORM state.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import SQLAlchemyError

from app.application.book_ingestion import ContentDriftError, IngestionResult
from app.application.book_reading import DatabaseUnavailableError
from app.domain.book_content import (
    CanonicalBook,
    PublishedBookDetail,
    PublishedBookSummary,
    PublishedChapterDetail,
    PublishedChapterSummary,
    PublishedParagraph,
    PublishedVersionSummary,
    decide_ingestion_action,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine

_metadata = sa.MetaData()

books_table = sa.Table(
    "books",
    _metadata,
    sa.Column(
        "id",
        postgresql.UUID(as_uuid=True),
        primary_key=True,
        server_default=sa.text("gen_random_uuid()"),
    ),
    sa.Column("slug", sa.String(), nullable=False),
    sa.Column("title", sa.String(), nullable=False),
    sa.Column("author", sa.String(), nullable=False),
    sa.Column("source_name", sa.String(), nullable=False),
    sa.Column("source_url", sa.String(), nullable=False),
    sa.Column("license", sa.String(), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
)

book_versions_table = sa.Table(
    "book_versions",
    _metadata,
    sa.Column(
        "id",
        postgresql.UUID(as_uuid=True),
        primary_key=True,
        server_default=sa.text("gen_random_uuid()"),
    ),
    sa.Column("book_id", postgresql.UUID(as_uuid=True), nullable=False),
    sa.Column("version_number", sa.Integer(), nullable=False),
    sa.Column("content_hash", postgresql.CHAR(64), nullable=False),
    sa.Column("status", sa.String(), nullable=False),
    sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
)

chapters_table = sa.Table(
    "chapters",
    _metadata,
    sa.Column(
        "id",
        postgresql.UUID(as_uuid=True),
        primary_key=True,
        server_default=sa.text("gen_random_uuid()"),
    ),
    sa.Column("book_version_id", postgresql.UUID(as_uuid=True), nullable=False),
    sa.Column("chapter_number", sa.Integer(), nullable=False),
    sa.Column("title", sa.String(), nullable=False),
    sa.Column("position", sa.Integer(), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
)

paragraphs_table = sa.Table(
    "paragraphs",
    _metadata,
    sa.Column(
        "id",
        postgresql.UUID(as_uuid=True),
        primary_key=True,
        server_default=sa.text("gen_random_uuid()"),
    ),
    sa.Column("chapter_id", postgresql.UUID(as_uuid=True), nullable=False),
    sa.Column("position", sa.Integer(), nullable=False),
    sa.Column("text", sa.Text(), nullable=False),
    sa.Column("text_hash", postgresql.CHAR(64), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
)


class PostgresBookRepository:
    """Transactional PostgreSQL adapter for book ingestion and public reads."""

    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def ingest_canonical_book(
        self,
        book: CanonicalBook,
        *,
        allow_new_version: bool,
    ) -> IngestionResult:
        """Atomically publish, skip, or abort ingestion for a canonical book."""
        meta = book.metadata
        async with self._engine.begin() as conn:
            # Serialize concurrent ingests for the same slug even before the book row exists.
            await conn.execute(
                sa.text("SELECT pg_advisory_xact_lock(hashtext(:slug))"),
                {"slug": meta.slug},
            )

            book_row = (
                await conn.execute(
                    sa.select(books_table.c.id).where(books_table.c.slug == meta.slug)
                )
            ).first()

            existing_published = None
            book_id: UUID | None = book_row.id if book_row is not None else None
            if book_id is not None:
                existing_published = (
                    await conn.execute(
                        sa.select(
                            book_versions_table.c.id,
                            book_versions_table.c.version_number,
                            book_versions_table.c.content_hash,
                        )
                        .where(
                            book_versions_table.c.book_id == book_id,
                            book_versions_table.c.status == "published",
                        )
                        .order_by(book_versions_table.c.version_number.desc())
                        .limit(1)
                    )
                ).first()

            existing_hash = (
                existing_published.content_hash.strip()
                if existing_published is not None
                else None
            )
            action = decide_ingestion_action(
                existing_hash,
                book.content_hash,
                allow_new_version=allow_new_version,
            )

            if action == "skip":
                assert existing_published is not None
                return IngestionResult(
                    slug=meta.slug,
                    action="skip",
                    version_number=existing_published.version_number,
                    content_hash=existing_published.content_hash.strip(),
                    book_version_id=existing_published.id,
                )

            if action == "abort_drift":
                assert existing_hash is not None
                raise ContentDriftError(
                    slug=meta.slug,
                    existing_hash=existing_hash,
                    incoming_hash=book.content_hash,
                )

            now = datetime.now(UTC)
            if book_id is None:
                book_id = (
                    await conn.execute(
                        sa.insert(books_table)
                        .values(
                            slug=meta.slug,
                            title=meta.title,
                            author=meta.author,
                            source_name=meta.source_name,
                            source_url=meta.source_url,
                            license=meta.license,
                            created_at=now,
                            updated_at=now,
                        )
                        .returning(books_table.c.id)
                    )
                ).scalar_one()

            if action == "publish_new_version":
                await conn.execute(
                    sa.update(book_versions_table)
                    .where(
                        book_versions_table.c.book_id == book_id,
                        book_versions_table.c.status == "published",
                    )
                    .values(status="archived")
                )

            max_version = (
                await conn.execute(
                    sa.select(
                        sa.func.coalesce(sa.func.max(book_versions_table.c.version_number), 0)
                    ).where(book_versions_table.c.book_id == book_id)
                )
            ).scalar_one()
            next_version = int(max_version) + 1

            version_id: UUID = (
                await conn.execute(
                    sa.insert(book_versions_table)
                    .values(
                        book_id=book_id,
                        version_number=next_version,
                        content_hash=book.content_hash,
                        status="published",
                        published_at=now,
                        created_at=now,
                    )
                    .returning(book_versions_table.c.id)
                )
            ).scalar_one()

            for chapter in book.chapters:
                chapter_id: UUID = (
                    await conn.execute(
                        sa.insert(chapters_table)
                        .values(
                            book_version_id=version_id,
                            chapter_number=chapter.chapter_number,
                            title=chapter.title,
                            position=chapter.position,
                            created_at=now,
                        )
                        .returning(chapters_table.c.id)
                    )
                ).scalar_one()

                paragraph_rows = [
                    {
                        "chapter_id": chapter_id,
                        "position": paragraph.position,
                        "text": paragraph.text,
                        "text_hash": paragraph.text_hash,
                        "created_at": now,
                    }
                    for paragraph in chapter.paragraphs
                ]
                await conn.execute(sa.insert(paragraphs_table), paragraph_rows)

            return IngestionResult(
                slug=meta.slug,
                action=action,
                version_number=next_version,
                content_hash=book.content_hash,
                book_version_id=version_id,
            )

    async def list_published_books(self) -> tuple[PublishedBookSummary, ...]:
        """Return all books with an active published version ordered by slug."""
        try:
            async with self._engine.connect() as conn:
                # Subquery picks the highest published version per book using portable SQL.
                latest_published = (
                    sa.select(
                        book_versions_table.c.book_id.label("book_id"),
                        sa.func.max(book_versions_table.c.version_number).label(
                            "max_version_number"
                        ),
                    )
                    .where(book_versions_table.c.status == "published")
                    .group_by(book_versions_table.c.book_id)
                    .subquery("latest_published")
                )
                stmt = (
                    sa.select(
                        books_table.c.id.label("book_id"),
                        books_table.c.slug,
                        books_table.c.title,
                        books_table.c.author,
                        books_table.c.source_name,
                        books_table.c.source_url,
                        books_table.c.license,
                        book_versions_table.c.id.label("version_id"),
                        book_versions_table.c.version_number,
                        book_versions_table.c.content_hash,
                        book_versions_table.c.published_at,
                    )
                    .select_from(
                        books_table.join(
                            latest_published,
                            latest_published.c.book_id == books_table.c.id,
                        ).join(
                            book_versions_table,
                            sa.and_(
                                book_versions_table.c.book_id == latest_published.c.book_id,
                                book_versions_table.c.version_number
                                == latest_published.c.max_version_number,
                                book_versions_table.c.status == "published",
                            ),
                        )
                    )
                    .order_by(books_table.c.slug.asc())
                )
                rows = (await conn.execute(stmt)).all()
        except (SQLAlchemyError, OSError, TimeoutError) as exc:
            raise DatabaseUnavailableError(type(exc).__name__) from exc

        return tuple(
            PublishedBookSummary(
                id=row.book_id,
                slug=row.slug,
                title=row.title,
                author=row.author,
                source_name=row.source_name,
                source_url=row.source_url,
                license=row.license,
                active_version=PublishedVersionSummary(
                    id=row.version_id,
                    version_number=row.version_number,
                    content_hash=row.content_hash.strip(),
                    published_at=row.published_at,
                ),
            )
            for row in rows
        )

    async def get_published_book(self, slug: str) -> PublishedBookDetail | None:
        """Return a published book and its ordered chapter index, or None."""
        try:
            async with self._engine.connect() as conn:
                book_stmt = (
                    sa.select(
                        books_table.c.id.label("book_id"),
                        books_table.c.slug,
                        books_table.c.title,
                        books_table.c.author,
                        books_table.c.source_name,
                        books_table.c.source_url,
                        books_table.c.license,
                        book_versions_table.c.id.label("version_id"),
                        book_versions_table.c.version_number,
                        book_versions_table.c.content_hash,
                        book_versions_table.c.published_at,
                    )
                    .select_from(
                        books_table.join(
                            book_versions_table,
                            book_versions_table.c.book_id == books_table.c.id,
                        )
                    )
                    .where(
                        books_table.c.slug == slug,
                        book_versions_table.c.status == "published",
                    )
                    .order_by(book_versions_table.c.version_number.desc())
                    .limit(1)
                )
                book_row = (await conn.execute(book_stmt)).first()
                if book_row is None:
                    return None

                chapters_stmt = (
                    sa.select(
                        chapters_table.c.id,
                        chapters_table.c.chapter_number,
                        chapters_table.c.title,
                        chapters_table.c.position,
                        sa.func.count(paragraphs_table.c.id).label("paragraph_count"),
                    )
                    .select_from(
                        chapters_table.outerjoin(
                            paragraphs_table,
                            paragraphs_table.c.chapter_id == chapters_table.c.id,
                        )
                    )
                    .where(chapters_table.c.book_version_id == book_row.version_id)
                    .group_by(
                        chapters_table.c.id,
                        chapters_table.c.chapter_number,
                        chapters_table.c.title,
                        chapters_table.c.position,
                    )
                    .order_by(chapters_table.c.position.asc())
                )
                chapter_rows = (await conn.execute(chapters_stmt)).all()
        except (SQLAlchemyError, OSError, TimeoutError) as exc:
            raise DatabaseUnavailableError(type(exc).__name__) from exc

        book_summary = PublishedBookSummary(
            id=book_row.book_id,
            slug=book_row.slug,
            title=book_row.title,
            author=book_row.author,
            source_name=book_row.source_name,
            source_url=book_row.source_url,
            license=book_row.license,
            active_version=PublishedVersionSummary(
                id=book_row.version_id,
                version_number=book_row.version_number,
                content_hash=book_row.content_hash.strip(),
                published_at=book_row.published_at,
            ),
        )
        chapters = tuple(
            PublishedChapterSummary(
                id=row.id,
                chapter_number=row.chapter_number,
                title=row.title,
                position=row.position,
                paragraph_count=int(row.paragraph_count),
            )
            for row in chapter_rows
        )
        return PublishedBookDetail(book=book_summary, chapters=chapters)

    async def get_published_chapter(
        self,
        slug: str,
        chapter_number: int,
    ) -> PublishedChapterDetail | None:
        """Return a published chapter with its ordered paragraphs, or None."""
        try:
            async with self._engine.connect() as conn:
                version_stmt = (
                    sa.select(
                        book_versions_table.c.id.label("version_id"),
                        book_versions_table.c.content_hash,
                    )
                    .select_from(
                        books_table.join(
                            book_versions_table,
                            book_versions_table.c.book_id == books_table.c.id,
                        )
                    )
                    .where(
                        books_table.c.slug == slug,
                        book_versions_table.c.status == "published",
                    )
                    .order_by(book_versions_table.c.version_number.desc())
                    .limit(1)
                )
                version_row = (await conn.execute(version_stmt)).first()
                if version_row is None:
                    return None

                chapter_stmt = (
                    sa.select(
                        chapters_table.c.id,
                        chapters_table.c.chapter_number,
                        chapters_table.c.title,
                        chapters_table.c.position,
                    )
                    .where(
                        chapters_table.c.book_version_id == version_row.version_id,
                        chapters_table.c.chapter_number == chapter_number,
                    )
                    .limit(1)
                )
                chapter_row = (await conn.execute(chapter_stmt)).first()
                if chapter_row is None:
                    return None

                paragraphs_stmt = (
                    sa.select(
                        paragraphs_table.c.id,
                        paragraphs_table.c.position,
                        paragraphs_table.c.text,
                    )
                    .where(paragraphs_table.c.chapter_id == chapter_row.id)
                    .order_by(paragraphs_table.c.position.asc())
                )
                paragraph_rows = (await conn.execute(paragraphs_stmt)).all()
        except (SQLAlchemyError, OSError, TimeoutError) as exc:
            raise DatabaseUnavailableError(type(exc).__name__) from exc

        return PublishedChapterDetail(
            book_slug=slug,
            book_version_id=version_row.version_id,
            content_hash=version_row.content_hash.strip(),
            id=chapter_row.id,
            chapter_number=chapter_row.chapter_number,
            title=chapter_row.title,
            position=chapter_row.position,
            paragraphs=tuple(
                PublishedParagraph(id=row.id, position=row.position, text=row.text)
                for row in paragraph_rows
            ),
        )
