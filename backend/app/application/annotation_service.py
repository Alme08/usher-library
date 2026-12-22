"""Application service and ports for collaborative book annotations."""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol
from uuid import UUID

from app.application.auth_service import ForbiddenError
from app.domain.annotations import (
    AnnotationKind,
    AnnotationRecord,
    AnnotationValidationError,
    can_delete_annotation,
    can_edit_annotation,
    validate_annotation_body,
    validate_annotation_creation,
)
from app.domain.auth import AuthenticatedUser

logger = logging.getLogger("app.application.annotation_service")

MAX_ANNOTATIONS_LIMIT = 500


class ParagraphNotFoundError(Exception):
    """Raised when the referenced canonical paragraph does not exist or is unpublished."""


class AnnotationNotFoundError(Exception):
    """Raised when an annotation does not exist or has been soft-deleted."""


class AnnotationAlreadyExistsError(Exception):
    """Raised when the reader already has an active annotation on the exact same range."""


class AnnotationInfrastructureError(Exception):
    """Raised when PostgreSQL is unavailable during annotation operations."""


@dataclass(frozen=True)
class AnnotationWithOwner:
    """Active annotation paired with its authoritative owning ``users.id``."""

    annotation: AnnotationRecord
    owner_user_id: UUID


class AnnotationRepositoryPort(Protocol):
    async def list_chapter_annotations(
        self,
        *,
        slug: str,
        chapter_number: int,
        paragraph_id: UUID | None = None,
        limit: int = MAX_ANNOTATIONS_LIMIT,
    ) -> list[AnnotationRecord]: ...

    async def get_published_paragraph_text(self, paragraph_id: UUID) -> str | None: ...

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
    ) -> AnnotationRecord: ...

    async def get_active_annotation_with_owner(
        self,
        annotation_id: UUID,
    ) -> AnnotationWithOwner | None: ...

    async def update_annotation_to_note(
        self,
        annotation_id: UUID,
        *,
        body: str,
        updated_at: datetime,
    ) -> AnnotationRecord | None: ...

    async def soft_delete_annotation(
        self,
        annotation_id: UUID,
        *,
        deleted_at: datetime,
    ) -> bool: ...

    async def record_audit_event(
        self,
        *,
        actor_user_id: UUID | None,
        action: str,
        target_type: str,
        target_id: UUID | None = None,
        metadata: dict[str, object] | None = None,
    ) -> None: ...


class ChapterAnnotationsCachePort(Protocol):
    async def get_chapter_annotations(
        self,
        slug: str,
        chapter_number: int,
    ) -> list[AnnotationRecord] | None: ...

    async def set_chapter_annotations(
        self,
        slug: str,
        chapter_number: int,
        records: Sequence[AnnotationRecord],
    ) -> None: ...

    async def invalidate_chapter_annotations(self) -> None: ...


