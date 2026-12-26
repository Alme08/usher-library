"""Unit tests for curated literary demo seed fixtures and UTF-16 offset resolution."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from app.domain.annotations import extract_utf16_slice, validate_annotation_body
from app.domain.book_content import BookMetadata, build_canonical_book
from app.domain.comments import validate_comment_body
from app.domain.demo_seed import (
    DEMO_ANNOTATIONS,
    DEMO_BOOK_SLUG,
    DEMO_COMMENTS,
    DEMO_READERS,
    DEMO_SUBJECT_PREFIX,
    find_quote_utf16_offsets,
)
from app.domain.reader_profile import (
    CANONICAL_STYLE_SEEDS,
    validate_display_name,
    validate_username,
)

_BACKEND_ROOT = Path(__file__).resolve().parents[1]


def _resolve_content_dir() -> Path | None:
    configured = os.environ.get("CONTENT_DIR")
    candidates = [
        Path(configured) / DEMO_BOOK_SLUG if configured else None,
        _BACKEND_ROOT / "content" / DEMO_BOOK_SLUG,
        _BACKEND_ROOT.parent / "content" / DEMO_BOOK_SLUG,
    ]
    for candidate in candidates:
        if candidate is not None and candidate.is_dir():
            return candidate
    return None


def _load_canonical_paragraphs() -> dict[int, str]:
    content_dir = _resolve_content_dir()
    if content_dir is None:
        pytest.skip("canonical content directory not mounted in this test environment")
    raw_meta = json.loads((content_dir / "book.json").read_text(encoding="utf-8"))
    metadata = BookMetadata(
        slug=raw_meta["slug"],
        title=raw_meta["title"],
        author=raw_meta["author"],
        source_name=raw_meta["source_name"],
        source_url=raw_meta["source_url"],
        license=raw_meta["license"],
    )
    source_text = (content_dir / "source.txt").read_text(encoding="utf-8")
    book = build_canonical_book(metadata, source_text)
    return {p.position: p.text for p in book.chapters[0].paragraphs}


def test_demo_readers_use_synthetic_subjects_and_valid_canonical_styles() -> None:
    valid_fonts = {s.slug for s in CANONICAL_STYLE_SEEDS["handwriting_fonts"]}
    valid_inks = {s.slug for s in CANONICAL_STYLE_SEEDS["ink_styles"]}
    valid_papers = {s.slug for s in CANONICAL_STYLE_SEEDS["paper_textures"]}

    assert len(DEMO_READERS) == 4
    seen_usernames: set[str] = set()
    seen_fonts: set[str] = set()
    seen_inks: set[str] = set()

    for reader in DEMO_READERS:
        assert reader.keycloak_subject.startswith(DEMO_SUBJECT_PREFIX)
        assert validate_username(reader.username) == reader.username
        assert validate_display_name(reader.display_name) == reader.display_name
        assert reader.handwriting_slug in valid_fonts
        assert reader.ink_slug in valid_inks
        assert reader.paper_slug in valid_papers
        seen_usernames.add(reader.username)
        seen_fonts.add(reader.handwriting_slug)
        seen_inks.add(reader.ink_slug)

    assert len(seen_usernames) == len(DEMO_READERS)
    assert len(seen_fonts) == 4
    assert len(seen_inks) == 4


def test_find_quote_utf16_offsets_handles_unicode_and_missing_quotes() -> None:
    sample = "I know not how it was—but, with the first glimpse."
    start, end = find_quote_utf16_offsets(sample, "was—but")
    assert extract_utf16_slice(sample, start, end) == "was—but"

    with pytest.raises(ValueError, match="not found"):
        find_quote_utf16_offsets(sample, "nonexistent passage")


def test_all_demo_annotations_and_comments_match_canonical_text_and_create_overlaps() -> None:
    paragraphs = _load_canonical_paragraphs()
    reader_usernames = {r.username for r in DEMO_READERS}
    annotation_keys = {a.key for a in DEMO_ANNOTATIONS}

    assert len(DEMO_ANNOTATIONS) >= 14
    assert len(annotation_keys) == len(DEMO_ANNOTATIONS)

    opening_ranges: list[tuple[str, int, int]] = []
    for ann in DEMO_ANNOTATIONS:
        assert ann.reader_username in reader_usernames
        assert ann.paragraph_position in paragraphs
        text = paragraphs[ann.paragraph_position]
        start, end = find_quote_utf16_offsets(text, ann.quote)
        assert extract_utf16_slice(text, start, end) == ann.quote

        if ann.kind == "note":
            assert ann.body is not None
            validate_annotation_body(ann.body)
        else:
            assert ann.body is None

        if ann.paragraph_position == 2:
            opening_ranges.append((ann.reader_username, start, end))

    # Ensure multiple distinct readers annotate and overlap on the opening paragraph
    # so Page Wear and collective density level >= 2 appear immediately on Page 1-2.
    opening_readers = {username for username, _, _ in opening_ranges}
    assert len(opening_readers) >= 4
    has_cross_reader_overlap = any(
        u1 != u2 and s1 < e2 and s2 < e1
        for i, (u1, s1, e1) in enumerate(opening_ranges)
        for u2, s2, e2 in opening_ranges[i + 1 :]
    )
    assert has_cross_reader_overlap

    assert len(DEMO_COMMENTS) >= 8
    for comment in DEMO_COMMENTS:
        assert comment.annotation_key in annotation_keys
        assert comment.reader_username in reader_usernames
        validate_comment_body(comment.body)


def test_cli_module_imports_and_registers_seed_demo() -> None:
    from app.cli import __main__ as cli_main

    with pytest.raises(SystemExit) as exc_info:
        cli_main.main(["seed-demo", "--help"])
    assert exc_info.value.code == 0
