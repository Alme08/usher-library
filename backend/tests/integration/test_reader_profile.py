"""Integration tests for style seeding and reader profile persistence against PostgreSQL.

Runs against the disposable PostgreSQL container provisioned by
``scripts/verify.sh database`` (opt-in via ``USHER_RUN_INTEGRATION=1``).
Every test cleans up its inserted rows so migration round trips and sibling
schema tests observe a clean state.
"""

from __future__ import annotations

import os
from uuid import uuid4

import pytest
import sqlalchemy as sa

from app.application.reader_profile_service import (
    InvalidStyleError,
    ProfileUpdate,
    ReaderProfileService,
    UsernameTakenError,
    UserNotFoundError,
)
from app.domain.auth import OidcIdentity
from app.infrastructure.database import create_async_db_engine
from app.infrastructure.profile_repository import (
    PostgresProfileRepository,
    handwriting_fonts_table,
)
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


async def _cleanup_users(engine, subjects: list[str]) -> None:
    async with engine.begin() as conn:
        user_ids = list(
            (
                await conn.execute(
                    sa.select(users_table.c.id).where(
                        users_table.c.keycloak_subject.in_(subjects)
                    )
                )
            ).scalars()
        )
        if not user_ids:
            return
        await conn.execute(
            sa.delete(audit_events_table).where(
                sa.or_(
                    audit_events_table.c.actor_user_id.in_(user_ids),
                    audit_events_table.c.target_id.in_(user_ids),
                )
            )
        )
        await conn.execute(sa.delete(users_table).where(users_table.c.id.in_(user_ids)))


@pytest.mark.asyncio
async def test_seed_canonical_styles_is_idempotent_and_preserves_is_active() -> None:
    database_url = _require_env("DATABASE_URL")
    engine = create_async_db_engine(database_url)
    service = ReaderProfileService(repository=PostgresProfileRepository(engine))

    try:
        summary_1 = await service.seed_styles()
        assert summary_1.handwriting_fonts == 4
        assert summary_1.ink_styles == 5
        assert summary_1.paper_textures == 4

        catalog_1, etag_1 = await service.list_active_styles()
        assert [s.slug for s in catalog_1.handwriting_fonts] == [
            "editorial-italic",
            "copperplate-hand",
            "quill-script",
            "clerk-hand",
        ]

        # Re-seeding preserves exact UUIDs and ETag.
        await service.seed_styles()
        catalog_2, etag_2 = await service.list_active_styles()
        assert etag_2 == etag_1
        assert [s.id for s in catalog_2.handwriting_fonts] == [
            s.id for s in catalog_1.handwriting_fonts
        ]

        # Manually deactivating a style must not be undone by subsequent seeding.
        async with engine.begin() as conn:
            await conn.execute(
                sa.update(handwriting_fonts_table)
                .where(handwriting_fonts_table.c.slug == "clerk-hand")
                .values(is_active=False)
            )

        await service.seed_styles()
        catalog_3, _ = await service.list_active_styles()
        assert "clerk-hand" not in [s.slug for s in catalog_3.handwriting_fonts]
    finally:
        async with engine.begin() as conn:
            await conn.execute(
                sa.update(handwriting_fonts_table)
                .where(handwriting_fonts_table.c.slug == "clerk-hand")
                .values(is_active=True)
            )
        await engine.dispose()


@pytest.mark.asyncio
async def test_profile_update_fks_username_collision_and_audit_events() -> None:
    database_url = _require_env("DATABASE_URL")
    engine = create_async_db_engine(database_url)
    user_repo = PostgresUserRepository(engine)
    profile_service = ReaderProfileService(repository=PostgresProfileRepository(engine))

    suffix = uuid4().hex[:8]
    sub_1 = f"it-prof-1-{suffix}"
    sub_2 = f"it-prof-2-{suffix}"
    inactive_slug = f"it-retired-{suffix}"

    try:
        await profile_service.seed_styles()
        catalog, _ = await profile_service.list_active_styles()

        u1 = await user_repo.provision_or_get_user(
            OidcIdentity(
                subject=sub_1,
                preferred_username=f"reader1_{suffix}",
                display_name="Reader One",
                email=None,
            )
        )
        u2 = await user_repo.provision_or_get_user(
            OidcIdentity(
                subject=sub_2,
                preferred_username=f"reader2_{suffix}",
                display_name="Reader Two",
                email=None,
            )
        )

        chosen_font = catalog.handwriting_fonts[1]
        chosen_ink = catalog.ink_styles[1]
        chosen_paper = catalog.paper_textures[2]

        new_username = f"poe_{suffix}"
        updated = await profile_service.update_my_profile(
            u1.id,
            ProfileUpdate(
                username=new_username,
                display_name="Edgar A. Poe",
                handwriting_font_id=chosen_font.id,
                ink_style_id=chosen_ink.id,
                paper_texture_id=chosen_paper.id,
            ),
        )
        assert updated.username == new_username
        assert updated.display_name == "Edgar A. Poe"
        assert updated.handwriting_font == chosen_font
        assert updated.ink_style == chosen_ink
        assert updated.paper_texture == chosen_paper

        # Public profile returns Reader Identity for active user.
        pub = await profile_service.get_public_profile(new_username)
        assert pub.username == new_username
        assert pub.display_name == "Edgar A. Poe"
        assert pub.paper_texture == chosen_paper

        # Clearing a style back to NULL persists cleanly.
        cleared = await profile_service.update_my_profile(
            u1.id,
            ProfileUpdate(paper_texture_id=None),
        )
        assert cleared.paper_texture is None
        assert cleared.handwriting_font == chosen_font

        # Username collision with another user raises UsernameTakenError.
        with pytest.raises(UsernameTakenError):
            await profile_service.update_my_profile(u2.id, ProfileUpdate(username=new_username))

        # Inactive style UUID is rejected cleanly.
        async with engine.begin() as conn:
            inactive_id = (
                await conn.execute(
                    sa.insert(handwriting_fonts_table)
                    .values(
                        slug=inactive_slug,
                        display_name="Retired",
                        asset_path="/styles/handwriting/retired",
                        is_active=False,
                        created_at=updated.created_at,
                    )
                    .returning(handwriting_fonts_table.c.id)
                )
            ).scalar_one()

        with pytest.raises(InvalidStyleError):
            await profile_service.update_my_profile(
                u2.id,
                ProfileUpdate(handwriting_font_id=inactive_id),
            )

        # Audit events recorded for profile updates.
        async with engine.connect() as conn:
            actions = list(
                (
                    await conn.execute(
                        sa.select(audit_events_table.c.action).where(
                            audit_events_table.c.actor_user_id == u1.id
                        )
                    )
                ).scalars()
            )
            assert actions.count("user.profile_updated") == 2

        # Suspending user hides public profile with UserNotFoundError.
        async with engine.begin() as conn:
            await conn.execute(
                sa.update(users_table)
                .where(users_table.c.id == u1.id)
                .values(status="suspended")
            )
        with pytest.raises(UserNotFoundError):
            await profile_service.get_public_profile(new_username)
    finally:
        await _cleanup_users(engine, [sub_1, sub_2])
        async with engine.begin() as conn:
            await conn.execute(
                sa.delete(handwriting_fonts_table).where(
                    handwriting_fonts_table.c.slug == inactive_slug
                )
            )
        await engine.dispose()
