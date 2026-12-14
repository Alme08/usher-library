"""Pure domain models, Gutenberg normalization, hashing, and ingestion guards.

Everything in this module uses only the Python standard library so canonical
text rules, SHA-256 integrity digests, and ingestion state transitions remain
independently testable without FastAPI, SQLAlchemy, PostgreSQL, or Redis.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal
from uuid import UUID

IngestionAction = Literal[
    "publish_initial",
    "skip",
    "abort_drift",
    "publish_new_version",
]

_SLUG_RE: Final[re.Pattern[str]] = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_GUTENBERG_START_RE: Final[re.Pattern[str]] = re.compile(
    r"^\*\*\* START OF THE PROJECT GUTENBERG EBOOK .+? \*\*\*$",
    re.MULTILINE,
)
_GUTENBERG_END_RE: Final[re.Pattern[str]] = re.compile(
    r"^\*\*\* END OF THE PROJECT GUTENBERG EBOOK .+? \*\*\*$",
    re.MULTILINE,
)
_ITALIC_UNDERSCORE_RE: Final[re.Pattern[str]] = re.compile(r"(?<!\w)_([^_\n]+)_(?!\w)")
_HORIZONTAL_SPACE_RE: Final[re.Pattern[str]] = re.compile(r"[ \t]+")
_ROMAN_STANZA_HEADER_RE: Final[re.Pattern[str]] = re.compile(r"^[IVXLCDM]+\.$")

_REQUIRED_METADATA_FIELDS: Final[tuple[str, ...]] = (
    "slug",
    "title",
    "author",
    "source_name",
    "source_url",
    "license",
)


class BookContentError(ValueError):
    """Raised when source book metadata or literary text violates domain rules."""


@dataclass(frozen=True)
class BookMetadata:
    """Canonical bibliographic metadata for a literary work."""

    slug: str
    title: str
    author: str
    source_name: str
    source_url: str
    license: str


@dataclass(frozen=True)
class CanonicalParagraph:
    """Normalized plain-text paragraph ready for immutable persistence."""

    position: int
    text: str
    text_hash: str


@dataclass(frozen=True)
class CanonicalChapter:
    """Ordered chapter belonging to a canonical book version."""

    chapter_number: int
    position: int
    title: str
    paragraphs: tuple[CanonicalParagraph, ...]


@dataclass(frozen=True)
class CanonicalBook:
    """Complete normalized representation of a book ready to publish."""

    metadata: BookMetadata
    chapters: tuple[CanonicalChapter, ...]
    content_hash: str


@dataclass(frozen=True)
class PublishedVersionSummary:
    """Public summary of an active published book version."""

    id: UUID
    version_number: int
    content_hash: str
    published_at: datetime


@dataclass(frozen=True)
class PublishedBookSummary:
    """Catalog entry for a book with an active published version."""

    id: UUID
    slug: str
    title: str
    author: str
    source_name: str
    source_url: str
    license: str
    active_version: PublishedVersionSummary


@dataclass(frozen=True)
class PublishedChapterSummary:
    """Chapter index entry exposed inside a published book detail response."""

    id: UUID
    chapter_number: int
    title: str
    position: int
    paragraph_count: int


@dataclass(frozen=True)
class PublishedBookDetail:
    """Published book metadata alongside its ordered chapter index."""

    book: PublishedBookSummary
    chapters: tuple[PublishedChapterSummary, ...]


@dataclass(frozen=True)
class PublishedParagraph:
    """Persisted paragraph returned by the public chapter reading endpoint."""

    id: UUID
    position: int
    text: str


@dataclass(frozen=True)
class PublishedChapterDetail:
    """Persisted chapter with its ordered canonical paragraphs."""

    book_slug: str
    book_version_id: UUID
    content_hash: str
    id: UUID
    chapter_number: int
    title: str
    position: int
    paragraphs: tuple[PublishedParagraph, ...]


def parse_book_metadata(raw: Mapping[str, object]) -> BookMetadata:
    """Validate and construct a ``BookMetadata`` from a parsed manifest mapping."""
    values: dict[str, str] = {}
    for field in _REQUIRED_METADATA_FIELDS:
        raw_val = raw.get(field)
        if not isinstance(raw_val, str) or not raw_val.strip():
            raise BookContentError(f"missing or empty required metadata field: {field}")
        values[field] = unicodedata.normalize("NFC", raw_val.strip())

    if not _SLUG_RE.match(values["slug"]):
        raise BookContentError(
            f"invalid book slug '{values['slug']}': must be lowercase kebab-case"
        )

    return BookMetadata(
        slug=values["slug"],
        title=values["title"],
        author=values["author"],
        source_name=values["source_name"],
        source_url=values["source_url"],
        license=values["license"],
    )


def compute_text_hash(text: str) -> str:
    """Return the lowercase SHA-256 hex digest of UTF-8 encoded text."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def compute_content_hash(chapters: Sequence[CanonicalChapter]) -> str:
    """Compute a deterministic SHA-256 digest over all chapters and paragraphs."""
    payload = [
        {
            "chapter_number": chapter.chapter_number,
            "position": chapter.position,
            "title": chapter.title,
            "paragraphs": [
                {"position": paragraph.position, "text_hash": paragraph.text_hash}
                for paragraph in chapter.paragraphs
            ],
        }
        for chapter in chapters
    ]
    serialized = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def compute_catalog_etag(books: Sequence[PublishedBookSummary]) -> str:
    """Derive a stable strong ETag from the active versions of all published books."""
    payload = [
        {
            "slug": book.slug,
            "version_id": str(book.active_version.id),
            "content_hash": book.active_version.content_hash,
        }
        for book in books
    ]
    serialized = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return format_etag(hashlib.sha256(serialized.encode("utf-8")).hexdigest())


