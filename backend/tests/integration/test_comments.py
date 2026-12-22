"""Integration tests for flat annotation comments, comment_count, and visibility.

Runs against the disposable PostgreSQL container provisioned by
``scripts/verify.sh database`` (opt-in via ``USHER_RUN_INTEGRATION=1``).
Every test cleans up its inserted rows in reverse FK order so migration round
trips observe a clean database.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime
from uuid import uuid4

import pytest
import sqlalchemy as sa

from app.application.annotation_service import AnnotationService
from app.application.comment_service import CommentService
from app.domain.auth import OidcIdentity
from app.domain.book_content import compute_text_hash
from app.infrastructure.annotation_repository import (
    PostgresAnnotationRepository,
    annotations_table,
)
from app.infrastructure.book_repository import (
    book_versions_table,
    books_table,
    chapters_table,
    paragraphs_table,
)
from app.infrastructure.comment_repository import (
    PostgresCommentRepository,
    comments_table,
)
from app.infrastructure.database import create_async_db_engine
from app.infrastructure.user_repository import (
    PostgresUserRepository,
    audit_events_table,
    users_table,
)

pytestmark = pytest.mark.integration


def _require_env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        pytest.skip(f"{name} is not set; integration suite requires disposable services")
    return value


@pytest.mark.asyncio
async def test_flat_comments_comment_count_and_moderation_visibility() -> None:
    database_url = _require_env("DATABASE_URL")
    engine = create_async_db_engine(database_url)
    user_repo = PostgresUserRepository(engine)
    annotation_service = AnnotationService(repository=PostgresAnnotationRepository(engine))
    comment_service = CommentService(repository=PostgresCommentRepository(engine))

    suffix = uuid4().hex[:8]
    slug = f"it-cmt-book-{suffix}"
    sub_1 = f"it-cmt-sub1-{suffix}"
    sub_2 = f"it-cmt-sub2-{suffix}"
    now = datetime.now(UTC)

    book_id = None
    version_id = None
    chapter_id = None
    paragraph_id = None
    user_ids: list = []

    try:
        paragraph_text = "During the whole of a dull, dark, and soundless day."
        async with engine.begin() as conn:
            book_id = (
                await conn.execute(
                    sa.insert(books_table)
                    .values(
                        slug=slug,
                        title="Test Comments Edition",
                        author="Edgar Allan Poe",
                        source_name="Test",
                        source_url="https://example.test",
                        license="Public Domain",
                        created_at=now,
                        updated_at=now,
                    )
                    .returning(books_table.c.id)
                )
            ).scalar_one()
            version_id = (
                await conn.execute(
                    sa.insert(book_versions_table)
                    .values(
                        book_id=book_id,
                        version_number=1,
                        content_hash=compute_text_hash(paragraph_text),
                        status="published",
                        published_at=now,
                        created_at=now,
                    )
                    .returning(book_versions_table.c.id)
                )
            ).scalar_one()
            chapter_id = (
                await conn.execute(
                    sa.insert(chapters_table)
                    .values(
                        book_version_id=version_id,
                        chapter_number=1,
                        title="Chapter I",
                        position=1,
                        created_at=now,
                    )
                    .returning(chapters_table.c.id)
                )
            ).scalar_one()
            paragraph_id = (
                await conn.execute(
                    sa.insert(paragraphs_table)
                    .values(
                        chapter_id=chapter_id,
                        position=1,
                        text=paragraph_text,
                        text_hash=compute_text_hash(paragraph_text),
                        created_at=now,
                    )
                    .returning(paragraphs_table.c.id)
                )
            ).scalar_one()

        u1 = await user_repo.provision_or_get_user(
            OidcIdentity(
                subject=sub_1,
                preferred_username=f"cmt1_{suffix}",
                display_name="Roderick Usher",
                email=None,
            )
        )
        u2 = await user_repo.provision_or_get_user(
            OidcIdentity(
                subject=sub_2,
                preferred_username=f"cmt2_{suffix}",
                display_name="Madeline Usher",
                email=None,
            )
        )
        user_ids = [u1.id, u2.id]

        ann = await annotation_service.create_annotation(
            u1,
            paragraph_id=paragraph_id,
            start_offset=22,
            end_offset=32,
            kind="highlight",
            body=None,
        )

        # Create two direct comments on the annotation.
        first = await comment_service.create_comment(
            u1,
            ann.id,
            body="Notice the rhythm of those opening adjectives.",
        )
        second = await comment_service.create_comment(
            u2,
            ann.id,
            body="Three consecutive beats before the verb.",
        )

        # Chapter annotations aggregate comment_count == 2 without N+1.
        chapter_anns = await annotation_service.list_chapter_annotations(
            slug=slug,
            chapter_number=1,
        )
        assert len(chapter_anns) == 1
        assert chapter_anns[0].comment_count == 2

        # Owner edits their comment.
        edited = await comment_service.update_comment(
            u2,
            second.id,
            body="Three heavy beats setting the cadence.",
        )
        assert edited.body == "Three heavy beats setting the cadence."

        # Soft-deleting the first comment removes it from listings and decrements count.
        await comment_service.delete_comment(u1, first.id)
        comments = await comment_service.list_annotation_comments(ann.id)
        assert [c.id for c in comments] == [second.id]
        assert comments[0].body == "Three heavy beats setting the cadence."

        chapter_anns_after = await annotation_service.list_chapter_annotations(
            slug=slug,
            chapter_number=1,
        )
        assert chapter_anns_after[0].comment_count == 1

        # Hiding the remaining comment via moderation_status removes it and zeroes count.
        async with engine.begin() as conn:
            await conn.execute(
                sa.update(comments_table)
                .where(comments_table.c.id == second.id)
                .values(moderation_status="hidden")
            )
        assert await comment_service.list_annotation_comments(ann.id) == []
        chapter_anns_hidden = await annotation_service.list_chapter_annotations(
            slug=slug,
            chapter_number=1,
        )
        assert chapter_anns_hidden[0].comment_count == 0

        # Audit events recorded for created, updated, and deleted comments.
        async with engine.connect() as conn:
            actions = list(
                (
                    await conn.execute(
                        sa.select(audit_events_table.c.action).where(
                            audit_events_table.c.actor_user_id.in_(user_ids)
                        )
                    )
                ).scalars()
            )
            assert actions.count("comment.created") == 2
            assert actions.count("comment.updated") == 1
            assert actions.count("comment.deleted") == 1
    finally:
        async with engine.begin() as conn:
            if user_ids:
                await conn.execute(
                    sa.delete(audit_events_table).where(
                        sa.or_(
                            audit_events_table.c.actor_user_id.in_(user_ids),
                            audit_events_table.c.target_id.in_(user_ids),
                        )
                    )
                )
            if paragraph_id is not None:
                ann_ids = list(
                    (
                        await conn.execute(
                            sa.select(annotations_table.c.id).where(
                                annotations_table.c.paragraph_id == paragraph_id
                            )
                        )
                    ).scalars()
                )
                if ann_ids:
                    await conn.execute(
                        sa.delete(comments_table).where(
                            comments_table.c.annotation_id.in_(ann_ids)
                        )
                    )
                    await conn.execute(
                        sa.delete(annotations_table).where(annotations_table.c.id.in_(ann_ids))
                    )
                await conn.execute(
                    sa.delete(paragraphs_table).where(paragraphs_table.c.id == paragraph_id)
                )
            if chapter_id is not None:
                await conn.execute(
                    sa.delete(chapters_table).where(chapters_table.c.id == chapter_id)
                )
            if version_id is not None:
                await conn.execute(
                    sa.delete(book_versions_table).where(book_versions_table.c.id == version_id)
                )
            if book_id is not None:
                await conn.execute(sa.delete(books_table).where(books_table.c.id == book_id))
            if user_ids:
                await conn.execute(sa.delete(users_table).where(users_table.c.id.in_(user_ids)))
        await engine.dispose()
