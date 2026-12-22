"""Application service and ports for flat comments attached to annotations."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol
from uuid import UUID

from app.application.annotation_service import AnnotationNotFoundError
from app.application.auth_service import ForbiddenError
from app.domain.auth import AuthenticatedUser
from app.domain.comments import (
    CommentItem,
    RawCommentRow,
    can_delete_comment,
    can_edit_comment,
    project_visible_comments,
    validate_comment_body,
)

logger = logging.getLogger("app.application.comment_service")


class CommentNotFoundError(Exception):
    """Raised when a comment does not exist, is soft-deleted, or is not visible."""


class CommentInfrastructureError(Exception):
    """Raised when PostgreSQL is unavailable during comment operations."""


@dataclass(frozen=True)
class CommentWithOwner:
    """Active comment paired with its owning ``users.id`` and moderation visibility."""

    comment: CommentItem
    owner_user_id: UUID
    moderation_status: str


class CommentRepositoryPort(Protocol):
    async def annotation_is_publicly_active(self, annotation_id: UUID) -> bool: ...

    async def list_raw_comments_for_annotation(
        self,
        annotation_id: UUID,
    ) -> list[RawCommentRow]: ...

    async def create_comment(
        self,
        *,
        annotation_id: UUID,
        user_id: UUID,
        body: str,
        now: datetime,
    ) -> CommentItem: ...

    async def get_active_comment_with_owner(self, comment_id: UUID) -> CommentWithOwner | None: ...

    async def update_comment_body(
        self,
        comment_id: UUID,
        *,
        body: str,
        updated_at: datetime,
    ) -> CommentItem | None: ...

    async def soft_delete_comment(self, comment_id: UUID, *, deleted_at: datetime) -> bool: ...

    async def record_audit_event(
        self,
        *,
        actor_user_id: UUID | None,
        action: str,
        target_type: str,
        target_id: UUID | None = None,
        metadata: dict[str, object] | None = None,
    ) -> None: ...


class AnnotationsCacheInvalidatorPort(Protocol):
    async def invalidate_chapter_annotations(self) -> None: ...


class CommentService:
    """Coordinates single-level annotation comment CRUD with strict ownership and visibility."""

    def __init__(
        self,
        *,
        repository: CommentRepositoryPort,
        cache: AnnotationsCacheInvalidatorPort | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._repository = repository
        self._cache = cache
        self._clock = clock or (lambda: datetime.now(UTC))

    async def list_annotation_comments(self, annotation_id: UUID) -> list[CommentItem]:
        """Return visible flat comments for an active annotation of an active author."""
        if not await self._repository.annotation_is_publicly_active(annotation_id):
            raise AnnotationNotFoundError("Annotation not found.")
        raw_rows = await self._repository.list_raw_comments_for_annotation(annotation_id)
        return project_visible_comments(raw_rows)

    async def create_comment(
        self,
        user: AuthenticatedUser,
        annotation_id: UUID,
        *,
        body: str,
    ) -> CommentItem:
        """Create a direct comment on an active annotation."""
        normalized_body = validate_comment_body(body)
        if not await self._repository.annotation_is_publicly_active(annotation_id):
            raise AnnotationNotFoundError("Annotation not found.")

        created = await self._repository.create_comment(
            annotation_id=annotation_id,
            user_id=user.id,
            body=normalized_body,
            now=self._clock(),
        )
        await self._safe_invalidate_annotations_cache()
        await self._safe_audit(
            actor_user_id=user.id,
            action="comment.created",
            target_type="comment",
            target_id=created.id,
            metadata={"annotation_id": str(annotation_id)},
        )
        return created

    async def update_comment(
        self,
        user: AuthenticatedUser,
        comment_id: UUID,
        *,
        body: str,
    ) -> CommentItem:
        """Edit an active visible comment's body (owner only)."""
        normalized_body = validate_comment_body(body)
        existing = await self._repository.get_active_comment_with_owner(comment_id)
        if existing is None or existing.moderation_status != "visible":
            raise CommentNotFoundError("Comment not found.")
        if not can_edit_comment(user, existing.owner_user_id):
            raise ForbiddenError("You can only edit your own comments.")

        updated = await self._repository.update_comment_body(
            comment_id,
            body=normalized_body,
            updated_at=self._clock(),
        )
        if updated is None:
            raise CommentNotFoundError("Comment not found.")

        await self._safe_audit(
            actor_user_id=user.id,
            action="comment.updated",
            target_type="comment",
            target_id=updated.id,
            metadata={"annotation_id": str(updated.annotation_id)},
        )
        return updated

    async def delete_comment(self, user: AuthenticatedUser, comment_id: UUID) -> None:
        """Soft-delete an active comment (owner or ADMIN)."""
        existing = await self._repository.get_active_comment_with_owner(comment_id)
        if existing is None:
            raise CommentNotFoundError("Comment not found.")
        if not can_delete_comment(user, existing.owner_user_id):
            raise ForbiddenError("You are not authorized to delete this comment.")

        deleted = await self._repository.soft_delete_comment(
            comment_id,
            deleted_at=self._clock(),
        )
        if not deleted:
            raise CommentNotFoundError("Comment not found.")

        await self._safe_invalidate_annotations_cache()
        await self._safe_audit(
            actor_user_id=user.id,
            action="comment.deleted",
            target_type="comment",
            target_id=comment_id,
            metadata={"deleted_by_role": user.role},
        )

    async def _safe_invalidate_annotations_cache(self) -> None:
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
