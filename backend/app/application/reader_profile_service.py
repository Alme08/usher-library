"""Application service and ports for reader profiles and reference styles."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol
from uuid import UUID

from app.domain.reader_profile import (
    CANONICAL_STYLE_SEEDS,
    ProfileValidationError,
    PublicReaderProfile,
    ReaderProfile,
    StyleCatalog,
    StyleCategory,
    StyleSeedItem,
    compute_styles_etag,
    validate_display_name,
    validate_username,
)

logger = logging.getLogger("app.application.reader_profile_service")


class _UnsetType:
    """Sentinel distinguishing omitted PATCH fields from explicit ``None``."""


UNSET: _UnsetType = _UnsetType()


class ProfileInfrastructureError(Exception):
    """Raised when PostgreSQL is unavailable during profile or style operations."""


class UsernameTakenError(Exception):
    """Raised when a requested username already belongs to another reader."""


class InvalidStyleError(Exception):
    """Raised when a style UUID does not exist or is inactive in its table."""


class UserNotFoundError(Exception):
    """Raised when a requested reader profile does not exist or is not visible."""


@dataclass(frozen=True)
class StyleSeedSummary:
    """Count of canonical style records ensured during startup seeding."""

    handwriting_fonts: int
    ink_styles: int
    paper_textures: int


@dataclass(frozen=True)
class ProfileUpdate:
    """Partial update request for the authenticated reader's own profile."""

    username: str | _UnsetType = UNSET
    display_name: str | _UnsetType = UNSET
    handwriting_font_id: UUID | None | _UnsetType = UNSET
    ink_style_id: UUID | None | _UnsetType = UNSET
    paper_texture_id: UUID | None | _UnsetType = UNSET

    def provided_field_names(self) -> tuple[str, ...]:
        fields: list[str] = []
        if not isinstance(self.username, _UnsetType):
            fields.append("username")
        if not isinstance(self.display_name, _UnsetType):
            fields.append("display_name")
        if not isinstance(self.handwriting_font_id, _UnsetType):
            fields.append("handwriting_font_id")
        if not isinstance(self.ink_style_id, _UnsetType):
            fields.append("ink_style_id")
        if not isinstance(self.paper_texture_id, _UnsetType):
            fields.append("paper_texture_id")
        return tuple(fields)


class ReaderProfileRepositoryPort(Protocol):
    async def seed_canonical_styles(
        self,
        seeds: dict[StyleCategory, tuple[StyleSeedItem, ...]],
    ) -> StyleSeedSummary: ...

    async def list_active_styles(self) -> StyleCatalog: ...

    async def get_reader_profile(self, user_id: UUID) -> ReaderProfile | None: ...

    async def get_public_profile_by_username(self, username: str) -> PublicReaderProfile | None: ...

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
    ) -> ReaderProfile | None: ...

    async def record_audit_event(
        self,
        *,
        actor_user_id: UUID | None,
        action: str,
        target_type: str,
        target_id: UUID | None = None,
        metadata: dict[str, object] | None = None,
    ) -> None: ...


class PublicProfileCachePort(Protocol):
    async def get_styles(self) -> StyleCatalog | None: ...

    async def set_styles(self, catalog: StyleCatalog) -> None: ...

    async def get_public_profile(self, username: str) -> PublicReaderProfile | None: ...

    async def set_public_profile(self, profile: PublicReaderProfile) -> None: ...

    async def invalidate_public_profile(self, username: str) -> None: ...

    async def invalidate_chapter_annotations(self) -> None: ...


