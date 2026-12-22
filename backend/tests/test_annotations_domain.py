"""Unit tests for pure annotation UTF-16 range validation, body rules, and ownership."""

from __future__ import annotations

from uuid import uuid4

import pytest

from app.domain.annotations import (
    MAX_NOTE_BODY_LENGTH,
    AnnotationValidationError,
    can_delete_annotation,
    can_edit_annotation,
    extract_utf16_slice,
    utf16_length,
    validate_annotation_body,
    validate_annotation_creation,
    validate_utf16_range,
)
from app.domain.auth import AuthenticatedUser


class TestUtf16Helpers:
    def test_ascii_and_bmp_utf16_length_and_slicing(self) -> None:
        text = "During the whole of a dull, dark, and soundless day"
        assert utf16_length(text) == len(text)
        assert extract_utf16_slice(text, 0, 6) == "During"
        assert extract_utf16_slice(text, 22, 26) == "dull"

    def test_astral_character_counts_as_two_utf16_code_units_and_rejects_surrogate_split(
        self,
    ) -> None:
        # "😀" (U+1F600) takes 2 UTF-16 code units: indices [2, 4).
        text = "Hi😀!"
        assert utf16_length(text) == 5
        assert extract_utf16_slice(text, 0, 2) == "Hi"
        assert extract_utf16_slice(text, 2, 4) == "😀"
        assert extract_utf16_slice(text, 2, 5) == "😀!"
        assert extract_utf16_slice(text, 4, 5) == "!"

        # Splitting in the middle of the surrogate pair (index 3) must fail.
        with pytest.raises(AnnotationValidationError):
            validate_utf16_range(text, 0, 3)
        with pytest.raises(AnnotationValidationError):
            validate_utf16_range(text, 3, 5)

    @pytest.mark.parametrize(
        ("start", "end"),
        [
            (-1, 2),
            (0, 0),
            (4, 4),
            (5, 3),
            (0, 100),
            (10, 11),
        ],
    )
    def test_rejects_out_of_bounds_empty_or_reversed_ranges(self, start: int, end: int) -> None:
        text = "House"
        with pytest.raises(AnnotationValidationError):
            validate_utf16_range(text, start, end)


class TestAnnotationBodyAndKindInvariants:
    def test_highlight_requires_null_body_and_extracts_selected_text(self) -> None:
        selected, body = validate_annotation_creation(
            paragraph_text="Upon the vacant eye-like windows.",
            start_offset=9,
            end_offset=32,
            kind="highlight",
            body=None,
        )
        assert selected == "vacant eye-like windows"
        assert body is None

    def test_highlight_with_body_rejected(self) -> None:
        with pytest.raises(AnnotationValidationError):
            validate_annotation_creation(
                paragraph_text="Upon the vacant eye-like windows.",
                start_offset=0,
                end_offset=4,
                kind="highlight",
                body="Not allowed on highlight",
            )

    def test_note_requires_non_empty_plain_text_body_and_trims_edges(self) -> None:
        selected, body = validate_annotation_creation(
            paragraph_text="Upon the vacant eye-like windows.",
            start_offset=9,
            end_offset=15,
            kind="note",
            body="  A recurring gothic motif.\nSecond line preserved.  ",
        )
        assert selected == "vacant"
        assert body == "A recurring gothic motif.\nSecond line preserved."

    @pytest.mark.parametrize(
        "bad_body",
        [
            None,
            "",
            "   \n  ",
            "x" * (MAX_NOTE_BODY_LENGTH + 1),
            "<script>alert(1)</script>",
            "Note with <b>bold</b>",
            "Control\x00char",
            "Bell\x07char",
        ],
    )
    def test_rejects_invalid_note_bodies(self, bad_body: str | None) -> None:
        with pytest.raises(AnnotationValidationError):
            validate_annotation_body(bad_body)

    def test_accepts_max_length_note_body(self) -> None:
        body = "a" * MAX_NOTE_BODY_LENGTH
        assert validate_annotation_body(body) == body


class TestAnnotationOwnershipRules:
    def test_only_owner_can_edit_while_owner_or_admin_can_delete(self) -> None:
        owner_id = uuid4()
        other_id = uuid4()
        admin_id = uuid4()

        owner = AuthenticatedUser(
            id=owner_id,
            username="roderick",
            display_name="Roderick",
            role="READER",
            status="active",
        )
        other = AuthenticatedUser(
            id=other_id,
            username="madeline",
            display_name="Madeline",
            role="READER",
            status="active",
        )
        admin = AuthenticatedUser(
            id=admin_id,
            username="archivist",
            display_name="Archivist",
            role="ADMIN",
            status="active",
        )

        assert can_edit_annotation(owner, owner_id) is True
        assert can_edit_annotation(other, owner_id) is False
        assert can_edit_annotation(admin, owner_id) is False

        assert can_delete_annotation(owner, owner_id) is True
        assert can_delete_annotation(other, owner_id) is False
        assert can_delete_annotation(admin, owner_id) is True
