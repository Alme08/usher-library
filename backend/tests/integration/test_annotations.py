"""Integration tests for annotations persistence, partial unique index, and audit events.

Runs against the disposable PostgreSQL container provisioned by
``scripts/verify.sh database`` (opt-in via ``USHER_RUN_INTEGRATION=1``).
Every test cleans up its inserted rows in reverse FK order so migration round
trips and sibling schema tests observe a clean state.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime
from uuid import uuid4

import pytest
import sqlalchemy as sa

from app.application.annotation_service import (
    AnnotationAlreadyExistsError,
    AnnotationService,
)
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
from app.infrastructure.database import create_async_db_engine
from app.infrastructure.profile_repository import PostgresProfileRepository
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
async def test_annotations_lifecycle_partial_unique_after_soft_delete_and_audit() -> None:
    database_url = _require_env("DATABASE_URL")
    engine = create_async_db_engine(database_url)
    user_repo = PostgresUserRepository(engine)
    profile_service = ReaderProfileService(repository=PostgresProfileRepository(engine))
    annotation_service = AnnotationService(repository=PostgresAnnotationRepository(engine))

    suffix = uuid4().hex[:8]
    slug = f"it-ann-book-{suffix}"
    sub = f"it-ann-sub-{suffix}"
    now = datetime.now(UTC)

    book_id = None
    version_id = None
    chapter_id = None
    paragraph_id = None
    user_id = None

    try:
        await profile_service.seed_styles()
        catalog, _ = await profile_service.list_active_styles()

        # Insert an isolated published book/chapter/paragraph.
        paragraph_text = "Upon the vacant eye-like windows of the house of Usher."
        async with engine.begin() as conn:
            book_id = (
                await conn.execute(
                    sa.insert(books_table)
                    .values(
                        slug=slug,
                        title="Test Usher Edition",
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
                subject=sub,
                preferred_username=f"ann_reader_{suffix}",
                display_name="Roderick Usher",
                email=None,
            )
        )
        user_id = user.id
        await profile_service.update_my_profile(
            user.id,
            ProfileUpdate(
                handwriting_font_id=catalog.handwriting_fonts[2].id,
                ink_style_id=catalog.ink_styles[1].id,
            ),
        )

        # Create highlight -> server extracts UTF-16 slice and joins public author styles.
        first = await annotation_service.create_annotation(
            user,
            paragraph_id=paragraph_id,
            start_offset=9,
            end_offset=32,
            kind="highlight",
            body=None,
        )
        assert first.selected_text == "vacant eye-like windows"
        assert first.author.handwriting_font is not None
        assert first.author.handwriting_font.slug == catalog.handwriting_fonts[2].slug
        assert first.author.ink_style is not None
        assert first.author.ink_style.slug == catalog.ink_styles[1].slug

        # Active duplicate exact range raises AnnotationAlreadyExistsError.
        with pytest.raises(AnnotationAlreadyExistsError):
            await annotation_service.create_annotation(
                user,
                paragraph_id=paragraph_id,
                start_offset=9,
                end_offset=32,
                kind="note",
                body="Duplicate",
            )

        # Promote highlight to note.
        promoted = await annotation_service.update_annotation(
            user,
            first.id,
            body="The house mirrors its owner.",
        )
        assert promoted.kind == "note"
        assert promoted.body == "The house mirrors its owner."

        # Soft-delete removes it from public listing and allows recreating on the exact same range.
        await annotation_service.delete_annotation(user, first.id)
        assert (
            await annotation_service.list_chapter_annotations(slug=slug, chapter_number=1) == []
        )

        recreated = await annotation_service.create_annotation(
            user,
            paragraph_id=paragraph_id,
            start_offset=9,
            end_offset=32,
            kind="note",
            body="Fresh reflection on the same phrase.",
        )
        assert recreated.id != first.id
        listed = await annotation_service.list_chapter_annotations(slug=slug, chapter_number=1)
        assert [item.id for item in listed] == [recreated.id]

        # Suspending user hides their annotations from public chapter queries.
        async with engine.begin() as conn:
            await conn.execute(
                sa.update(users_table)
                .where(users_table.c.id == user_id)
                .values(status="suspended")
            )
        assert (
            await annotation_service.list_chapter_annotations(slug=slug, chapter_number=1) == []
        )

        # Audit events persisted for created, updated, deleted, recreated.
        async with engine.connect() as conn:
            actions = list(
                (
                    await conn.execute(
                        sa.select(audit_events_table.c.action).where(
                            audit_events_table.c.actor_user_id == user_id
                        )
                    )
                ).scalars()
            )
            assert actions.count("annotation.created") == 2
            assert actions.count("annotation.updated") == 1
            assert actions.count("annotation.deleted") == 1
    finally:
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
                await conn.execute(
                    sa.delete(annotations_table).where(
                        annotations_table.c.paragraph_id == paragraph_id
                    )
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
