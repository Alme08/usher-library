"""PostgreSQL repository for flat comments attached to annotations."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, cast
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import SQLAlchemyError

from app.application.comment_service import (
    CommentInfrastructureError,
    CommentWithOwner,
)
from app.domain.comments import (
    CommentAuthor,
    CommentItem,
    ModerationStatus,
    RawCommentRow,
)
from app.domain.reader_profile import StyleOption
from app.infrastructure.annotation_repository import annotations_table
from app.infrastructure.profile_repository import ink_styles_table
from app.infrastructure.user_repository import audit_events_table, users_table

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine

_comment_metadata = sa.MetaData()

comments_table = sa.Table(
    "comments",
    _comment_metadata,
    sa.Column(
        "id",
        postgresql.UUID(as_uuid=True),
        primary_key=True,
        server_default=sa.text("gen_random_uuid()"),
    ),
    sa.Column("annotation_id", postgresql.UUID(as_uuid=True), nullable=False),
    sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
    sa.Column("parent_comment_id", postgresql.UUID(as_uuid=True), nullable=True),
    sa.Column("body", sa.Text(), nullable=False),
    sa.Column("moderation_status", sa.String(), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
)


def _ink_option(row: Any) -> StyleOption | None:
    if row.ink_id is None:
        return None
    return StyleOption(
        id=row.ink_id,
        slug=row.ink_slug,
        display_name=row.ink_display_name,
        asset_path=row.ink_asset_path,
    )


def _comment_select() -> sa.Select[Any]:
    ink = ink_styles_table.alias("ink")
    return (
        sa.select(
            comments_table.c.id,
            comments_table.c.annotation_id,
            comments_table.c.user_id,
            comments_table.c.parent_comment_id,
            comments_table.c.body,
            comments_table.c.moderation_status,
            comments_table.c.created_at,
            comments_table.c.updated_at,
            comments_table.c.deleted_at,
            users_table.c.username,
            users_table.c.display_name,
            users_table.c.status.label("author_status"),
            ink.c.id.label("ink_id"),
            ink.c.slug.label("ink_slug"),
            ink.c.display_name.label("ink_display_name"),
            ink.c.asset_path.label("ink_asset_path"),
        )
        .select_from(
            comments_table.join(
                users_table, comments_table.c.user_id == users_table.c.id
            ).outerjoin(ink, users_table.c.ink_style_id == ink.c.id)
        )
    )


def _row_to_item(row: Any) -> CommentItem:
    return CommentItem(
        id=row.id,
        annotation_id=row.annotation_id,
        body=row.body,
        created_at=row.created_at,
        updated_at=row.updated_at,
        author=CommentAuthor(
            username=row.username,
            display_name=row.display_name,
            ink_style=_ink_option(row),
        ),
    )


def _row_to_raw(row: Any) -> RawCommentRow:
    return RawCommentRow(
        id=row.id,
        annotation_id=row.annotation_id,
        parent_comment_id=row.parent_comment_id,
        body=row.body,
        moderation_status=cast(ModerationStatus, row.moderation_status),
        created_at=row.created_at,
        updated_at=row.updated_at,
        deleted_at=row.deleted_at,
        author_active=row.author_status == "active",
        author=CommentAuthor(
            username=row.username,
            display_name=row.display_name,
            ink_style=_ink_option(row),
        ),
    )


class PostgresCommentRepository:
    """Authoritative PostgreSQL adapter for annotation comments and audit events."""

    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def annotation_is_publicly_active(self, annotation_id: UUID) -> bool:
        """Return True iff the annotation exists, is not deleted, and its author is active."""
        try:
            async with self._engine.connect() as conn:
                row = (
                    await conn.execute(
                        sa.select(annotations_table.c.id)
                        .select_from(
                            annotations_table.join(
                                users_table,
                                annotations_table.c.user_id == users_table.c.id,
                            )
                        )
                        .where(
                            sa.and_(
                                annotations_table.c.id == annotation_id,
                                annotations_table.c.deleted_at.is_(None),
                                users_table.c.status == "active",
                            )
                        )
                    )
                ).first()
        except (SQLAlchemyError, OSError, TimeoutError) as exc:
            raise CommentInfrastructureError(
                f"annotation visibility lookup failed: {type(exc).__name__}"
            ) from exc
        return row is not None

    async def list_raw_comments_for_annotation(
        self,
        annotation_id: UUID,
    ) -> list[RawCommentRow]:
        """Load top-level comment rows for an annotation ordered chronologically."""
        try:
            async with self._engine.connect() as conn:
                rows = (
                    await conn.execute(
                        _comment_select()
                        .where(
                            sa.and_(
                                comments_table.c.annotation_id == annotation_id,
                                comments_table.c.parent_comment_id.is_(None),
                            )
                        )
                        .order_by(comments_table.c.created_at.asc(), comments_table.c.id.asc())
                    )
                ).all()
        except (SQLAlchemyError, OSError, TimeoutError) as exc:
            raise CommentInfrastructureError(
                f"comment list query failed: {type(exc).__name__}"
            ) from exc

        return [_row_to_raw(row) for row in rows]

    async def create_comment(
        self,
        *,
        annotation_id: UUID,
        user_id: UUID,
        body: str,
        now: datetime,
    ) -> CommentItem:
        """Insert a visible flat comment and return it joined with author ink style."""
        try:
            async with self._engine.begin() as conn:
                new_id = (
                    await conn.execute(
                        sa.insert(comments_table)
                        .values(
                            annotation_id=annotation_id,
                            user_id=user_id,
                            parent_comment_id=None,
                            body=body,
                            moderation_status="visible",
                            created_at=now,
                            updated_at=now,
                            deleted_at=None,
                        )
                        .returning(comments_table.c.id)
                    )
                ).scalar_one()

                row = (
                    await conn.execute(_comment_select().where(comments_table.c.id == new_id))
                ).one()
        except (SQLAlchemyError, OSError, TimeoutError) as exc:
            raise CommentInfrastructureError(
                f"comment insert failed: {type(exc).__name__}"
            ) from exc

        return _row_to_item(row)

    async def get_active_comment_with_owner(self, comment_id: UUID) -> CommentWithOwner | None:
        """Fetch an active (non-deleted) comment together with its owner and moderation state."""
        try:
            async with self._engine.connect() as conn:
                row = (
                    await conn.execute(
                        _comment_select().where(
                            sa.and_(
                                comments_table.c.id == comment_id,
                                comments_table.c.deleted_at.is_(None),
                            )
                        )
                    )
                ).first()
        except (SQLAlchemyError, OSError, TimeoutError) as exc:
            raise CommentInfrastructureError(
                f"comment lookup failed: {type(exc).__name__}"
            ) from exc

        if row is None:
            return None
        return CommentWithOwner(
            comment=_row_to_item(row),
            owner_user_id=row.user_id,
            moderation_status=row.moderation_status,
        )

    async def update_comment_body(
        self,
        comment_id: UUID,
        *,
        body: str,
        updated_at: datetime,
    ) -> CommentItem | None:
        """Update an active visible comment's prose body."""
        try:
            async with self._engine.begin() as conn:
                result = await conn.execute(
                    sa.update(comments_table)
                    .where(
                        sa.and_(
                            comments_table.c.id == comment_id,
                            comments_table.c.deleted_at.is_(None),
                            comments_table.c.moderation_status == "visible",
                        )
                    )
                    .values(body=body, updated_at=updated_at)
                    .returning(comments_table.c.id)
                )
                if result.first() is None:
                    return None
                row = (
                    await conn.execute(_comment_select().where(comments_table.c.id == comment_id))
                ).first()
        except (SQLAlchemyError, OSError, TimeoutError) as exc:
            raise CommentInfrastructureError(
                f"comment update failed: {type(exc).__name__}"
            ) from exc

        return _row_to_item(row) if row is not None else None

    async def soft_delete_comment(self, comment_id: UUID, *, deleted_at: datetime) -> bool:
        """Mark an active comment as soft-deleted."""
        try:
            async with self._engine.begin() as conn:
                result = await conn.execute(
                    sa.update(comments_table)
                    .where(
                        sa.and_(
                            comments_table.c.id == comment_id,
                            comments_table.c.deleted_at.is_(None),
                        )
                    )
                    .values(deleted_at=deleted_at, updated_at=deleted_at)
                    .returning(comments_table.c.id)
                )
                return result.first() is not None
        except (SQLAlchemyError, OSError, TimeoutError) as exc:
            raise CommentInfrastructureError(
                f"comment delete failed: {type(exc).__name__}"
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
            raise CommentInfrastructureError(
                f"audit event insert failed: {type(exc).__name__}"
            ) from exc
