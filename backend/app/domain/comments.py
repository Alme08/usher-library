"""Pure domain models, validation, flat visibility projection, and ownership rules for comments.

Uses only the Python standard library so comment validation, public visibility
filtering, and ownership checks stay decoupled from FastAPI and SQLAlchemy.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal
from uuid import UUID

from app.domain.auth import AuthenticatedUser, is_admin_user
from app.domain.reader_profile import StyleOption

ModerationStatus = Literal["visible", "hidden"]

MAX_COMMENT_BODY_LENGTH: Final[int] = 2000
_DISALLOWED_CONTROL_RE: Final[re.Pattern[str]] = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


class CommentValidationError(ValueError):
    """Raised when a comment body violates domain invariants."""


@dataclass(frozen=True)
class CommentAuthor:
    """Public visual identity attached to a visible comment."""

    username: str
    display_name: str
    ink_style: StyleOption | None


@dataclass(frozen=True)
class RawCommentRow:
    """Database row projection used to filter publicly visible flat comments."""

    id: UUID
    annotation_id: UUID
    parent_comment_id: UUID | None
    body: str
    moderation_status: ModerationStatus
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None
    author_active: bool
    author: CommentAuthor

    @property
    def is_publicly_visible(self) -> bool:
        return (
            self.parent_comment_id is None
            and self.deleted_at is None
            and self.moderation_status == "visible"
            and self.author_active
        )


@dataclass(frozen=True)
class CommentItem:
    """A single visible comment attached directly to an annotation."""

    id: UUID
    annotation_id: UUID
    body: str
    created_at: datetime
    updated_at: datetime
    author: CommentAuthor


def validate_comment_body(raw_body: str) -> str:
    """Trim and validate plain-text comment prose (1..2000 chars, no HTML/controls)."""
    if not isinstance(raw_body, str):
        raise CommentValidationError("Comment body must be a string.")
    if _DISALLOWED_CONTROL_RE.search(raw_body):
        raise CommentValidationError("Comment body cannot contain control characters.")
    normalized = raw_body.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not normalized:
        raise CommentValidationError("Comment body cannot be empty.")
    if len(normalized) > MAX_COMMENT_BODY_LENGTH:
        raise CommentValidationError(
            f"Comment body cannot exceed {MAX_COMMENT_BODY_LENGTH} characters."
        )
    if "<" in normalized or ">" in normalized:
        raise CommentValidationError("Comment body must be plain text without angle brackets.")
    return normalized


def project_visible_comments(rows: Sequence[RawCommentRow]) -> list[CommentItem]:
    """Return publicly visible top-level comments in ascending chronological order.

    Hidden, soft-deleted, suspended-author, or nested rows are never exposed.
    """
    ordered = sorted(rows, key=lambda r: (r.created_at, str(r.id)))
    return [
        CommentItem(
            id=row.id,
            annotation_id=row.annotation_id,
            body=row.body,
            created_at=row.created_at,
            updated_at=row.updated_at,
            author=row.author,
        )
        for row in ordered
        if row.is_publicly_visible
    ]


def can_edit_comment(user: AuthenticatedUser, owner_user_id: UUID) -> bool:
    """Only the active owner may edit their own comment."""
    return user.status == "active" and user.id == owner_user_id


def can_delete_comment(user: AuthenticatedUser, owner_user_id: UUID) -> bool:
    """The active owner or an active ADMIN may soft-delete a comment."""
    if user.status != "active":
        return False
    return user.id == owner_user_id or is_admin_user(user)
