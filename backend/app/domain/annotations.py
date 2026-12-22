"""Pure domain models, UTF-16 offset validation, and authorization rules for annotations.

Uses only the Python standard library so UTF-16 code-unit slicing, surrogate
boundary checks, highlight/note invariants, and ownership rules stay decoupled
from FastAPI and SQLAlchemy.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal
from uuid import UUID

from app.domain.auth import AuthenticatedUser, is_admin_user
from app.domain.reader_profile import StyleOption

AnnotationKind = Literal["highlight", "note"]

MAX_NOTE_BODY_LENGTH: Final[int] = 2000
# Allow standard newlines (\n) and tabs? Disallow all ASCII control chars except \n and \r.
_DISALLOWED_CONTROL_RE: Final[re.Pattern[str]] = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


class AnnotationValidationError(ValueError):
    """Raised when an annotation range, kind, or note body violates domain invariants."""


@dataclass(frozen=True)
class AnnotationAuthor:
    """Public visual identity attached to an annotation."""

    username: str
    display_name: str
    handwriting_font: StyleOption | None
    ink_style: StyleOption | None


@dataclass(frozen=True)
class AnnotationRecord:
    """Persisted active annotation joined with its author's public Reader Identity."""

    id: UUID
    paragraph_id: UUID
    start_offset: int
    end_offset: int
    selected_text: str
    kind: AnnotationKind
    body: str | None
    created_at: datetime
    updated_at: datetime
    author: AnnotationAuthor
    comment_count: int = 0


def utf16_length(text: str) -> int:
    """Return the exact number of UTF-16 code units in ``text``."""
    return len(text.encode("utf-16-le")) // 2


def _is_low_surrogate(code_unit: int) -> bool:
    return 0xDC00 <= code_unit <= 0xDFFF


def validate_utf16_range(text: str, start_offset: int, end_offset: int) -> bytes:
    """Validate half-open UTF-16 offsets ``[start_offset, end_offset)`` against ``text``.

    Rejects negative, empty, reversed, out-of-bounds, and mid-surrogate-pair
    offsets. Returns the sliced UTF-16-LE bytes for exact text extraction.
    """
    if start_offset < 0 or end_offset <= start_offset:
        raise AnnotationValidationError(
            "Annotation offsets must satisfy 0 <= start_offset < end_offset."
        )

    encoded = text.encode("utf-16-le")
    total_units = len(encoded) // 2
    if end_offset > total_units:
        raise AnnotationValidationError(
            f"Annotation end_offset ({end_offset}) exceeds paragraph UTF-16 length ({total_units})."
        )

    if start_offset < total_units:
        start_unit = int.from_bytes(encoded[start_offset * 2 : start_offset * 2 + 2], "little")
        if _is_low_surrogate(start_unit):
            raise AnnotationValidationError(
                "start_offset cannot split a UTF-16 surrogate pair."
            )

    if end_offset < total_units:
        end_unit = int.from_bytes(encoded[end_offset * 2 : end_offset * 2 + 2], "little")
        if _is_low_surrogate(end_unit):
            raise AnnotationValidationError(
                "end_offset cannot split a UTF-16 surrogate pair."
            )

    return encoded[start_offset * 2 : end_offset * 2]


def extract_utf16_slice(text: str, start_offset: int, end_offset: int) -> str:
    """Extract canonical plain text for a validated half-open UTF-16 range."""
    sliced_bytes = validate_utf16_range(text, start_offset, end_offset)
    return sliced_bytes.decode("utf-16-le")


def validate_annotation_body(raw_body: str | None) -> str:
    """Normalize and validate plain-text note prose (1..2000 chars, no HTML/controls)."""
    if not isinstance(raw_body, str):
        raise AnnotationValidationError("A note must include plain-text body content.")
    if _DISALLOWED_CONTROL_RE.search(raw_body):
        raise AnnotationValidationError("Note body cannot contain control characters.")
    normalized = raw_body.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not normalized:
        raise AnnotationValidationError("Note body cannot be empty.")
    if len(normalized) > MAX_NOTE_BODY_LENGTH:
        raise AnnotationValidationError(
            f"Note body cannot exceed {MAX_NOTE_BODY_LENGTH} characters."
        )
    if "<" in normalized or ">" in normalized:
        raise AnnotationValidationError("Note body must be plain text without angle brackets.")
    return normalized


def validate_annotation_creation(
    *,
    paragraph_text: str,
    start_offset: int,
    end_offset: int,
    kind: AnnotationKind,
    body: str | None,
) -> tuple[str, str | None]:
    """Validate creation inputs against canonical text and highlight/note invariants.

    Returns ``(selected_text, normalized_body)``.
    """
    selected_text = extract_utf16_slice(paragraph_text, start_offset, end_offset)
    if not selected_text.strip():
        raise AnnotationValidationError("Selected passage cannot consist solely of whitespace.")

    if kind == "highlight":
        if body is not None:
            raise AnnotationValidationError("Highlights cannot include a note body.")
        return selected_text, None

    if kind == "note":
        return selected_text, validate_annotation_body(body)

    raise AnnotationValidationError("Annotation kind must be 'highlight' or 'note'.")


def can_edit_annotation(user: AuthenticatedUser, owner_user_id: UUID) -> bool:
    """Only the active owner may edit or promote their own annotation."""
    return user.status == "active" and user.id == owner_user_id


def can_delete_annotation(user: AuthenticatedUser, owner_user_id: UUID) -> bool:
    """The active owner or an active ADMIN may soft-delete an annotation."""
    if user.status != "active":
        return False
    return user.id == owner_user_id or is_admin_user(user)