class ReaderProfileService:
    """Coordinates reference style seeding, catalog queries, and profile updates."""

    def __init__(
        self,
        *,
        repository: ReaderProfileRepositoryPort,
        cache: PublicProfileCachePort | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._repository = repository
        self._cache = cache
        self._clock = clock or (lambda: datetime.now(UTC))

    async def seed_styles(self) -> StyleSeedSummary:
        """Ensure all canonical reference styles exist in PostgreSQL idempotently."""
        return await self._repository.seed_canonical_styles(CANONICAL_STYLE_SEEDS)

    async def list_active_styles(self) -> tuple[StyleCatalog, str]:
        """Return active styles grouped by axis along with a deterministic ETag."""
        if self._cache is not None:
            try:
                cached = await self._cache.get_styles()
            except Exception as exc:  # noqa: BLE001 - fail-open cache
                logger.warning("styles_cache_read_failed error=%s", type(exc).__name__)
            else:
                if cached is not None:
                    return cached, compute_styles_etag(cached)

        catalog = await self._repository.list_active_styles()
        if self._cache is not None:
            try:
                await self._cache.set_styles(catalog)
            except Exception as exc:  # noqa: BLE001 - non-fatal cache write
                logger.warning("styles_cache_write_failed error=%s", type(exc).__name__)
        return catalog, compute_styles_etag(catalog)

    async def get_my_profile(self, user_id: UUID) -> ReaderProfile:
        """Return the authenticated reader's complete profile."""
        profile = await self._repository.get_reader_profile(user_id)
        if profile is None:
            raise UserNotFoundError("Reader profile not found.")
        return profile

    async def get_public_profile(self, raw_username: str) -> PublicReaderProfile:
        """Return minimal public Reader Identity for an active user."""
        normalized = raw_username.strip().lower()
        if not normalized or len(normalized) > 64:
            raise UserNotFoundError("Reader not found.")

        if self._cache is not None:
            try:
                cached = await self._cache.get_public_profile(normalized)
            except Exception as exc:  # noqa: BLE001 - fail-open cache
                logger.warning("public_profile_cache_read_failed error=%s", type(exc).__name__)
            else:
                if cached is not None:
                    return cached

        profile = await self._repository.get_public_profile_by_username(normalized)
        if profile is None:
            raise UserNotFoundError("Reader not found.")

        if self._cache is not None:
            try:
                await self._cache.set_public_profile(profile)
            except Exception as exc:  # noqa: BLE001 - non-fatal cache write
                logger.warning("public_profile_cache_write_failed error=%s", type(exc).__name__)
        return profile

    async def update_my_profile(self, user_id: UUID, update: ProfileUpdate) -> ReaderProfile:
        """Validate and persist a partial profile update with audit logging."""
        changed_fields = update.provided_field_names()
        if not changed_fields:
            raise ProfileValidationError("At least one profile field must be provided.")

        validated_username: str | _UnsetType = UNSET
        if not isinstance(update.username, _UnsetType):
            validated_username = validate_username(update.username)

        validated_display_name: str | _UnsetType = UNSET
        if not isinstance(update.display_name, _UnsetType):
            validated_display_name = validate_display_name(update.display_name)

        previous_username: str | None = None
        if self._cache is not None and not isinstance(validated_username, _UnsetType):
            previous = await self._repository.get_reader_profile(user_id)
            if previous is not None:
                previous_username = previous.username

        updated = await self._repository.update_reader_profile(
            user_id,
            username=validated_username,
            display_name=validated_display_name,
            handwriting_font_id=update.handwriting_font_id,
            ink_style_id=update.ink_style_id,
            paper_texture_id=update.paper_texture_id,
            updated_at=self._clock(),
        )
        if updated is None:
            raise UserNotFoundError("Reader profile not found.")

        await self._safe_invalidate_profile_caches(
            previous_username=previous_username,
            current_username=updated.username,
        )

        await self._safe_audit(
            actor_user_id=user_id,
            action="user.profile_updated",
            target_type="user",
            target_id=user_id,
            metadata={"fields": list(changed_fields)},
        )
        return updated

    async def _safe_invalidate_profile_caches(
        self,
        *,
        previous_username: str | None,
        current_username: str,
    ) -> None:
        if self._cache is None:
            return
        usernames = {current_username}
        if previous_username:
            usernames.add(previous_username)
        for username in usernames:
            try:
                await self._cache.invalidate_public_profile(username)
            except Exception as exc:  # noqa: BLE001 - best-effort invalidation
                logger.warning("public_profile_invalidate_failed error=%s", type(exc).__name__)
        try:
            await self._cache.invalidate_chapter_annotations()
        except Exception as exc:  # noqa: BLE001 - best-effort invalidation
            logger.warning("annotations_cache_invalidate_failed error=%s", type(exc).__name__)

    async def _safe_audit(
        self,
        *,
        actor_user_id: UUID | None,
        action: str,
        target_type: str,
        target_id: UUID | None = None,
        metadata: dict[str, object] | None = None,
    ) -> None:
        try:
            await self._repository.record_audit_event(
                actor_user_id=actor_user_id,
                action=action,
                target_type=target_type,
                target_id=target_id,
                metadata=metadata,
            )
        except Exception as exc:  # noqa: BLE001 - best-effort audit after committed update
            logger.warning(
                "audit_event_write_failed action=%s error=%s",
                action,
                type(exc).__name__,
            )
