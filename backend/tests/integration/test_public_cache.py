"""Integration tests for fail-open Redis public read cache against real PostgreSQL + Redis.

Runs inside ``scripts/verify.sh database`` (opt-in via ``USHER_RUN_INTEGRATION=1``).
Every test cleans up its PostgreSQL rows and Redis keys cleanly.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime
from uuid import uuid4

import pytest
import sqlalchemy as sa

from app.application.annotation_service import AnnotationService
from app.application.comment_service import CommentService
from app.application.reader_profile_service import ProfileUpdate, ReaderProfileService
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
from app.infrastructure.profile_repository import PostgresProfileRepository
from app.infrastructure.public_cache import RedisPublicReadCache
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
async def test_public_read_cache_roundtrip_and_invalidation_with_real_postgres_and_redis() -> None:
    database_url = _require_env("DATABASE_URL")
    redis_url = _require_env("REDIS_URL")

    engine = create_async_db_engine(database_url)
    cache = RedisPublicReadCache(redis_url=redis_url)
    user_repo = PostgresUserRepository(engine)
    profile_service = ReaderProfileService(
        repository=PostgresProfileRepository(engine),
        cache=cache,
    )
    annotation_service = AnnotationService(
        repository=PostgresAnnotationRepository(engine),
        cache=cache,
    )
    comment_service = CommentService(
        repository=PostgresCommentRepository(engine),
        cache=cache,
    )

    suffix = uuid4().hex[:8]
    slug = f"it-cache-book-{suffix}"
    subject = f"it-cache-sub-{suffix}"
    old_username = f"cache_u_{suffix}"
    new_username = f"cache_u2_{suffix}"
    now = datetime.now(UTC)

    book_id = None
    version_id = None
    chapter_id = None
    paragraph_id = None
    user_id = None

    try:
        await profile_service.seed_styles()
        styles_1, etag_1 = await profile_service.list_active_styles()
        styles_2, etag_2 = await profile_service.list_active_styles()
        assert etag_1 == etag_2
        assert styles_1 == styles_2
        assert await cache.get_styles() == styles_1

        paragraph_text = "During the whole of a dull, dark, and soundless day."
        async with engine.begin() as conn:
            book_id = (
                await conn.execute(
                    sa.insert(books_table)
                    .values(
                        slug=slug,
                        title="Cache Integration Edition",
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

        user = await user_repo.provision_or_get_user(
            OidcIdentity(
                subject=subject,
                preferred_username=old_username,
                display_name="Roderick Cache",
                email=None,
            )
        )
        user_id = user.id

        # Populate public profile cache and verify hit.
        pub_1 = await profile_service.get_public_profile(old_username)
        assert pub_1.display_name == "Roderick Cache"
        assert await cache.get_public_profile(old_username) == pub_1

        # Populate chapter annotations cache, then create annotation + comment and verify freshness.
        assert await annotation_service.list_chapter_annotations(slug=slug, chapter_number=1) == []
        assert await cache.get_chapter_annotations(slug, 1) == []

        ann = await annotation_service.create_annotation(
            user,
            paragraph_id=paragraph_id,
            start_offset=0,
            end_offset=6,
            kind="highlight",
            body=None,
        )
        anns_after_create = await annotation_service.list_chapter_annotations(
            slug=slug,
            chapter_number=1,
        )
        assert len(anns_after_create) == 1
        assert anns_after_create[0].comment_count == 0

        await comment_service.create_comment(user, ann.id, body="Freshly counted.")
        anns_after_comment = await annotation_service.list_chapter_annotations(
            slug=slug,
            chapter_number=1,
        )
        assert anns_after_comment[0].comment_count == 1

        # Updating username + display_name invalidates old profile key and annotations generation.
        await profile_service.update_my_profile(
            user.id,
            ProfileUpdate(username=new_username, display_name="Roderick Updated"),
        )
        assert await cache.get_public_profile(old_username) is None
        anns_after_profile = await annotation_service.list_chapter_annotations(
            slug=slug,
            chapter_number=1,
        )
        assert anns_after_profile[0].author.username == new_username
        assert anns_after_profile[0].author.display_name == "Roderick Updated"
    finally:
        await cache.invalidate_public_profile(old_username)
        await cache.invalidate_public_profile(new_username)
        await cache.invalidate_chapter_annotations()
        await cache.close()
        async with engine.begin() as conn:
            if user_id is not None:
                await conn.execute(
                    sa.delete(audit_events_table).where(
                        sa.or_(
                            audit_events_table.c.actor_user_id == user_id,
                            audit_events_table.c.target_id == user_id,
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
            if user_id is not None:
                await conn.execute(sa.delete(users_table).where(users_table.c.id == user_id))
        await engine.dispose()
