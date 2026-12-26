"""Curated literary demo fixtures and UTF-16 offset resolution for Usher Library.

Kept strictly in the domain layer (standard library only) so quotes, UTF-16
offset calculations, and fixture invariants remain testable without a database.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from app.domain.annotations import AnnotationKind, extract_utf16_slice, utf16_length

DEMO_BOOK_SLUG: Final[str] = "the-fall-of-the-house-of-usher"
DEMO_SUBJECT_PREFIX: Final[str] = "demo:"


@dataclass(frozen=True)
class DemoReaderFixture:
    """Synthetic literary reader account used only for optional demo seeding."""

    username: str
    display_name: str
    handwriting_slug: str
    ink_slug: str
    paper_slug: str

    @property
    def keycloak_subject(self) -> str:
        return f"{DEMO_SUBJECT_PREFIX}{self.username}"


@dataclass(frozen=True)
class DemoAnnotationFixture:
    """Canonical quote-anchored annotation seeded for a demo reader."""

    key: str
    reader_username: str
    paragraph_position: int
    quote: str
    kind: AnnotationKind
    body: str | None
    minutes_offset: int


@dataclass(frozen=True)
class DemoCommentFixture:
    """Single-level editorial comment attached to a curated demo annotation."""

    annotation_key: str
    reader_username: str
    body: str
    minutes_offset: int


DEMO_READERS: Final[tuple[DemoReaderFixture, ...]] = (
    DemoReaderFixture(
        username="clara_vance",
        display_name="Clara Vance",
        handwriting_slug="editorial-italic",
        ink_slug="oxblood",
        paper_slug="warm-rag",
    ),
    DemoReaderFixture(
        username="julian_mercer",
        display_name="Julian Mercer",
        handwriting_slug="copperplate-hand",
        ink_slug="prussian-blue",
        paper_slug="aged-parchment",
    ),
    DemoReaderFixture(
        username="eleanor_hayes",
        display_name="Eleanor Hayes",
        handwriting_slug="quill-script",
        ink_slug="forest-gall",
        paper_slug="linen-laid",
    ),
    DemoReaderFixture(
        username="arthur_pendelton",
        display_name="Arthur Pendelton",
        handwriting_slug="clerk-hand",
        ink_slug="iron-gall",
        paper_slug="dusky-vellum",
    ),
)


DEMO_ANNOTATIONS: Final[tuple[DemoAnnotationFixture, ...]] = (
    DemoAnnotationFixture(
        key="epigraph-lute",
        reader_username="clara_vance",
        paragraph_position=1,
        quote="Son coeur est un luth suspendu;\nSitot qu'on le touche il resonne.",
        kind="note",
        body=(
            "Beranger's epigraph announces the entire architecture of the tale: "
            "Roderick's mind is strung so tautly that every external tremor sets it vibrating."
        ),
        minutes_offset=0,
    ),
    DemoAnnotationFixture(
        key="opening-dull-day-julian",
        reader_username="julian_mercer",
        paragraph_position=2,
        quote="During the whole of a dull, dark, and soundless day in the autumn of the year",
        kind="note",
        body=(
            "Three monosyllables—dull, dark, soundless—drain color and motion from the "
            "landscape before the narrator even names where he is riding."
        ),
        minutes_offset=12,
    ),
    DemoAnnotationFixture(
        key="opening-dull-day-clara",
        reader_username="clara_vance",
        paragraph_position=2,
        quote="dull, dark, and soundless day in the autumn",
        kind="highlight",
        body=None,
        minutes_offset=18,
    ),
    DemoAnnotationFixture(
        key="opening-insufferable-gloom",
        reader_username="eleanor_hayes",
        paragraph_position=2,
        quote=(
            "with the first glimpse of the building, a sense of insufferable "
            "gloom pervaded my spirit"
        ),
        kind="note",
        body=(
            "Notice how the dread radiates directly from the facade before Roderick "
            "ever speaks a word—setting and psyche are already inseparable."
        ),
        minutes_offset=27,
    ),
    DemoAnnotationFixture(
        key="opening-eye-like-windows-arthur",
        reader_username="arthur_pendelton",
        paragraph_position=2,
        quote="the vacant eye-like windows",
        kind="note",
        body=(
            "The first explicit personification of the mansion: the house watches "
            "the narrator arrive like a hollow skull."
        ),
        minutes_offset=35,
    ),
    DemoAnnotationFixture(
        key="opening-eye-like-windows-clara",
        reader_username="clara_vance",
        paragraph_position=2,
        quote="upon the bleak walls—upon the vacant eye-like windows—upon a few rank sedges",
        kind="highlight",
        body=None,
        minutes_offset=41,
    ),
    DemoAnnotationFixture(
        key="opening-not-sublime",
        reader_username="julian_mercer",
        paragraph_position=2,
        quote=(
            "an unredeemed dreariness of thought which no goading of the imagination "
            "could torture into aught of the sublime"
        ),
        kind="note",
        body=(
            "Poe draws a crisp boundary against Romantic awe: there is no grandeur "
            "or transcendence here, only sterile psychological collapse."
        ),
        minutes_offset=54,
    ),
    DemoAnnotationFixture(
        key="opening-inverted-tarn",
        reader_username="eleanor_hayes",
        paragraph_position=2,
        quote="the vacant and eye-like windows",
        kind="highlight",
        body=None,
        minutes_offset=62,
    ),
    DemoAnnotationFixture(
        key="lineage-house-double-meaning",
        reader_username="arthur_pendelton",
        paragraph_position=4,
        quote="both the family and the family mansion",
        kind="note",
        body=(
            "The dual sense of 'House' is the hinge of the entire story: bloodline "
            "and stonework share one fragile body and must collapse together."
        ),
        minutes_offset=78,
    ),
    DemoAnnotationFixture(
        key="masonry-wild-inconsistency",
        reader_username="julian_mercer",
        paragraph_position=6,
        quote=(
            "a wild inconsistency between its still perfect adaptation of parts, "
            "and the crumbling condition of the individual stones"
        ),
        kind="note",
        body=(
            "An exact architectural twin of Roderick himself—outwardly composed, "
            "internally weathered past the point of repair."
        ),
        minutes_offset=95,
    ),
    DemoAnnotationFixture(
        key="roderick-terror-itself",
        reader_username="clara_vance",
        paragraph_position=12,
        quote="I have, indeed, no abhorrence of danger, except in its absolute effect—in terror.",
        kind="note",
        body=(
            "What undoes Usher is not an external catastrophe but his anticipation "
            "of fear itself—an endless recursive spiral."
        ),
        minutes_offset=118,
    ),
    DemoAnnotationFixture(
        key="roderick-phantasm-fear",
        reader_username="eleanor_hayes",
        paragraph_position=12,
        quote="in some struggle with the grim phantasm, FEAR.",
        kind="highlight",
        body=None,
        minutes_offset=126,
    ),
    DemoAnnotationFixture(
        key="palace-monarch-thought",
        reader_username="eleanor_hayes",
        paragraph_position=20,
        quote="In the monarch Thought's dominion—",
        kind="note",
        body=(
            "The ballad is an allegorical portrait of Roderick's own head: yellow "
            "banners for hair, luminous windows for eyes, pearl-and-ruby door for mouth."
        ),
        minutes_offset=145,
    ),
    DemoAnnotationFixture(
        key="palace-laugh-no-more",
        reader_username="arthur_pendelton",
        paragraph_position=25,
        quote="A hideous throng rush out forever,\nAnd laugh—but smile no more.",
        kind="note",
        body=(
            "Sound without warmth—this closing stanza turns the earlier lute music "
            "into sheer discord and prepares us for the storm."
        ),
        minutes_offset=162,
    ),
    DemoAnnotationFixture(
        key="climax-living-in-tomb",
        reader_username="julian_mercer",
        paragraph_position=48,
        quote="We have put her living in the tomb!",
        kind="note",
        body=(
            "Every acoustic cue from the 'Mad Trist' was Madeline escaping the vault—"
            "the book read aloud and the house itself lock into one crescendo."
        ),
        minutes_offset=185,
    ),
    DemoAnnotationFixture(
        key="ending-tarn-closes-clara",
        reader_username="clara_vance",
        paragraph_position=50,
        quote=(
            "the deep and dank tarn at my feet closed sullenly and silently "
            'over the fragments of the "House of Usher"'
        ),
        kind="note",
        body=(
            "The narrative closes back at the very tarn where it began—except now "
            "the dark mirror has swallowed the real house."
        ),
        minutes_offset=205,
    ),
    DemoAnnotationFixture(
        key="ending-tarn-closes-arthur",
        reader_username="arthur_pendelton",
        paragraph_position=50,
        quote='closed sullenly and silently over the fragments of the "House of Usher"',
        kind="highlight",
        body=None,
        minutes_offset=214,
    ),
)


DEMO_COMMENTS: Final[tuple[DemoCommentFixture, ...]] = (
    DemoCommentFixture(
        annotation_key="epigraph-lute",
        reader_username="julian_mercer",
        body=(
            "And Poe echoes the lute image twice later—first in Usher's wild guitar "
            "improvisations and again in the third stanza of 'The Haunted Palace'."
        ),
        minutes_offset=20,
    ),
    DemoCommentFixture(
        annotation_key="opening-dull-day-julian",
        reader_username="clara_vance",
        body=(
            "Even the rhythm of that opening clause slows the reader down; every "
            "comma adds weight before we reach the first verb."
        ),
        minutes_offset=25,
    ),
    DemoCommentFixture(
        annotation_key="opening-dull-day-julian",
        reader_username="arthur_pendelton",
        body=(
            "Worth noting that the narrator never gives his own name—the landscape "
            "absorbs his presence from the very first line."
        ),
        minutes_offset=44,
    ),
    DemoCommentFixture(
        annotation_key="opening-eye-like-windows-arthur",
        reader_username="eleanor_hayes",
        body=(
            "And when he looks down into the tarn at the end of the paragraph, "
            "those same windows stare back upside down—doubling the uncanny effect."
        ),
        minutes_offset=50,
    ),
    DemoCommentFixture(
        annotation_key="opening-not-sublime",
        reader_username="clara_vance",
        body=(
            "That opium after-dream comparison right before this line is one of "
            "Poe's sharpest touches: dread stripped of any romantic glamour."
        ),
        minutes_offset=70,
    ),
    DemoCommentFixture(
        annotation_key="lineage-house-double-meaning",
        reader_username="julian_mercer",
        body=(
            "It also explains why no collateral branches exist—there is literally no "
            "escape outside the single corridor of the family name."
        ),
        minutes_offset=90,
    ),
    DemoCommentFixture(
        annotation_key="roderick-terror-itself",
        reader_username="arthur_pendelton",
        body=(
            "He diagnoses his own end with eerie clinical precision, yet knowing "
            "the mechanism does nothing to break its hold."
        ),
        minutes_offset=132,
    ),
    DemoCommentFixture(
        annotation_key="palace-monarch-thought",
        reader_username="clara_vance",
        body=(
            "Once you read the palace as a human face, the 'red-litten windows' "
            "in stanza VI become genuinely unsettling."
        ),
        minutes_offset=156,
    ),
    DemoCommentFixture(
        annotation_key="ending-tarn-closes-clara",
        reader_username="eleanor_hayes",
        body=(
            "That final silence after the storm mirrors the 'soundless day' of "
            "sentence one—a complete circle."
        ),
        minutes_offset=225,
    ),
)


def find_quote_utf16_offsets(paragraph_text: str, quote: str) -> tuple[int, int]:
    """Resolve exact half-open UTF-16 offsets ``[start, end)`` for ``quote`` inside a paragraph."""
    char_index = paragraph_text.find(quote)
    if char_index == -1:
        raise ValueError(f"Demo quote not found in canonical paragraph text: {quote!r}")
    start_offset = utf16_length(paragraph_text[:char_index])
    end_offset = start_offset + utf16_length(quote)
    # Double-check round-trip slicing against the canonical UTF-16 validator.
    extracted = extract_utf16_slice(paragraph_text, start_offset, end_offset)
    if extracted != quote:
        raise ValueError(f"UTF-16 slice mismatch for quote: {quote!r}")
    return start_offset, end_offset
