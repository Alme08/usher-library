"""PostgreSQL repository for reference styles and reader profile management."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, cast
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.application.reader_profile_service import (
    InvalidStyleError,
    ProfileInfrastructureError,
    StyleSeedSummary,
    UsernameTakenError,
    _UnsetType,
)
from app.domain.auth import UserRole, UserStatus
from app.domain.reader_profile import (
    CANONICAL_STYLE_SEEDS,
    PublicReaderProfile,
    ReaderProfile,
    StyleCatalog,
    StyleCategory,
    StyleOption,
    StyleSeedItem,
)
from app.infrastructure.user_repository import audit_events_table, users_table

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine

_style_metadata = sa.MetaData()


def _make_style_table(table_name: str) -> sa.Table:
    return sa.Table(
        table_name,
        _style_metadata,
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("slug", sa.String(), nullable=False),
        sa.Column("display_name", sa.String(), nullable=False),
        sa.Column("asset_path", sa.String(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )


handwriting_fonts_table = _make_style_table("handwriting_fonts")
ink_styles_table = _make_style_table("ink_styles")
paper_textures_table = _make_style_table("paper_textures")

_STYLE_TABLES: dict[StyleCategory, sa.Table] = {
    "handwriting_fonts": handwriting_fonts_table,
    "ink_styles": ink_styles_table,
    "paper_textures": paper_textures_table,
}

_CANONICAL_ORDER: dict[StyleCategory, dict[str, int]] = {
    category: {item.slug: idx for idx, item in enumerate(items)}
    for category, items in CANONICAL_STYLE_SEEDS.items()
}


def _row_style_option(row: Any, prefix: str) -> StyleOption | None:
    style_id = getattr(row, f"{prefix}_id")
    if style_id is None:
        return None
    return StyleOption(
        id=style_id,
        slug=getattr(row, f"{prefix}_slug"),
        display_name=getattr(row, f"{prefix}_display_name"),
        asset_path=getattr(row, f"{prefix}_asset_path"),
    )


def _profile_select() -> sa.Select[Any]:
    hf = handwriting_fonts_table.alias("hf")
    ink = ink_styles_table.alias("ink")
    paper = paper_textures_table.alias("paper")
    return (
        sa.select(
            users_table.c.id,
            users_table.c.username,
            users_table.c.display_name,
            users_table.c.role,
            users_table.c.status,
            users_table.c.created_at,
            users_table.c.updated_at,
            hf.c.id.label("hf_id"),
            hf.c.slug.label("hf_slug"),
            hf.c.display_name.label("hf_display_name"),
            hf.c.asset_path.label("hf_asset_path"),
            ink.c.id.label("ink_id"),
            ink.c.slug.label("ink_slug"),
            ink.c.display_name.label("ink_display_name"),
            ink.c.asset_path.label("ink_asset_path"),
            paper.c.id.label("paper_id"),
            paper.c.slug.label("paper_slug"),
            paper.c.display_name.label("paper_display_name"),
            paper.c.asset_path.label("paper_asset_path"),
        )
        .select_from(
            users_table.outerjoin(hf, users_table.c.handwriting_font_id == hf.c.id)
            .outerjoin(ink, users_table.c.ink_style_id == ink.c.id)
            .outerjoin(paper, users_table.c.paper_texture_id == paper.c.id)
        )
    )


def _row_to_reader_profile(row: Any) -> ReaderProfile:
    return ReaderProfile(
        id=row.id,
        username=row.username,
        display_name=row.display_name,
        role=cast(UserRole, row.role),
        status=cast(UserStatus, row.status),
        handwriting_font=_row_style_option(row, "hf"),
        ink_style=_row_style_option(row, "ink"),
        paper_texture=_row_style_option(row, "paper"),
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _row_to_public_profile(row: Any) -> PublicReaderProfile:
    return PublicReaderProfile(
        username=row.username,
        display_name=row.display_name,
        handwriting_font=_row_style_option(row, "hf"),
        ink_style=_row_style_option(row, "ink"),
        paper_texture=_row_style_option(row, "paper"),
    )


class PostgresProfileRepository:
    """Authoritative PostgreSQL adapter for styles and reader profiles."""

    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def seed_canonical_styles(
        self,
        seeds: dict[StyleCategory, tuple[StyleSeedItem, ...]],
    ) -> StyleSeedSummary:
        """Upsert canonical styles by stable slug without altering IDs or ``is_active``."""
        now = datetime.now(UTC)
        counts: dict[StyleCategory, int] = {
            "handwriting_fonts": 0,
            "ink_styles": 0,
            "paper_textures": 0,
        }
        try:
            async with self._engine.begin() as conn:
                for category, items in seeds.items():
                    table = _STYLE_TABLES[category]
                    for item in items:
                        stmt = (
                            postgresql.insert(table)
                            .values(
                                slug=item.slug,
                                display_name=item.display_name,
                                asset_path=item.asset_path,
                                is_active=item.is_active,
                                created_at=now,
                            )
                            .on_conflict_do_update(
                                index_elements=[table.c.slug],
                                set_={
                                    "display_name": item.display_name,
                                    "asset_path": item.asset_path,
                                },
                            )
                        )
                        await conn.execute(stmt)
                        counts[category] += 1
        except (SQLAlchemyError, OSError, TimeoutError) as exc:
            raise ProfileInfrastructureError(f"style seed failed: {type(exc).__name__}") from exc

        return StyleSeedSummary(
            handwriting_fonts=counts["handwriting_fonts"],
            ink_styles=counts["ink_styles"],
            paper_textures=counts["paper_textures"],
        )

    async def list_active_styles(self) -> StyleCatalog:
        """Fetch all active reference styles in deterministic canonical order."""
        try:
            async with self._engine.connect() as conn:
                results: dict[StyleCategory, tuple[StyleOption, ...]] = {}
                for category, table in _STYLE_TABLES.items():
                    rows = (
                        await conn.execute(
                            sa.select(
                                table.c.id,
                                table.c.slug,
                                table.c.display_name,
                                table.c.asset_path,
                            ).where(table.c.is_active.is_(True))
                        )
                    ).all()
                    order_map = _CANONICAL_ORDER[category]
                    options = sorted(
                        (
                            StyleOption(
                                id=row.id,
                                slug=row.slug,
                                display_name=row.display_name,
                                asset_path=row.asset_path,
                            )
                            for row in rows
                        ),
                        key=lambda opt: (
                            order_map.get(opt.slug, 10_000),
                            opt.display_name.lower(),
                            opt.slug,
                        ),
                    )
                    results[category] = tuple(options)
        except (SQLAlchemyError, OSError, TimeoutError) as exc:
            raise ProfileInfrastructureError(
                f"style catalog query failed: {type(exc).__name__}"
            ) from exc

        return StyleCatalog(
            handwriting_fonts=results["handwriting_fonts"],
            ink_styles=results["ink_styles"],
            paper_textures=results["paper_textures"],
        )

    async def get_reader_profile(self, user_id: UUID) -> ReaderProfile | None:
        """Fetch a single application user's profile joined with selected styles."""
        try:
            async with self._engine.connect() as conn:
                row = (
                    await conn.execute(_profile_select().where(users_table.c.id == user_id))
                ).first()
        except (SQLAlchemyError, OSError, TimeoutError) as exc:
            raise ProfileInfrastructureError(
                f"profile lookup failed: {type(exc).__name__}"
            ) from exc

        return _row_to_reader_profile(row) if row is not None else None

    async def get_public_profile_by_username(self, username: str) -> PublicReaderProfile | None:
        """Fetch minimal public Reader Identity for an active user by username."""
        try:
            async with self._engine.connect() as conn:
                row = (
                    await conn.execute(
                        _profile_select().where(
                            sa.and_(
                                users_table.c.username == username,
                                users_table.c.status == "active",
                            )
                        )
                    )
                ).first()
        except (SQLAlchemyError, OSError, TimeoutError) as exc:
            raise ProfileInfrastructureError(
                f"public profile lookup failed: {type(exc).__name__}"
            ) from exc

        return _row_to_public_profile(row) if row is not None else None

    async def update_reader_profile(
        self,
        user_id: UUID,
        *,
        username: str | _UnsetType,
        display_name: str | _UnsetType,
        handwriting_font_id: UUID | None | _UnsetType,
        ink_style_id: UUID | None | _UnsetType,
        paper_texture_id: UUID | None | _UnsetType,
        updated_at: datetime,
    ) -> ReaderProfile | None:
        """Validate active style references and apply a partial profile update."""
        updates: dict[str, Any] = {"updated_at": updated_at}
        if not isinstance(username, _UnsetType):
            updates["username"] = username
        if not isinstance(display_name, _UnsetType):
            updates["display_name"] = display_name
        if not isinstance(handwriting_font_id, _UnsetType):
            updates["handwriting_font_id"] = handwriting_font_id
        if not isinstance(ink_style_id, _UnsetType):
            updates["ink_style_id"] = ink_style_id
        if not isinstance(paper_texture_id, _UnsetType):
            updates["paper_texture_id"] = paper_texture_id

        style_checks: list[tuple[StyleCategory, UUID | None | _UnsetType, str]] = [
            ("handwriting_fonts", handwriting_font_id, "handwriting_font_id"),
            ("ink_styles", ink_style_id, "ink_style_id"),
            ("paper_textures", paper_texture_id, "paper_texture_id"),
        ]

        try:
            async with self._engine.begin() as conn:
                for category, style_id, field_name in style_checks:
                    if isinstance(style_id, _UnsetType) or style_id is None:
                        continue
                    table = _STYLE_TABLES[category]
                    exists = (
                        await conn.execute(
                            sa.select(table.c.id).where(
                                sa.and_(table.c.id == style_id, table.c.is_active.is_(True))
                            )
                        )
                    ).first()
                    if exists is None:
                        raise InvalidStyleError(
                            f"Selected {field_name} does not exist or is inactive."
                        )

                result = await conn.execute(
                    sa.update(users_table)
                    .where(users_table.c.id == user_id)
                    .values(**updates)
                    .returning(users_table.c.id)
                )
                if result.first() is None:
                    return None

                row = (
                    await conn.execute(_profile_select().where(users_table.c.id == user_id))
                ).first()
        except InvalidStyleError:
            raise
        except IntegrityError as exc:
            err_text = str(exc.orig).lower() if exc.orig is not None else str(exc).lower()
            if "uq_users_username" in err_text or "username" in err_text:
                raise UsernameTakenError("That username is already taken.") from exc
            raise ProfileInfrastructureError(
                f"profile update integrity error: {type(exc).__name__}"
            ) from exc
        except (SQLAlchemyError, OSError, TimeoutError) as exc:
            raise ProfileInfrastructureError(
                f"profile update failed: {type(exc).__name__}"
            ) from exc

        return _row_to_reader_profile(row) if row is not None else None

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
            raise ProfileInfrastructureError(
                f"audit event insert failed: {type(exc).__name__}"
            ) from exc
