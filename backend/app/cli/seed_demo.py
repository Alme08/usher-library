"""Idempotent operational seeder for curated literary demo marginalia.

Only creates or removes synthetic accounts whose ``keycloak_subject`` starts
with ``demo:``. Real Keycloak-authenticated accounts and their annotations are
never modified or removed.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from uuid import UUID

import sqlalchemy as sa

from app.domain.demo_seed import (
    DEMO_ANNOTATIONS,
    DEMO_BOOK_SLUG,
    DEMO_COMMENTS,
    DEMO_READERS,
    DEMO_SUBJECT_PREFIX,
    find_quote_utf16_offsets,
)
from app.infrastructure.annotation_repository import annotations_table
from app.infrastructure.book_repository import (
    book_versions_table,
    books_table,
    chapters_table,
    paragraphs_table,
)
from app.infrastructure.comment_repository import comments_table
from app.infrastructure.profile_repository import (
    handwriting_fonts_table,
    ink_styles_table,
    paper_textures_table,
)
from app.infrastructure.user_repository import users_table

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine


@dataclass(frozen=True)
class DemoSeedSummary:
    """Summary of records created or removed by a ``seed-demo`` invocation."""

    users_created: int = 0
    annotations_created: int = 0
    comments_created: int = 0
    users_removed: int = 0
    annotations_removed: int = 0
    comments_removed: int = 0


async def clean_demo_data(engine: AsyncEngine) -> DemoSeedSummary:
    """Remove only synthetic ``demo:*`` accounts and their annotations/comments."""
    async with engine.begin() as conn:
        demo_user_ids = list(
            (
                await conn.execute(
                    sa.select(users_table.c.id).where(
                        users_table.c.keycloak_subject.like(f"{DEMO_SUBJECT_PREFIX}%")
                    )
                )
            ).scalars()
        )
        if not demo_user_ids:
            return DemoSeedSummary()

        demo_annotation_ids = list(
            (
                await conn.execute(
                    sa.select(annotations_table.c.id).where(
                        annotations_table.c.user_id.in_(demo_user_ids)
                    )
                )
            ).scalars()
        )

        # Delete comments authored by demo users or attached to demo annotations.
        comment_filter = comments_table.c.user_id.in_(demo_user_ids)
        if demo_annotation_ids:
            comment_filter = sa.or_(
                comment_filter,
                comments_table.c.annotation_id.in_(demo_annotation_ids),
            )
        comments_res = await conn.execute(sa.delete(comments_table).where(comment_filter))
        annotations_res = await conn.execute(
            sa.delete(annotations_table).where(annotations_table.c.user_id.in_(demo_user_ids))
        )
        users_res = await conn.execute(
            sa.delete(users_table).where(users_table.c.id.in_(demo_user_ids))
        )

        return DemoSeedSummary(
            users_removed=users_res.rowcount or 0,
            annotations_removed=annotations_res.rowcount or 0,
            comments_removed=comments_res.rowcount or 0,
        )


async def seed_demo_data(engine: AsyncEngine) -> DemoSeedSummary:
    """Idempotently seed curated literary readers, annotations, and comments."""
    base_time = datetime.now(UTC) - timedelta(hours=6)

    async with engine.begin() as conn:
        # Resolve latest published chapter 1 paragraphs for The Fall of the House of Usher.
        chapter_row = (
            await conn.execute(
                sa.select(chapters_table.c.id)
                .select_from(
                    books_table.join(
                        book_versions_table,
                        sa.and_(
                            book_versions_table.c.book_id == books_table.c.id,
                            book_versions_table.c.status == "published",
                        ),
                    ).join(
                        chapters_table,
                        sa.and_(
                            chapters_table.c.book_version_id == book_versions_table.c.id,
                            chapters_table.c.chapter_number == 1,
                        ),
                    )
                )
                .where(books_table.c.slug == DEMO_BOOK_SLUG)
                .order_by(book_versions_table.c.version_number.desc())
                .limit(1)
            )
        ).first()
        if chapter_row is None:
            raise RuntimeError(
                f"Active canonical chapter 1 for '{DEMO_BOOK_SLUG}' not found in PostgreSQL."
            )

        paragraph_rows = (
            await conn.execute(
                sa.select(
                    paragraphs_table.c.id,
                    paragraphs_table.c.position,
                    paragraphs_table.c.text,
                ).where(paragraphs_table.c.chapter_id == chapter_row.id)
            )
        ).all()
        paragraphs_by_pos: dict[int, tuple[UUID, str]] = {
            row.position: (row.id, row.text) for row in paragraph_rows
        }

        font_ids = dict(
            (
                await conn.execute(
                    sa.select(handwriting_fonts_table.c.slug, handwriting_fonts_table.c.id)
                )
            ).all()
        )
        ink_ids = dict(
            (
                await conn.execute(sa.select(ink_styles_table.c.slug, ink_styles_table.c.id))
            ).all()
        )
        paper_ids = dict(
            (
                await conn.execute(
                    sa.select(paper_textures_table.c.slug, paper_textures_table.c.id)
                )
            ).all()
        )

        users_created = 0
        user_ids_by_username: dict[str, UUID] = {}
        for reader in DEMO_READERS:
            existing_user = (
                await conn.execute(
                    sa.select(users_table.c.id).where(
                        users_table.c.keycloak_subject == reader.keycloak_subject
                    )
                )
            ).scalar_one_or_none()
            if existing_user is not None:
                user_ids_by_username[reader.username] = existing_user
                continue

            inserted_id = (
                await conn.execute(
                    sa.insert(users_table)
                    .values(
                        keycloak_subject=reader.keycloak_subject,
                        username=reader.username,
                        display_name=reader.display_name,
                        role="READER",
                        status="active",
                        handwriting_font_id=font_ids.get(reader.handwriting_slug),
                        ink_style_id=ink_ids.get(reader.ink_slug),
                        paper_texture_id=paper_ids.get(reader.paper_slug),
                        created_at=base_time,
                        updated_at=base_time,
                    )
                    .returning(users_table.c.id)
                )
            ).scalar_one()
            user_ids_by_username[reader.username] = inserted_id
            users_created += 1

        annotations_created = 0
        annotation_ids_by_key: dict[str, UUID] = {}
        for ann in DEMO_ANNOTATIONS:
            para_entry = paragraphs_by_pos.get(ann.paragraph_position)
            if para_entry is None:
                raise RuntimeError(
                    f"Canonical paragraph position {ann.paragraph_position} missing."
                )
            paragraph_id, paragraph_text = para_entry
            start_offset, end_offset = find_quote_utf16_offsets(paragraph_text, ann.quote)
            user_id = user_ids_by_username[ann.reader_username]

            existing_ann = (
                await conn.execute(
                    sa.select(annotations_table.c.id).where(
                        sa.and_(
                            annotations_table.c.paragraph_id == paragraph_id,
                            annotations_table.c.user_id == user_id,
                            annotations_table.c.start_offset == start_offset,
                            annotations_table.c.end_offset == end_offset,
                            annotations_table.c.deleted_at.is_(None),
                        )
                    )
                )
            ).scalar_one_or_none()
            if existing_ann is not None:
                annotation_ids_by_key[ann.key] = existing_ann
                continue

            ts = base_time + timedelta(minutes=ann.minutes_offset)
            inserted_ann_id = (
                await conn.execute(
                    sa.insert(annotations_table)
                    .values(
                        paragraph_id=paragraph_id,
                        user_id=user_id,
                        start_offset=start_offset,
                        end_offset=end_offset,
                        selected_text=ann.quote,
                        kind=ann.kind,
                        body=ann.body,
                        created_at=ts,
                        updated_at=ts,
                    )
                    .returning(annotations_table.c.id)
                )
            ).scalar_one()
            annotation_ids_by_key[ann.key] = inserted_ann_id
            annotations_created += 1

        comments_created = 0
        for comment in DEMO_COMMENTS:
            annotation_id = annotation_ids_by_key[comment.annotation_key]
            user_id = user_ids_by_username[comment.reader_username]
            existing_comment = (
                await conn.execute(
                    sa.select(comments_table.c.id).where(
                        sa.and_(
                            comments_table.c.annotation_id == annotation_id,
                            comments_table.c.user_id == user_id,
                            comments_table.c.body == comment.body,
                            comments_table.c.deleted_at.is_(None),
                        )
                    )
                )
            ).scalar_one_or_none()
            if existing_comment is not None:
                continue

            ts = base_time + timedelta(minutes=comment.minutes_offset)
            await conn.execute(
                sa.insert(comments_table).values(
                    annotation_id=annotation_id,
                    user_id=user_id,
                    parent_comment_id=None,
                    body=comment.body,
                    moderation_status="visible",
                    created_at=ts,
                    updated_at=ts,
                )
            )
            comments_created += 1

        return DemoSeedSummary(
            users_created=users_created,
            annotations_created=annotations_created,
            comments_created=comments_created,
        )
