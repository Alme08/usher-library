"""Unit tests for pure comment validation, flat visibility projection, and ownership."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from app.domain.auth import AuthenticatedUser
from app.domain.comments import (
    MAX_COMMENT_BODY_LENGTH,
    CommentAuthor,
    CommentValidationError,
    RawCommentRow,
    can_delete_comment,
    can_edit_comment,
    project_visible_comments,
    validate_comment_body,
)


def _author(username: str = "roderick") -> CommentAuthor:
    return CommentAuthor(username=username, display_name=username.title(), ink_style=None)


def _raw_row(
    *,
    annotation_id: UUID,
    parent_comment_id: UUID | None = None,
    body: str = "A thoughtful comment.",
    moderation_status: str = "visible",
    deleted: bool = False,
    author_active: bool = True,
    username: str = "roderick",
    minutes_offset: int = 0,
) -> RawCommentRow:
    ts = datetime(2026, 12, 22, 10, 0, tzinfo=UTC) + timedelta(minutes=minutes_offset)
    return RawCommentRow(
        id=uuid4(),
        annotation_id=annotation_id,
        parent_comment_id=parent_comment_id,
        body=body,
        moderation_status=moderation_status,  # type: ignore[arg-type]
        created_at=ts,
        updated_at=ts,
        deleted_at=ts if deleted else None,
        author_active=author_active,
        author=_author(username),
    )


class TestCommentBodyValidation:
    def test_accepts_plain_text_with_newlines_and_trims_outer_whitespace(self) -> None:
        cleaned = validate_comment_body("  First line.\r\nSecond line.  ")
        assert cleaned == "First line.\nSecond line."
        assert validate_comment_body("x" * MAX_COMMENT_BODY_LENGTH) == "x" * MAX_COMMENT_BODY_LENGTH

    @pytest.mark.parametrize(
        "bad",
        [
            "",
            "   \n\t  ",
            "a" * (MAX_COMMENT_BODY_LENGTH + 1),
            "<script>alert(1)</script>",
            "Hello <b>world</b>",
            "Null\x00byte",
            "Escape\x1bchar",
        ],
    )
    def test_rejects_invalid_html_empty_oversized_or_control_bodies(self, bad: str) -> None:
        with pytest.raises(CommentValidationError):
            validate_comment_body(bad)


class TestFlatCommentProjection:
    def test_projects_visible_top_level_comments_in_ascending_chronological_order(self) -> None:
        ann_id = uuid4()
        first = _raw_row(annotation_id=ann_id, body="First comment", minutes_offset=1)
        second = _raw_row(annotation_id=ann_id, body="Second comment", minutes_offset=5)
        nested = _raw_row(
            annotation_id=ann_id,
            parent_comment_id=first.id,
            body="Legacy nested row",
            minutes_offset=2,
        )

        visible = project_visible_comments([second, nested, first])
        assert [c.id for c in visible] == [first.id, second.id]
        assert [c.body for c in visible] == ["First comment", "Second comment"]

    def test_omits_deleted_hidden_or_suspended_author_comments(self) -> None:
        ann_id = uuid4()
        visible_comment = _raw_row(annotation_id=ann_id, body="Visible", minutes_offset=0)
        deleted_comment = _raw_row(annotation_id=ann_id, deleted=True, minutes_offset=1)
        hidden_comment = _raw_row(
            annotation_id=ann_id, moderation_status="hidden", minutes_offset=2
        )
        suspended_comment = _raw_row(annotation_id=ann_id, author_active=False, minutes_offset=3)

        visible = project_visible_comments(
            [deleted_comment, hidden_comment, suspended_comment, visible_comment]
        )
        assert [c.id for c in visible] == [visible_comment.id]


class TestCommentOwnershipRules:
    def test_only_owner_can_edit_while_owner_or_admin_can_delete(self) -> None:
        owner_id = uuid4()
        owner = AuthenticatedUser(
            id=owner_id,
            username="roderick",
            display_name="Roderick",
            role="READER",
            status="active",
        )
        other = AuthenticatedUser(
            id=uuid4(),
            username="madeline",
            display_name="Madeline",
            role="READER",
            status="active",
        )
        admin = AuthenticatedUser(
            id=uuid4(),
            username="archivist",
            display_name="Archivist",
            role="ADMIN",
            status="active",
        )

        assert can_edit_comment(owner, owner_id) is True
        assert can_edit_comment(other, owner_id) is False
        assert can_edit_comment(admin, owner_id) is False

        assert can_delete_comment(owner, owner_id) is True
        assert can_delete_comment(other, owner_id) is False
        assert can_delete_comment(admin, owner_id) is True
