"""PostgreSQL repository for canonical-anchored annotations and highlights."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, cast
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.application.annotation_service import (
    MAX_ANNOTATIONS_LIMIT,
    AnnotationAlreadyExistsError,
    AnnotationInfrastructureError,
    AnnotationWithOwner,
)
from app.application.book_reading import BookNotFoundError, ChapterNotFoundError
from app.domain.annotations import AnnotationAuthor, AnnotationKind, AnnotationRecord
from app.domain.reader_profile import StyleOption
from app.infrastructure.book_repository import (
    book_versions_table,
    books_table,
    chapters_table,
    paragraphs_table,
)
from app.infrastructure.profile_repository import (
    handwriting_fonts_table,
    ink_styles_table,
)
from app.infrastructure.user_repository import audit_events_table, users_table

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine

_annotation_metadata = sa.MetaData()

annotations_table = sa.Table(
    "annotations",
    _annotation_metadata,
    sa.Column(
        "id",
        postgresql.UUID(as_uuid=True),
        primary_key=True,
        server_default=sa.text("gen_random_uuid()"),
    ),
    sa.Column("paragraph_id", postgresql.UUID(as_uuid=True), nullable=False),
    sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
    sa.Column("start_offset", sa.Integer(), nullable=False),
    sa.Column("end_offset", sa.Integer(), nullable=False),
    sa.Column("selected_text", sa.Text(), nullable=False),
    sa.Column("kind", sa.String(), nullable=False),
    sa.Column("body", sa.Text(), nullable=True),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
)


def _style_option(row: Any, prefix: str) -> StyleOption | None:
    sid = getattr(row, f"{prefix}_id")
    if sid is None:
        return None
    return StyleOption(
        id=sid,
        slug=getattr(row, f"{prefix}_slug"),
        display_name=getattr(row, f"{prefix}_display_name"),
        asset_path=getattr(row, f"{prefix}_asset_path"),
    )


def _comment_counts_subquery() -> sa.Subquery:
    from app.infrastructure.comment_repository import comments_table

    comment_authors = users_table.alias("comment_authors")
    return (
        sa.select(
            comments_table.c.annotation_id.label("annotation_id"),
            sa.func.count(comments_table.c.id).label("comment_count"),
        )
        .select_from(
            comments_table.join(
                comment_authors,
                comments_table.c.user_id == comment_authors.c.id,
            )
        )
        .where(
            sa.and_(
                comments_table.c.parent_comment_id.is_(None),
                comments_table.c.deleted_at.is_(None),
                comments_table.c.moderation_status == "visible",
                comment_authors.c.status == "active",
            )
        )
        .group_by(comments_table.c.annotation_id)
        .subquery("comment_counts")
    )


def _annotation_select() -> sa.Select[Any]:
    hf = handwriting_fonts_table.alias("hf")
    ink = ink_styles_table.alias("ink")
    counts = _comment_counts_subquery()
    return (
        sa.select(
            annotations_table.c.id,
            annotations_table.c.paragraph_id,
            annotations_table.c.user_id,
            annotations_table.c.start_offset,
            annotations_table.c.end_offset,
            annotations_table.c.selected_text,
            annotations_table.c.kind,
            annotations_table.c.body,
            annotations_table.c.created_at,
            annotations_table.c.updated_at,
            users_table.c.username,
            users_table.c.display_name,
            hf.c.id.label("hf_id"),
            hf.c.slug.label("hf_slug"),
            hf.c.display_name.label("hf_display_name"),
            hf.c.asset_path.label("hf_asset_path"),
            ink.c.id.label("ink_id"),
            ink.c.slug.label("ink_slug"),
            ink.c.display_name.label("ink_display_name"),
            ink.c.asset_path.label("ink_asset_path"),
            sa.func.coalesce(counts.c.comment_count, 0).label("comment_count"),
        )
        .select_from(
            annotations_table.join(users_table, annotations_table.c.user_id == users_table.c.id)
            .outerjoin(hf, users_table.c.handwriting_font_id == hf.c.id)
            .outerjoin(ink, users_table.c.ink_style_id == ink.c.id)
            .outerjoin(counts, annotations_table.c.id == counts.c.annotation_id)
        )
    )


def _row_to_record(row: Any) -> AnnotationRecord:
    return AnnotationRecord(
        id=row.id,
        paragraph_id=row.paragraph_id,
        start_offset=row.start_offset,
        end_offset=row.end_offset,
        selected_text=row.selected_text,
        kind=cast(AnnotationKind, row.kind),
        body=row.body,
        created_at=row.created_at,
        updated_at=row.updated_at,
        author=AnnotationAuthor(
            username=row.username,
            display_name=row.display_name,
            handwriting_font=_style_option(row, "hf"),
            ink_style=_style_option(row, "ink"),
        ),
        comment_count=int(getattr(row, "comment_count", 0) or 0),
    )


class PostgresAnnotationRepository:
    """Authoritative PostgreSQL adapter for annotations and audit events."""

    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def list_chapter_annotations(
        self,
        *,
        slug: str,
        chapter_number: int,
        paragraph_id: UUID | None = None,
        limit: int = MAX_ANNOTATIONS_LIMIT,
    ) -> list[AnnotationRecord]:
        """List active annotations of active readers for a published chapter."""
        try:
            async with self._engine.connect() as conn:
                book_row = (
                    await conn.execute(
                        sa.select(books_table.c.id, book_versions_table.c.id.label("version_id"))
                        .select_from(
                            books_table.join(
                                book_versions_table,
                                sa.and_(
                                    book_versions_table.c.book_id == books_table.c.id,
                                    book_versions_table.c.status == "published",
                                ),
                            )
                        )
                        .where(books_table.c.slug == slug)
                        .order_by(book_versions_table.c.version_number.desc())
                        .limit(1)
                    )
                ).first()
                if book_row is None:
                    raise BookNotFoundError(slug)

                chapter_row = (
                    await conn.execute(
                        sa.select(chapters_table.c.id).where(
                            sa.and_(
                                chapters_table.c.book_version_id == book_row.version_id,
                                chapters_table.c.chapter_number == chapter_number,
                            )
                        )
                    )
                ).first()
                if chapter_row is None:
                    raise ChapterNotFoundError(slug, chapter_number)

                hf = handwriting_fonts_table.alias("hf")
                ink = ink_styles_table.alias("ink")
                counts = _comment_counts_subquery()
                conditions = [
                    paragraphs_table.c.chapter_id == chapter_row.id,
                    annotations_table.c.deleted_at.is_(None),
                    users_table.c.status == "active",
                ]
                if paragraph_id is not None:
                    conditions.append(annotations_table.c.paragraph_id == paragraph_id)

                stmt = (
                    sa.select(
                        annotations_table.c.id,
                        annotations_table.c.paragraph_id,
                        annotations_table.c.user_id,
                        annotations_table.c.start_offset,
                        annotations_table.c.end_offset,
                        annotations_table.c.selected_text,
                        annotations_table.c.kind,
                        annotations_table.c.body,
                        annotations_table.c.created_at,
                        annotations_table.c.updated_at,
                        users_table.c.username,
                        users_table.c.display_name,
                        hf.c.id.label("hf_id"),
                        hf.c.slug.label("hf_slug"),
                        hf.c.display_name.label("hf_display_name"),
                        hf.c.asset_path.label("hf_asset_path"),
                        ink.c.id.label("ink_id"),
                        ink.c.slug.label("ink_slug"),
                        ink.c.display_name.label("ink_display_name"),
                        ink.c.asset_path.label("ink_asset_path"),
                        sa.func.coalesce(counts.c.comment_count, 0).label("comment_count"),
                    )
                    .select_from(
                        annotations_table.join(
                            paragraphs_table,
                            annotations_table.c.paragraph_id == paragraphs_table.c.id,
                        )
                        .join(users_table, annotations_table.c.user_id == users_table.c.id)
                        .outerjoin(hf, users_table.c.handwriting_font_id == hf.c.id)
                        .outerjoin(ink, users_table.c.ink_style_id == ink.c.id)
                        .outerjoin(counts, annotations_table.c.id == counts.c.annotation_id)
                    )
                    .where(sa.and_(*conditions))
                    .order_by(
                        paragraphs_table.c.position.asc(),
                        annotations_table.c.start_offset.asc(),
                        annotations_table.c.created_at.asc(),
                        annotations_table.c.id.asc(),
                    )
                    .limit(limit)
                )
                rows = (await conn.execute(stmt)).all()
        except (BookNotFoundError, ChapterNotFoundError):
            raise
        except (SQLAlchemyError, OSError, TimeoutError) as exc:
            raise AnnotationInfrastructureError(
                f"chapter annotations query failed: {type(exc).__name__}"
            ) from exc

        return [_row_to_record(row) for row in rows]

    async def get_published_paragraph_text(self, paragraph_id: UUID) -> str | None:
        """Return canonical plain text only if the paragraph belongs to a published version."""
        try:
            async with self._engine.connect() as conn:
                row = (
                    await conn.execute(
                        sa.select(paragraphs_table.c.text)
                        .select_from(
                            paragraphs_table.join(
                                chapters_table,
                                paragraphs_table.c.chapter_id == chapters_table.c.id,
                            ).join(
                                book_versions_table,
                                sa.and_(
                                    chapters_table.c.book_version_id == book_versions_table.c.id,
                                    book_versions_table.c.status == "published",
                                ),
                            )
                        )
                        .where(paragraphs_table.c.id == paragraph_id)
                    )
                ).first()
        except (SQLAlchemyError, OSError, TimeoutError) as exc:
            raise AnnotationInfrastructureError(
                f"paragraph lookup failed: {type(exc).__name__}"
            ) from exc

        return row.text if row is not None else None

    async def create_annotation(
        self,
        *,
        paragraph_id: UUID,
        user_id: UUID,
        start_offset: int,
        end_offset: int,
        selected_text: str,
        kind: AnnotationKind,
        body: str | None,
        now: datetime,
    ) -> AnnotationRecord:
        """Insert a validated annotation and return it joined with public author styles."""
        try:
            async with self._engine.begin() as conn:
                new_id = (
                    await conn.execute(
                        sa.insert(annotations_table)
                        .values(
                            paragraph_id=paragraph_id,
                            user_id=user_id,
                            start_offset=start_offset,
                            end_offset=end_offset,
                            selected_text=selected_text,
                            kind=kind,
                            body=body,
                            created_at=now,
                            updated_at=now,
                            deleted_at=None,
                        )
                        .returning(annotations_table.c.id)
                    )
                ).scalar_one()

                row = (
                    await conn.execute(
                        _annotation_select().where(annotations_table.c.id == new_id)
                    )
                ).one()
        except IntegrityError as exc:
            err_text = str(exc.orig).lower() if exc.orig is not None else str(exc).lower()
            if "uq_annotations_active_paragraph_user_range" in err_text or "unique" in err_text:
                raise AnnotationAlreadyExistsError(
                    "You already have an active annotation on this exact passage."
                ) from exc
            raise AnnotationInfrastructureError(
                f"annotation insert integrity error: {type(exc).__name__}"
            ) from exc
        except (SQLAlchemyError, OSError, TimeoutError) as exc:
            raise AnnotationInfrastructureError(
                f"annotation insert failed: {type(exc).__name__}"
            ) from exc

        return _row_to_record(row)

    async def get_active_annotation_with_owner(
        self,
        annotation_id: UUID,
    ) -> AnnotationWithOwner | None:
        """Fetch an active (non-deleted) annotation together with its owning ``user_id``."""
        try:
            async with self._engine.connect() as conn:
                row = (
                    await conn.execute(
                        _annotation_select().where(
                            sa.and_(
                                annotations_table.c.id == annotation_id,
                                annotations_table.c.deleted_at.is_(None),
                            )
                        )
                    )
                ).first()
        except (SQLAlchemyError, OSError, TimeoutError) as exc:
            raise AnnotationInfrastructureError(
                f"annotation lookup failed: {type(exc).__name__}"
            ) from exc

        if row is None:
            return None
        return AnnotationWithOwner(annotation=_row_to_record(row), owner_user_id=row.user_id)

    async def update_annotation_to_note(
        self,
        annotation_id: UUID,
        *,
        body: str,
        updated_at: datetime,
    ) -> AnnotationRecord | None:
        """Update an active annotation's body (and promote highlight -> note if needed)."""
        try:
            async with self._engine.begin() as conn:
                result = await conn.execute(
                    sa.update(annotations_table)
                    .where(
                        sa.and_(
                            annotations_table.c.id == annotation_id,
                            annotations_table.c.deleted_at.is_(None),
                        )
                    )
                    .values(kind="note", body=body, updated_at=updated_at)
                    .returning(annotations_table.c.id)
                )
                if result.first() is None:
                    return None
                row = (
                    await conn.execute(
                        _annotation_select().where(annotations_table.c.id == annotation_id)
                    )
                ).first()
        except (SQLAlchemyError, OSError, TimeoutError) as exc:
            raise AnnotationInfrastructureError(
                f"annotation update failed: {type(exc).__name__}"
            ) from exc

        return _row_to_record(row) if row is not None else None

    async def soft_delete_annotation(
        self,
        annotation_id: UUID,
        *,
        deleted_at: datetime,
    ) -> bool:
        """Mark an active annotation as soft-deleted."""
        try:
            async with self._engine.begin() as conn:
                result = await conn.execute(
                    sa.update(annotations_table)
                    .where(
                        sa.and_(
                            annotations_table.c.id == annotation_id,
                            annotations_table.c.deleted_at.is_(None),
                        )
                    )
                    .values(deleted_at=deleted_at, updated_at=deleted_at)
                    .returning(annotations_table.c.id)
                )
                return result.first() is not None
        except (SQLAlchemyError, OSError, TimeoutError) as exc:
            raise AnnotationInfrastructureError(
                f"annotation delete failed: {type(exc).__name__}"
            ) from exc

    async def record_audit_event(
        self,
        *,
        actor_user_id: UUID | None,
        action: str,
        target_type: str,
        target_id: UUID | None = None,
        metadata: dict[str, object] | None = None,
    ) -> None:
        """Append an immutable audit event row."""
        now = datetime.now(UTC)
        try:
            async with self._engine.begin() as conn:
                await conn.execute(
                    sa.insert(audit_events_table).values(
                        actor_user_id=actor_user_id,
                        action=action,
                        target_type=target_type,
                        target_id=target_id,
                        metadata=metadata,
                        created_at=now,
                    )
                )
        except (SQLAlchemyError, OSError, TimeoutError) as exc:
            raise AnnotationInfrastructureError(
                f"audit event insert failed: {type(exc).__name__}"
            ) from exc
