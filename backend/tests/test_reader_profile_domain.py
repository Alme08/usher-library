"""Unit tests for pure reader profile validation and canonical style catalog."""

from __future__ import annotations

import pytest

from app.domain.reader_profile import (
    DEFAULT_HANDWRITING_FONTS,
    DEFAULT_HANDWRITING_SLUG,
    DEFAULT_INK_STYLE_SLUG,
    DEFAULT_INK_STYLES,
    DEFAULT_PAPER_TEXTURE_SLUG,
    DEFAULT_PAPER_TEXTURES,
    RESERVED_USERNAMES,
    ProfileValidationError,
    validate_display_name,
    validate_username,
)


class TestStyleCatalogDefinition:
    def test_catalog_contains_expected_unique_stable_slugs_and_defaults(self) -> None:
        font_slugs = [s.slug for s in DEFAULT_HANDWRITING_FONTS]
        ink_slugs = [s.slug for s in DEFAULT_INK_STYLES]
        paper_slugs = [s.slug for s in DEFAULT_PAPER_TEXTURES]

        assert font_slugs == [
            "editorial-italic",
            "copperplate-hand",
            "quill-script",
            "clerk-hand",
        ]
        assert ink_slugs == [
            "iron-gall",
            "oxblood",
            "prussian-blue",
            "slate-graphite",
            "forest-gall",
        ]
        assert paper_slugs == [
            "warm-rag",
            "aged-parchment",
            "linen-laid",
            "dusky-vellum",
        ]

        assert DEFAULT_HANDWRITING_SLUG in font_slugs
        assert DEFAULT_INK_STYLE_SLUG in ink_slugs
        assert DEFAULT_PAPER_TEXTURE_SLUG in paper_slugs

        for group in (DEFAULT_HANDWRITING_FONTS, DEFAULT_INK_STYLES, DEFAULT_PAPER_TEXTURES):
            assert len({item.slug for item in group}) == len(group)
            for item in group:
                assert item.display_name.strip() == item.display_name
                assert len(item.display_name) >= 3
                assert item.asset_path.startswith("/")
                assert item.is_active is True


class TestUsernameValidation:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("roderick", "roderick"),
            ("  Madeline_Usher  ", "madeline_usher"),
            ("poe-1839", "poe-1839"),
            ("abc", "abc"),
            ("a" * 32, "a" * 32),
        ],
    )
    def test_accepts_and_normalizes_valid_usernames(self, raw: str, expected: str) -> None:
        assert validate_username(raw) == expected

    @pytest.mark.parametrize(
        "raw",
        [
            "",
            "   ",
            "ab",
            "a" * 33,
            "-leading-dash",
            "_leading_underscore",
            "has space",
            "has.dot",
            "has@symbol",
            "café",
            "bad\nname",
            "<b>tag</b>",
        ],
    )
    def test_rejects_malformed_usernames(self, raw: str) -> None:
        with pytest.raises(ProfileValidationError):
            validate_username(raw)

    @pytest.mark.parametrize("reserved", sorted(RESERVED_USERNAMES))
    def test_rejects_reserved_system_usernames_case_insensitively(self, reserved: str) -> None:
        with pytest.raises(ProfileValidationError):
            validate_username(reserved)
        with pytest.raises(ProfileValidationError):
            validate_username(reserved.upper())


class TestDisplayNameValidation:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("Roderick Usher", "Roderick Usher"),
            ("  Edgar Allan Poe  ", "Edgar Allan Poe"),
            ("M. de Béranger", "M. de Béranger"),
            ("J.", "J."),
            ("A" * 80, "A" * 80),
        ],
    )
    def test_accepts_and_trims_valid_display_names(self, raw: str, expected: str) -> None:
        assert validate_display_name(raw) == expected

    @pytest.mark.parametrize(
        "raw",
        [
            "",
            "   ",
            "!!!",
            "---",
            "A" * 81,
            "Line\nBreak",
            "Tab\tName",
            "Null\x00Byte",
            "<script>alert(1)</script>",
            "Roderick <b>Usher</b>",
            "Name > other",
        ],
    )
    def test_rejects_empty_control_punctuation_only_or_html_display_names(self, raw: str) -> None:
        with pytest.raises(ProfileValidationError):
            validate_display_name(raw)