class AnnotationService:
    """Coordinates UTF-16 validated annotation CRUD with server-side ownership checks."""

    def __init__(
        self,
        *,
        repository: AnnotationRepositoryPort,
        cache: ChapterAnnotationsCachePort | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._repository = repository
        self._cache = cache
        self._clock = clock or (lambda: datetime.now(UTC))

    async def list_chapter_annotations(
        self,
        *,
        slug: str,
        chapter_number: int,
        paragraph_id: UUID | None = None,
        limit: int = MAX_ANNOTATIONS_LIMIT,
    ) -> list[AnnotationRecord]:
        """Return active public annotations of active users for a published chapter."""
        if limit < 1 or limit > MAX_ANNOTATIONS_LIMIT:
            raise AnnotationValidationError(
                f"limit must be between 1 and {MAX_ANNOTATIONS_LIMIT}."
            )

        use_cache = (
            self._cache is not None
            and paragraph_id is None
            and limit == MAX_ANNOTATIONS_LIMIT
        )
        if use_cache and self._cache is not None:
            try:
                cached = await self._cache.get_chapter_annotations(slug, chapter_number)
            except Exception as exc:  # noqa: BLE001 - fail-open cache
                logger.warning("annotations_cache_read_failed error=%s", type(exc).__name__)
            else:
                if cached is not None:
                    return cached

        records = await self._repository.list_chapter_annotations(
            slug=slug,
            chapter_number=chapter_number,
            paragraph_id=paragraph_id,
            limit=limit,
        )

        if use_cache and self._cache is not None:
            try:
                await self._cache.set_chapter_annotations(slug, chapter_number, records)
            except Exception as exc:  # noqa: BLE001 - non-fatal cache write
                logger.warning("annotations_cache_write_failed error=%s", type(exc).__name__)
        return records

    async def create_annotation(
        self,
        user: AuthenticatedUser,
        *,
        paragraph_id: UUID,
        start_offset: int,
        end_offset: int,
        kind: AnnotationKind,
        body: str | None,
    ) -> AnnotationRecord:
        """Validate UTF-16 range against canonical text and persist a new annotation."""
        paragraph_text = await self._repository.get_published_paragraph_text(paragraph_id)
        if paragraph_text is None:
            raise ParagraphNotFoundError("Published paragraph not found.")

        selected_text, normalized_body = validate_annotation_creation(
            paragraph_text=paragraph_text,
            start_offset=start_offset,
            end_offset=end_offset,
            kind=kind,
            body=body,
        )

        created = await self._repository.create_annotation(
            paragraph_id=paragraph_id,
            user_id=user.id,
            start_offset=start_offset,
            end_offset=end_offset,
            selected_text=selected_text,
            kind=kind,
            body=normalized_body,
            now=self._clock(),
        )
        await self._safe_invalidate_cache()
        await self._safe_audit(
            actor_user_id=user.id,
            action="annotation.created",
            target_type="annotation",
            target_id=created.id,
            metadata={"kind": created.kind, "paragraph_id": str(paragraph_id)},
        )
        return created

    async def update_annotation(
        self,
        user: AuthenticatedUser,
        annotation_id: UUID,
        *,
        body: str,
    ) -> AnnotationRecord:
        """Edit an active note body or promote the owner's highlight to a note."""
        normalized_body = validate_annotation_body(body)
        existing = await self._repository.get_active_annotation_with_owner(annotation_id)
        if existing is None:
            raise AnnotationNotFoundError("Annotation not found.")
        if not can_edit_annotation(user, existing.owner_user_id):
            raise ForbiddenError("You can only edit your own annotations.")

        updated = await self._repository.update_annotation_to_note(
            annotation_id,
            body=normalized_body,
            updated_at=self._clock(),
        )
        if updated is None:
            raise AnnotationNotFoundError("Annotation not found.")

        await self._safe_invalidate_cache()
        await self._safe_audit(
            actor_user_id=user.id,
            action="annotation.updated",
            target_type="annotation",
            target_id=updated.id,
            metadata={"previous_kind": existing.annotation.kind, "kind": updated.kind},
        )
        return updated

    async def delete_annotation(
        self,
        user: AuthenticatedUser,
        annotation_id: UUID,
    ) -> None:
        """Soft-delete an active annotation if authorized (owner or ADMIN)."""
        existing = await self._repository.get_active_annotation_with_owner(annotation_id)
        if existing is None:
            raise AnnotationNotFoundError("Annotation not found.")
        if not can_delete_annotation(user, existing.owner_user_id):
            raise ForbiddenError("You are not authorized to delete this annotation.")

        deleted = await self._repository.soft_delete_annotation(
            annotation_id,
            deleted_at=self._clock(),
        )
        if not deleted:
            raise AnnotationNotFoundError("Annotation not found.")

        await self._safe_invalidate_cache()
        await self._safe_audit(
            actor_user_id=user.id,
            action="annotation.deleted",
            target_type="annotation",
            target_id=annotation_id,
            metadata={"deleted_by_role": user.role},
        )

    async def _safe_invalidate_cache(self) -> None:
        if self._cache is None:
            return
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
        except Exception as exc:  # noqa: BLE001 - best-effort audit after committed write
            logger.warning(
                "audit_event_write_failed action=%s error=%s",
                action,
                type(exc).__name__,
            )
