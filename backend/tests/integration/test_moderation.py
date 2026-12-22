"""Integration tests for administrative moderation against real PostgreSQL and Redis.

Runs inside ``scripts/verify.sh database`` (opt-in via ``USHER_RUN_INTEGRATION=1``).
Cleans up all inserted PostgreSQL rows and Redis keys in reverse FK order.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
import sqlalchemy as sa

from app.application.annotation_service import AnnotationService
from app.application.comment_service import CommentService
from app.application.moderation_service import ModerationService
from app.application.reader_profile_service import ReaderProfileService
from app.domain.auth import OidcIdentity, SessionRecord
from app.domain.book_content import compute_text_hash
from app.domain.moderation import ModerationGuardrailError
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
from app.infrastructure.moderation_repository import PostgresModerationRepository
from app.infrastructure.profile_repository import PostgresProfileRepository
from app.infrastructure.public_cache import RedisPublicReadCache
from app.infrastructure.session_store import RedisSessionStore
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
async def test_moderation_workflow_session_revocation_guardrails_and_cli_bootstrap() -> None:
    database_url = _require_env("DATABASE_URL")
    redis_url = _require_env("REDIS_URL")

    engine = create_async_db_engine(database_url)
    session_store = RedisSessionStore(redis_url=redis_url)
    public_cache = RedisPublicReadCache(redis_url=redis_url)

    user_repo = PostgresUserRepository(engine)
    profile_service = ReaderProfileService(
        repository=PostgresProfileRepository(engine),
        cache=public_cache,
    )
    annotation_service = AnnotationService(
        repository=PostgresAnnotationRepository(engine),
        cache=public_cache,
    )
    comment_service = CommentService(
        repository=PostgresCommentRepository(engine),
        cache=public_cache,
    )
    mod_service = ModerationService(
        repository=PostgresModerationRepository(engine),
        session_revoker=session_store,
        cache=public_cache,
    )

    suffix = uuid4().hex[:8]
    slug = f"it-mod-book-{suffix}"
    admin_username = f"mod_adm_{suffix}"
    reader_username = f"mod_rdr_{suffix}"
    now = datetime.now(UTC)

    book_id = None
    version_id = None
    chapter_id = None
    paragraph_id = None
    user_ids: list = []
    reader_sid = f"it-mod-sid-{suffix}"

    try:
        paragraph_text = "During the whole of a dull, dark, and soundless day."
        async with engine.begin() as conn:
            book_id = (
                await conn.execute(
                    sa.insert(books_table)
                    .values(
                        slug=slug,
                        title="Moderation Integration Edition",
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

        admin_initial = await user_repo.provision_or_get_user(
            OidcIdentity(
                subject=f"it-mod-sub-adm-{suffix}",
                preferred_username=admin_username,
                display_name="Chief Archivist",
                email=None,
            )
        )
        reader = await user_repo.provision_or_get_user(
            OidcIdentity(
                subject=f"it-mod-sub-rdr-{suffix}",
                preferred_username=reader_username,
                display_name="Roderick Reader",
                email=None,
            )
        )
        user_ids = [admin_initial.id, reader.id]

        # Promote first ADMIN via operational CLI method (idempotent on second call).
        promoted, changed_1 = await mod_service.promote_admin_by_username(admin_username)
        assert promoted.role == "ADMIN"
        assert changed_1 is True
        _, changed_2 = await mod_service.promote_admin_by_username(admin_username)
        assert changed_2 is False

        admin = await user_repo.get_by_id(admin_initial.id)
        assert admin is not None and admin.role == "ADMIN"

        # Save an active Redis session & warm public profile cache for reader.
        await session_store.save_session(
            SessionRecord(
                session_id=reader_sid,
                user_id=reader.id,
                csrf_token="csrf-tok",
                created_at=now,
                expires_at=now + timedelta(minutes=30),
                absolute_expires_at=now + timedelta(days=7),
            ),
            now=now,
        )
        await profile_service.get_public_profile(reader_username)
        assert await public_cache.get_public_profile(reader_username) is not None

        ann = await annotation_service.create_annotation(
            reader,
            paragraph_id=paragraph_id,
            start_offset=0,
            end_offset=6,
            kind="note",
            body="Reader margin note.",
        )
        cmt = await comment_service.create_comment(reader, ann.id, body="Reader comment.")

        # Warm chapter annotations cache: comment_count == 1.
        cached_before = await annotation_service.list_chapter_annotations(
            slug=slug,
            chapter_number=1,
        )
        assert cached_before[0].comment_count == 1

        # Hide comment -> invalidates chapter cache -> comment_count == 0.
        hidden = await mod_service.set_comment_moderation_status(
            admin,
            cmt.id,
            moderation_status="hidden",
            reason="Off-topic.",
        )
        assert hidden.moderation_status == "hidden"
        after_hide = await annotation_service.list_chapter_annotations(
            slug=slug,
            chapter_number=1,
        )
        assert after_hide[0].comment_count == 0

        # Restore comment -> comment_count == 1 again.
        restored = await mod_service.set_comment_moderation_status(
            admin,
            cmt.id,
            moderation_status="visible",
        )
        assert restored.moderation_status == "visible"

        # Anti-lockout guardrail blocks self-suspension and self-demotion inside SQL transaction.
        with pytest.raises(ModerationGuardrailError):
            await mod_service.set_user_status(admin, admin.id, next_status="suspended")
        with pytest.raises(ModerationGuardrailError):
            await mod_service.set_user_role(admin, admin.id, next_role="READER")

        # Suspend reader -> revokes real Redis session & invalidates public profile cache.
        suspended = await mod_service.set_user_status(
            admin,
            reader.id,
            next_status="suspended",
            reason="Abuse.",
        )
        assert suspended.status == "suspended"
        assert await session_store.get_session(reader_sid) is None
        assert await public_cache.get_public_profile(reader_username) is None
        assert (
            await annotation_service.list_chapter_annotations(slug=slug, chapter_number=1) == []
        )

        # Reactivate reader and remove annotation from admin desk.
        await mod_service.set_user_status(admin, reader.id, next_status="active")
        await mod_service.delete_annotation(admin, ann.id, reason="Cleanup.")
        assert (
            await annotation_service.list_chapter_annotations(slug=slug, chapter_number=1) == []
        )

        # Audit log contains our moderation events cleanly.
        audit_page = await mod_service.list_audit_events(action_filter="user.suspended", limit=10)
        assert any(e.target_id == reader.id for e in audit_page.items)
    finally:
        await session_store.delete_session(reader_sid)
        await session_store.close()
        await public_cache.invalidate_public_profile(reader_username)
        await public_cache.invalidate_chapter_annotations()
        await public_cache.close()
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
