"""Offline unit tests for canonical book content normalization and ingestion decisions."""

from __future__ import annotations

import ast
import hashlib
import json
import unicodedata
from pathlib import Path

import pytest

from app.domain.book_content import (
    BookContentError,
    BookMetadata,
    build_canonical_book,
    compute_content_hash,
    compute_text_hash,
    decide_ingestion_action,
    parse_book_metadata,
)

_BACKEND_ROOT = Path(__file__).resolve().parents[1]
_USHER_CONTENT_DIR = (
    _BACKEND_ROOT / "content" / "the-fall-of-the-house-of-usher"
    if (_BACKEND_ROOT / "content").is_dir()
    else _BACKEND_ROOT.parent / "content" / "the-fall-of-the-house-of-usher"
)


def _sample_metadata() -> BookMetadata:
    return BookMetadata(
        slug="the-fall-of-the-house-of-usher",
        title="The Fall of the House of Usher",
        author="Edgar Allan Poe",
        source_name="Project Gutenberg",
        source_url="https://www.gutenberg.org/ebooks/932",
        license="Public Domain in the USA",
    )


def _wrap_gutenberg(body: str) -> str:
    return (
        "The Project Gutenberg eBook header\r\n"
        "*** START OF THE PROJECT GUTENBERG EBOOK SAMPLE ***\r\n"
        "\r\n"
        f"{body}\r\n"
        "\r\n"
        "*** END OF THE PROJECT GUTENBERG EBOOK SAMPLE ***\r\n"
        "Project Gutenberg license footer\r\n"
    )


class TestMetadataParsing:
    def test_valid_metadata_parses_cleanly(self) -> None:
        raw = {
            "slug": "the-fall-of-the-house-of-usher",
            "title": "The Fall of the House of Usher",
            "author": "Edgar Allan Poe",
            "source_name": "Project Gutenberg",
            "source_url": "https://www.gutenberg.org/ebooks/932",
            "license": "Public Domain",
        }
        meta = parse_book_metadata(raw)
        assert meta.slug == "the-fall-of-the-house-of-usher"
        assert meta.title == "The Fall of the House of Usher"

    @pytest.mark.parametrize(
        "missing_field",
        ["slug", "title", "author", "source_name", "source_url", "license"],
    )
    def test_missing_required_field_raises(self, missing_field: str) -> None:
        raw = {
            "slug": "usher",
            "title": "Usher",
            "author": "Poe",
            "source_name": "Project Gutenberg",
            "source_url": "https://www.gutenberg.org/ebooks/932",
            "license": "Public Domain",
        }
        del raw[missing_field]
        with pytest.raises(BookContentError, match=missing_field):
            parse_book_metadata(raw)

    @pytest.mark.parametrize("bad_slug", ["", "   ", "UpperCase", "has space", "bad/slug"])
    def test_invalid_slug_raises(self, bad_slug: str) -> None:
        raw = {
            "slug": bad_slug,
            "title": "Usher",
            "author": "Poe",
            "source_name": "Project Gutenberg",
            "source_url": "https://www.gutenberg.org/ebooks/932",
            "license": "Public Domain",
        }
        with pytest.raises(BookContentError, match="slug"):
            parse_book_metadata(raw)


class TestGutenbergNormalization:
    def test_strips_boilerplate_and_leading_title(self) -> None:
        source = _wrap_gutenberg(
            "The Fall of the House of Usher\r\n\r\n"
            "First line of prose\r\nsecond line of prose.\r\n\r\n"
            "Second paragraph here."
        )
        book = build_canonical_book(_sample_metadata(), source)

        assert len(book.chapters) == 1
        chapter = book.chapters[0]
        assert chapter.chapter_number == 1
        assert chapter.position == 1
        assert chapter.title == "The Fall of the House of Usher"
        assert [p.position for p in chapter.paragraphs] == [1, 2]
        assert chapter.paragraphs[0].text == "First line of prose second line of prose."
        assert chapter.paragraphs[1].text == "Second paragraph here."

    def test_preserves_verse_line_breaks_and_merges_roman_stanza_headers(self) -> None:
        source = _wrap_gutenberg(
            "  Son coeur est un luth suspendu;\r\n"
            "  Sitot qu'on le touche il resonne.\r\n"
            "    DE BERANGER.\r\n\r\n"
            "Prose paragraph introducing the poem:\r\n\r\n"
            "          I.\r\n\r\n"
            "     In the greenest of our valleys,\r\n"
            "       By good angels tenanted,\r\n"
            "     Once a fair and stately palace--\r\n"
            "       Radiant palace--reared its head."
        )
        book = build_canonical_book(_sample_metadata(), source)
        paragraphs = book.chapters[0].paragraphs

        assert len(paragraphs) == 3
        assert paragraphs[0].text == (
            "Son coeur est un luth suspendu;\n"
            "Sitot qu'on le touche il resonne.\n"
            "DE BERANGER."
        )
        assert paragraphs[1].text == "Prose paragraph introducing the poem:"
        assert paragraphs[2].text == (
            "I.\n"
            "In the greenest of our valleys,\n"
            "By good angels tenanted,\n"
            "Once a fair and stately palace—\n"
            "Radiant palace—reared its head."
        )

    def test_cleans_gutenberg_italics_dashes_spaces_and_unicode_nfc(self) -> None:
        decomposed = unicodedata.normalize("NFD", "Be\u0301ranger")
        source = _wrap_gutenberg(
            f"He read _Mad Trist_  with  {decomposed}--and paused--for _a moment_."
        )
        book = build_canonical_book(_sample_metadata(), source)
        text = book.chapters[0].paragraphs[0].text

        assert text == "He read Mad Trist with Béranger—and paused—for a moment."
        assert unicodedata.is_normalized("NFC", text)
        assert "--" not in text
        assert "_" not in text

    def test_missing_start_marker_raises(self) -> None:
        with pytest.raises(BookContentError, match="START"):
            build_canonical_book(
                _sample_metadata(),
                "No start marker\n*** END OF THE PROJECT GUTENBERG EBOOK X ***",
            )

    def test_missing_end_marker_raises(self) -> None:
        with pytest.raises(BookContentError, match="END"):
            build_canonical_book(
                _sample_metadata(),
                "*** START OF THE PROJECT GUTENBERG EBOOK X ***\nNo end marker",
            )

    def test_empty_body_raises(self) -> None:
        with pytest.raises(BookContentError, match="empty"):
            build_canonical_book(_sample_metadata(), _wrap_gutenberg("   \r\n\r\n   "))