def format_etag(digest: str) -> str:
    """Wrap a canonical hex digest as an HTTP strong ETag."""
    return f'"{digest}"'


def _clean_inline_text(value: str) -> str:
    """Normalize plain text so stored characters match visible text 1:1 for UTF-16 offsets."""
    normalized = unicodedata.normalize("NFC", value)
    normalized = _ITALIC_UNDERSCORE_RE.sub(r"\1", normalized)
    normalized = normalized.replace("--", "\u2014")
    normalized = _HORIZONTAL_SPACE_RE.sub(" ", normalized)
    return normalized.strip()


def _is_indented_verse_block(lines: Sequence[str]) -> bool:
    """Return True when every non-empty line in a Gutenberg block is indented."""
    non_empty = [line for line in lines if line.strip()]
    return bool(non_empty) and all(line[0] in (" ", "\t") for line in non_empty)


def _is_roman_stanza_header(lines: Sequence[str]) -> bool:
    """Return True for a standalone indented Roman numeral header (e.g. ``I.``)."""
    non_empty = [line for line in lines if line.strip()]
    if len(non_empty) != 1:
        return False
    line = non_empty[0]
    return line[0] in (" ", "\t") and bool(_ROMAN_STANZA_HEADER_RE.match(line.strip()))


def extract_gutenberg_body(raw_text: str) -> str:
    """Extract the literary body between Project Gutenberg START and END markers."""
    text = raw_text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")

    start_match = _GUTENBERG_START_RE.search(text)
    if start_match is None:
        raise BookContentError("missing Project Gutenberg START marker")

    end_match = _GUTENBERG_END_RE.search(text, pos=start_match.end())
    if end_match is None:
        raise BookContentError("missing Project Gutenberg END marker")

    body = text[start_match.end() : end_match.start()].strip("\n")
    if not body.strip():
        raise BookContentError("extracted Project Gutenberg body is empty")
    return body


def build_canonical_book(metadata: BookMetadata, raw_source_text: str) -> CanonicalBook:
    """Normalize Project Gutenberg plain text into a single-chapter canonical book."""
    body = extract_gutenberg_body(raw_source_text)
    raw_blocks = [
        block.split("\n")
        for block in re.split(r"\n[ \t]*\n+", body)
        if block.strip()
    ]

    # Strip a redundant leading title block when it duplicates the book's canonical title.
    if raw_blocks and _clean_inline_text(" ".join(raw_blocks[0])).casefold() == (
        metadata.title.casefold()
    ):
        raw_blocks = raw_blocks[1:]

    # Attach standalone stanza numerals (I.–VI.) to the verse stanza that follows them
    # so each stanza forms a single self-contained canonical paragraph.
    merged_blocks: list[list[str]] = []
    idx = 0
    while idx < len(raw_blocks):
        current = raw_blocks[idx]
        if (
            _is_roman_stanza_header(current)
            and idx + 1 < len(raw_blocks)
            and _is_indented_verse_block(raw_blocks[idx + 1])
        ):
            merged_blocks.append([*current, *raw_blocks[idx + 1]])
            idx += 2
            continue
        merged_blocks.append(current)
        idx += 1

    paragraphs: list[CanonicalParagraph] = []
    for block_lines in merged_blocks:
        if _is_indented_verse_block(block_lines):
            cleaned_lines = [_clean_inline_text(line) for line in block_lines if line.strip()]
            text = "\n".join(line for line in cleaned_lines if line)
        else:
            joined = " ".join(line.strip() for line in block_lines if line.strip())
            text = _clean_inline_text(joined)

        if not text:
            continue

        paragraphs.append(
            CanonicalParagraph(
                position=len(paragraphs) + 1,
                text=text,
                text_hash=compute_text_hash(text),
            )
        )

    if not paragraphs:
        raise BookContentError("normalized book produced zero paragraphs")

    chapter = CanonicalChapter(
        chapter_number=1,
        position=1,
        title=metadata.title,
        paragraphs=tuple(paragraphs),
    )
    chapters = (chapter,)
    return CanonicalBook(
        metadata=metadata,
        chapters=chapters,
        content_hash=compute_content_hash(chapters),
    )


def decide_ingestion_action(
    existing_published_hash: str | None,
    incoming_hash: str,
    *,
    allow_new_version: bool,
) -> IngestionAction:
    """Decide how ingestion should proceed without mutating published versions.

    Published text is immutable because annotations store UTF-16 offsets against
    its paragraphs. Startup auto-ingestion runs with ``allow_new_version=False``
    so unexpected text drift aborts loudly instead of silently creating a new
    version; explicit CLI publication opts in with ``allow_new_version=True``.
    """
    if existing_published_hash is None:
        return "publish_initial"
    if existing_published_hash == incoming_hash:
        return "skip"
    if allow_new_version:
        return "publish_new_version"
    return "abort_drift"
