"""Application service and ports for administrative moderation and CLI bootstrap."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Protocol
from uuid import UUID

from app.application.annotation_service import AnnotationNotFoundError
from app.application.comment_service import CommentNotFoundError
from app.application.reader_profile_service import UserNotFoundError
from app.domain.auth import AuthenticatedUser, UserRole, UserStatus
from app.domain.comments import ModerationStatus
from app.domain.moderation import (
    DEFAULT_ADMIN_PAGE_LIMIT,
    AdminAnnotationSummary,
    AdminCommentSummary,
    AdminUserSummary,
    AuditEventSummary,
    CommentStatusFilter,
    ModerationValidationError,
    PaginatedResult,
    UserRoleFilter,
    UserStatusFilter,
    validate_moderation_pagination,
    validate_moderation_reason,
)

logger = logging.getLogger("app.application.moderation_service")


class ModerationInfrastructureError(Exception):
    """Raised when PostgreSQL is unavailable during administrative moderation."""


class SessionRevokerPort(Protocol):
    async def revoke_user_sessions(self, user_id: UUID) -> int: ...


class ModerationCacheInvalidatorPort(Protocol):
    async def invalidate_public_profile(self, username: str) -> None: ...

    async def invalidate_chapter_annotations(self) -> None: ...


class ModerationRepositoryPort(Protocol):
    async def list_comments(
        self,
        *,
        status_filter: CommentStatusFilter,
        limit: int,
        offset: int,
    ) -> PaginatedResult[AdminCommentSummary]: ...

    async def set_comment_moderation_status(
        self,
        comment_id: UUID,
        *,
        moderation_status: ModerationStatus,
        updated_at: datetime,
    ) -> AdminCommentSummary | None: ...

    async def list_annotations(
        self,
        *,
        limit: int,
        offset: int,
    ) -> PaginatedResult[AdminAnnotationSummary]: ...

    async def soft_delete_annotation(
        self,
        annotation_id: UUID,
        *,
        deleted_at: datetime,
    ) -> bool: ...

    async def list_users(
        self,
        *,
        query: str | None,
        status_filter: UserStatusFilter,
        role_filter: UserRoleFilter,
        limit: int,
        offset: int,
    ) -> PaginatedResult[AdminUserSummary]: ...

    async def set_user_status(
        self,
        target_user_id: UUID,
        *,
        actor_user_id: UUID,
        next_status: UserStatus,
        updated_at: datetime,
    ) -> tuple[AdminUserSummary, UserStatus] | None: ...

    async def set_user_role(
        self,
        target_user_id: UUID,
        *,
        actor_user_id: UUID,
        next_role: UserRole,
        updated_at: datetime,
    ) -> tuple[AdminUserSummary, UserRole] | None: ...

    async def promote_active_user_to_admin_by_username(
        self,
        username: str,
        *,
        updated_at: datetime,
    ) -> tuple[AdminUserSummary, UserRole] | None: ...

    async def list_audit_events(
        self,
        *,
        action_filter: str | None,
        limit: int,
        offset: int,
    ) -> PaginatedResult[AuditEventSummary]: ...

    async def record_audit_event(
        self,
        *,
        actor_user_id: UUID | None,
        action: str,
        target_type: str,
        target_id: UUID | None = None,
        metadata: dict[str, object] | None = None,
    ) -> None: ...


class ModerationService:
    """Coordinates ADMIN moderation workflows, session revocation, cache invalidation, and audit."""

    def __init__(
        self,
        *,
        repository: ModerationRepositoryPort,
        session_revoker: SessionRevokerPort | None = None,
        cache: ModerationCacheInvalidatorPort | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._repository = repository
        self._session_revoker = session_revoker
        self._cache = cache
        self._clock = clock or (lambda: datetime.now(UTC))

    async def list_comments(
        self,
        *,
        status_filter: CommentStatusFilter = "all",
        limit: int = DEFAULT_ADMIN_PAGE_LIMIT,
        offset: int = 0,
    ) -> PaginatedResult[AdminCommentSummary]:
        clean_limit, clean_offset = validate_moderation_pagination(limit=limit, offset=offset)
        return await self._repository.list_comments(
            status_filter=status_filter,
            limit=clean_limit,
            offset=clean_offset,
        )

    async def set_comment_moderation_status(
        self,
        actor: AuthenticatedUser,
        comment_id: UUID,
        *,
        moderation_status: ModerationStatus,
        reason: str | None = None,
    ) -> AdminCommentSummary:
        clean_reason = validate_moderation_reason(reason)
        updated = await self._repository.set_comment_moderation_status(
            comment_id,
            moderation_status=moderation_status,
            updated_at=self._clock(),
        )
        if updated is None:
            raise CommentNotFoundError("Comment not found.")

        await self._safe_invalidate_annotations()
        metadata: dict[str, object] = {
            "annotation_id": str(updated.annotation_id),
            "moderation_status": moderation_status,
        }
        if clean_reason is not None:
            metadata["reason"] = clean_reason
        await self._safe_audit(
            actor_user_id=actor.id,
            action="comment.hidden" if moderation_status == "hidden" else "comment.restored",
            target_type="comment",
            target_id=updated.id,
            metadata=metadata,
        )
        return updated

    async def list_annotations(
        self,
        *,
        limit: int = DEFAULT_ADMIN_PAGE_LIMIT,
        offset: int = 0,
    ) -> PaginatedResult[AdminAnnotationSummary]:
        clean_limit, clean_offset = validate_moderation_pagination(limit=limit, offset=offset)
        return await self._repository.list_annotations(limit=clean_limit, offset=clean_offset)

    async def delete_annotation(
        self,
        actor: AuthenticatedUser,
        annotation_id: UUID,
        *,
        reason: str | None = None,
    ) -> None:
        clean_reason = validate_moderation_reason(reason)
        deleted = await self._repository.soft_delete_annotation(
            annotation_id,
            deleted_at=self._clock(),
        )
        if not deleted:
            raise AnnotationNotFoundError("Annotation not found.")

        await self._safe_invalidate_annotations()
        metadata: dict[str, object] = {"deleted_by_role": actor.role, "source": "admin_panel"}
        if clean_reason is not None:
            metadata["reason"] = clean_reason
        await self._safe_audit(
            actor_user_id=actor.id,
            action="annotation.deleted",
            target_type="annotation",
            target_id=annotation_id,
            metadata=metadata,
        )

    async def list_users(
        self,
        *,
        query: str | None = None,
        status_filter: UserStatusFilter = "all",
        role_filter: UserRoleFilter = "all",
        limit: int = DEFAULT_ADMIN_PAGE_LIMIT,
        offset: int = 0,
    ) -> PaginatedResult[AdminUserSummary]:
        clean_limit, clean_offset = validate_moderation_pagination(limit=limit, offset=offset)
        clean_query = query.strip() if query else None
        if clean_query and len(clean_query) > 80:
            raise ModerationValidationError("Search query cannot exceed 80 characters.")
        return await self._repository.list_users(
            query=clean_query or None,
            status_filter=status_filter,
            role_filter=role_filter,
            limit=clean_limit,
            offset=clean_offset,
        )

    async def set_user_status(
        self,
        actor: AuthenticatedUser,
        target_user_id: UUID,
        *,
        next_status: UserStatus,
        reason: str | None = None,
    ) -> AdminUserSummary:
        clean_reason = validate_moderation_reason(reason)
        result = await self._repository.set_user_status(
            target_user_id,
            actor_user_id=actor.id,
            next_status=next_status,
            updated_at=self._clock(),
        )
        if result is None:
            raise UserNotFoundError("User not found.")
        updated, previous_status = result

        revoked_count = 0
        if next_status == "suspended":
            revoked_count = await self._safe_revoke_sessions(updated.id)

        await self._safe_invalidate_profile(updated.username)
        await self._safe_invalidate_annotations()

        metadata: dict[str, object] = {
            "previous_status": previous_status,
            "new_status": next_status,
        }
        if next_status == "suspended":
            metadata["revoked_sessions"] = revoked_count
        if clean_reason is not None:
            metadata["reason"] = clean_reason

        await self._safe_audit(
            actor_user_id=actor.id,
            action="user.suspended" if next_status == "suspended" else "user.reactivated",
            target_type="user",
            target_id=updated.id,
            metadata=metadata,
        )
        return updated

    async def set_user_role(
        self,
        actor: AuthenticatedUser,
        target_user_id: UUID,
        *,
        next_role: UserRole,
        reason: str | None = None,
    ) -> AdminUserSummary:
        clean_reason = validate_moderation_reason(reason)
        result = await self._repository.set_user_role(
            target_user_id,
            actor_user_id=actor.id,
            next_role=next_role,
            updated_at=self._clock(),
        )
        if result is None:
            raise UserNotFoundError("User not found.")
        updated, previous_role = result

        metadata: dict[str, object] = {
            "previous_role": previous_role,
            "new_role": next_role,
        }
        if clean_reason is not None:
            metadata["reason"] = clean_reason

        await self._safe_audit(
            actor_user_id=actor.id,
            action="user.role_changed",
            target_type="user",
            target_id=updated.id,
            metadata=metadata,
        )
        return updated

    async def promote_admin_by_username(self, raw_username: str) -> tuple[AdminUserSummary, bool]:
        """Promote an existing active user to ADMIN from the operational CLI.

        Returns ``(user, changed)`` where ``changed`` is ``False`` if the user
        was already an ``ADMIN``.
        """
        normalized = raw_username.strip().lower()
        if not normalized:
            raise ModerationValidationError("Username cannot be empty.")

        result = await self._repository.promote_active_user_to_admin_by_username(
            normalized,
            updated_at=self._clock(),
        )
        if result is None:
            raise UserNotFoundError(f"User '{normalized}' was not found.")
        updated, previous_role = result
        changed = previous_role != "ADMIN"
        if changed:
            await self._safe_audit(
                actor_user_id=None,
                action="user.role_changed",
                target_type="user",
                target_id=updated.id,
                metadata={
                    "previous_role": previous_role,
                    "new_role": "ADMIN",
                    "source": "cli",
                },
            )
        return updated, changed

    async def list_audit_events(
        self,
        *,
        action_filter: str | None = None,
        limit: int = DEFAULT_ADMIN_PAGE_LIMIT,
        offset: int = 0,
    ) -> PaginatedResult[AuditEventSummary]:
        clean_limit, clean_offset = validate_moderation_pagination(limit=limit, offset=offset)
        clean_action = action_filter.strip() if action_filter else None
        if clean_action and len(clean_action) > 80:
            raise ModerationValidationError("Action filter cannot exceed 80 characters.")
        return await self._repository.list_audit_events(
            action_filter=clean_action or None,
            limit=clean_limit,
            offset=clean_offset,
        )

    async def _safe_revoke_sessions(self, user_id: UUID) -> int:
        if self._session_revoker is None:
            return 0
        try:
            return await self._session_revoker.revoke_user_sessions(user_id)
        except Exception as exc:  # noqa: BLE001 - DB status='suspended' already fails closed
            logger.warning(
                "session_revocation_failed user_id=%s error=%s",
                user_id,
                type(exc).__name__,
            )
            return 0

    async def _safe_invalidate_profile(self, username: str) -> None:
        if self._cache is None:
            return
        try:
            await self._cache.invalidate_public_profile(username)
        except Exception as exc:  # noqa: BLE001 - best-effort derived cache invalidation
            logger.warning("public_profile_invalidate_failed error=%s", type(exc).__name__)

    async def _safe_invalidate_annotations(self) -> None:
        if self._cache is None:
            return
        try:
            await self._cache.invalidate_chapter_annotations()
        except Exception as exc:  # noqa: BLE001 - best-effort derived cache invalidation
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