class TestHashingDeterminism:
    def test_text_hash_is_sha256_of_utf8_text(self) -> None:
        sample = "During the whole of a dull, dark, and soundless day."
        expected = hashlib.sha256(sample.encode("utf-8")).hexdigest()
        assert compute_text_hash(sample) == expected
        assert len(expected) == 64

    def test_content_hash_is_deterministic_and_sensitive_to_single_char_change(self) -> None:
        source_a = _wrap_gutenberg("Paragraph one.\r\n\r\nParagraph two.")
        source_b = _wrap_gutenberg("Paragraph one.\n\nParagraph two.")
        source_c = _wrap_gutenberg("Paragraph one.\n\nParagraph two!")

        book_a = build_canonical_book(_sample_metadata(), source_a)
        book_b = build_canonical_book(_sample_metadata(), source_b)
        book_c = build_canonical_book(_sample_metadata(), source_c)

        assert book_a.content_hash == book_b.content_hash
        assert book_a.content_hash != book_c.content_hash
        assert len(book_a.content_hash) == 64
        assert book_a.content_hash == compute_content_hash(book_a.chapters)


class TestIngestionDecisionGuard:
    def test_no_published_version_publishes_initial(self) -> None:
        assert decide_ingestion_action(None, "a" * 64, allow_new_version=False) == "publish_initial"
        assert decide_ingestion_action(None, "a" * 64, allow_new_version=True) == "publish_initial"

    def test_matching_hash_always_skips(self) -> None:
        h = "b" * 64
        assert decide_ingestion_action(h, h, allow_new_version=False) == "skip"
        assert decide_ingestion_action(h, h, allow_new_version=True) == "skip"

    def test_different_hash_aborts_by_default(self) -> None:
        assert decide_ingestion_action("a" * 64, "b" * 64, allow_new_version=False) == "abort_drift"

    def test_different_hash_publishes_new_version_when_explicitly_allowed(self) -> None:
        assert (
            decide_ingestion_action("a" * 64, "b" * 64, allow_new_version=True)
            == "publish_new_version"
        )


class TestRealUsherContent:
    def test_real_gutenberg_source_normalizes_cleanly(self) -> None:
        if not _USHER_CONTENT_DIR.is_dir():
            pytest.skip("Repository content directory not present in this test environment")

        raw_meta = json.loads((_USHER_CONTENT_DIR / "book.json").read_text("utf-8"))
        meta = parse_book_metadata(raw_meta)
        source = (_USHER_CONTENT_DIR / "source.txt").read_text("utf-8-sig")

        book = build_canonical_book(meta, source)

        assert book.metadata.slug == "the-fall-of-the-house-of-usher"
        assert len(book.chapters) == 1
        chapter = book.chapters[0]
        assert chapter.chapter_number == 1
        assert chapter.position == 1
        assert chapter.title == "The Fall of the House of Usher"

        paragraphs = chapter.paragraphs
        assert len(paragraphs) == 51
        assert [p.position for p in paragraphs] == list(range(1, 52))

        # Epigraph starts the story with preserved verse line breaks.
        assert paragraphs[0].text.startswith("Son coeur est un luth suspendu;\n")
        assert paragraphs[0].text.endswith("DE BERANGER.")

        # Opening narrative sentence.
        assert paragraphs[1].text.startswith(
            "During the whole of a dull, dark, and soundless day in the autumn of the year"
        )

        # All six stanzas of "The Haunted Palace" preserve internal verse breaks.
        stanza_prefixes = ("I.\n", "II.\n", "III.\n", "IV.\n", "V.\n", "VI.\n")
        stanzas = [p for p in paragraphs if p.text.startswith(stanza_prefixes)]
        assert len(stanzas) == 6
        for stanza in stanzas:
            assert stanza.text.count("\n") == 8

        # Final paragraph preserves Poe's original footnote right after the ending.
        assert paragraphs[-2].text.startswith(
            "From that chamber, and from that mansion, I fled aghast."
        )
        assert paragraphs[-1].text.startswith("* Watson, Dr Percival, Spallanzani")

        # Global plain-text 1:1 invariants.
        for p in paragraphs:
            assert p.text == p.text.strip()
            assert p.text
            assert "--" not in p.text
            assert "\r" not in p.text
            assert len(p.text_hash) == 64
            assert p.text_hash == compute_text_hash(p.text)


class TestDomainIsolation:
    def test_domain_module_has_no_framework_or_infra_imports(self) -> None:
        domain_file = Path(__file__).resolve().parents[1] / "app" / "domain" / "book_content.py"
        tree = ast.parse(domain_file.read_text("utf-8"))
        forbidden = {"fastapi", "starlette", "pydantic", "sqlalchemy", "asyncpg", "redis"}
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported.add(alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
        assert imported.isdisjoint(forbidden)
