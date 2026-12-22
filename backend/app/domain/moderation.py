"""Pure domain models, validation, and anti-lockout guardrails for administrative moderation.

Uses only the Python standard library so moderation rules stay decoupled from
FastAPI, SQLAlchemy, and Redis.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal
from uuid import UUID

from app.domain.annotations import AnnotationKind
from app.domain.auth import UserRole, UserStatus
from app.domain.comments import ModerationStatus

MAX_MODERATION_REASON_LENGTH: Final[int] = 500
MAX_ADMIN_PAGE_LIMIT: Final[int] = 100
DEFAULT_ADMIN_PAGE_LIMIT: Final[int] = 25

_DISALLOWED_CONTROL_RE: Final[re.Pattern[str]] = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

CommentStatusFilter = Literal["all", "visible", "hidden"]
UserStatusFilter = Literal["all", "active", "suspended"]
UserRoleFilter = Literal["all", "READER", "ADMIN"]


class ModerationValidationError(ValueError):
    """Raised when moderation inputs (reason, pagination, filters) violate domain rules."""


class ModerationGuardrailError(Exception):
    """Raised when an administrative action would violate an anti-lockout guardrail."""


@dataclass(frozen=True)
class AdminCommentSummary:
    """Active comment row projected for the moderation panel."""

    id: UUID
    annotation_id: UUID
    body: str
    moderation_status: ModerationStatus
    selected_text: str
    author_id: UUID
    author_username: str
    author_display_name: str
    author_status: UserStatus
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class AdminAnnotationSummary:
    """Active annotation row projected for the moderation panel."""

    id: UUID
    paragraph_id: UUID
    kind: AnnotationKind
    selected_text: str
    body: str | None
    author_id: UUID
    author_username: str
    author_display_name: str
    author_status: UserStatus
    comment_count: int
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class AdminUserSummary:
    """Application user summary for administration (never includes keycloak_subject)."""

    id: UUID
    username: str
    display_name: str
    role: UserRole
    status: UserStatus
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class AuditEventSummary:
    """Append-only audit log entry projected for administrative inspection."""

    id: UUID
    actor_user_id: UUID | None
    actor_username: str | None
    action: str
    target_type: str
    target_id: UUID | None
    metadata: dict[str, object] | None
    created_at: datetime


@dataclass(frozen=True)
class PaginatedResult[T]:
    """Bounded page of records paired with the total matching count."""

    items: list[T]
    total: int
    limit: int
    offset: int


def validate_moderation_reason(raw_reason: str | None) -> str | None:
    """Normalize an optional plain-text moderation reason (<= 500 chars, no HTML/controls)."""
    if raw_reason is None:
        return None
    if not isinstance(raw_reason, str):
        raise ModerationValidationError("Moderation reason must be a string.")
    if _DISALLOWED_CONTROL_RE.search(raw_reason):
        raise ModerationValidationError("Moderation reason cannot contain control characters.")
    normalized = raw_reason.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not normalized:
        return None
    if len(normalized) > MAX_MODERATION_REASON_LENGTH:
        raise ModerationValidationError(
            f"Moderation reason cannot exceed {MAX_MODERATION_REASON_LENGTH} characters."
        )
    if "<" in normalized or ">" in normalized:
        raise ModerationValidationError(
            "Moderation reason must be plain text without angle brackets."
        )
    return normalized


def validate_moderation_pagination(*, limit: int, offset: int) -> tuple[int, int]:
    """Validate bounded pagination parameters for administrative list queries."""
    if limit < 1 or limit > MAX_ADMIN_PAGE_LIMIT:
        raise ModerationValidationError(
            f"limit must be between 1 and {MAX_ADMIN_PAGE_LIMIT}."
        )
    if offset < 0:
        raise ModerationValidationError("offset must be greater than or equal to 0.")
    return limit, offset


def validate_user_status_change(
    *,
    actor_user_id: UUID,
    target_user_id: UUID,
    target_current_role: UserRole,
    target_current_status: UserStatus,
    next_status: UserStatus,
    active_admin_count: int,
) -> None:
    """Enforce anti-lockout rules before suspending or reactivating an account."""
    if next_status == "suspended":
        if actor_user_id == target_user_id:
            raise ModerationGuardrailError("Administrators cannot suspend their own account.")
        if (
            target_current_role == "ADMIN"
            and target_current_status == "active"
            and active_admin_count <= 1
        ):
            raise ModerationGuardrailError(
                "Cannot suspend the last remaining active administrator."
            )


def validate_user_role_change(
    *,
    actor_user_id: UUID,
    target_user_id: UUID,
    target_current_role: UserRole,
    target_current_status: UserStatus,
    next_role: UserRole,
    active_admin_count: int,
) -> None:
    """Enforce anti-lockout rules before promoting or demoting an account."""
    if target_current_role == "ADMIN" and next_role == "READER":
        if actor_user_id == target_user_id:
            raise ModerationGuardrailError("Administrators cannot demote their own account.")
        if target_current_status == "active" and active_admin_count <= 1:
            raise ModerationGuardrailError(
                "Cannot demote the last remaining active administrator."
            )
