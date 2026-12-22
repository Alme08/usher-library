"""Pure domain models, validation rules, and canonical style catalog for reader profiles.

Uses only the Python standard library so username/display_name validation,
reserved handle rules, deterministic style seeding definitions, and ETag
generation remain decoupled from FastAPI and SQLAlchemy.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal
from uuid import UUID

from app.domain.auth import UserRole, UserStatus

StyleCategory = Literal["handwriting_fonts", "ink_styles", "paper_textures"]

_USERNAME_RE: Final[re.Pattern[str]] = re.compile(r"^[a-z0-9][a-z0-9_-]{2,31}$")
_CONTROL_CHAR_RE: Final[re.Pattern[str]] = re.compile(r"[\x00-\x1f\x7f]")
_DISPLAY_NAME_MAX_LEN: Final[int] = 80

RESERVED_USERNAMES: Final[frozenset[str]] = frozenset(
    {
        "admin",
        "administrator",
        "api",
        "auth",
        "books",
        "library",
        "me",
        "moderator",
        "profile",
        "root",
        "settings",
        "support",
        "system",
        "usher",
    }
)

DEFAULT_HANDWRITING_SLUG: Final[str] = "editorial-italic"
DEFAULT_INK_STYLE_SLUG: Final[str] = "iron-gall"
DEFAULT_PAPER_TEXTURE_SLUG: Final[str] = "warm-rag"


class ProfileValidationError(ValueError):
    """Raised when a profile field fails domain validation rules."""


@dataclass(frozen=True)
class StyleSeedItem:
    """Canonical style asset definition used for deterministic database seeding."""

    slug: str
    display_name: str
    asset_path: str
    is_active: bool = True


@dataclass(frozen=True)
class StyleOption:
    """Persisted reference style asset returned to clients."""

    id: UUID
    slug: str
    display_name: str
    asset_path: str


@dataclass(frozen=True)
class StyleCatalog:
    """Active reference styles grouped by visual identity axis."""

    handwriting_fonts: tuple[StyleOption, ...]
    ink_styles: tuple[StyleOption, ...]
    paper_textures: tuple[StyleOption, ...]


@dataclass(frozen=True)
class ReaderProfile:
    """Full profile of the authenticated application user."""

    id: UUID
    username: str
    display_name: str
    role: UserRole
    status: UserStatus
    handwriting_font: StyleOption | None
    ink_style: StyleOption | None
    paper_texture: StyleOption | None
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class PublicReaderProfile:
    """Minimal public Reader Identity visible without exposing internal IDs or roles."""

    username: str
    display_name: str
    handwriting_font: StyleOption | None
    ink_style: StyleOption | None
    paper_texture: StyleOption | None


DEFAULT_HANDWRITING_FONTS: Final[tuple[StyleSeedItem, ...]] = (
    StyleSeedItem(
        slug="editorial-italic",
        display_name="Editorial Italic",
        asset_path="/styles/handwriting/editorial-italic",
    ),
    StyleSeedItem(
        slug="copperplate-hand",
        display_name="Copperplate Hand",
        asset_path="/styles/handwriting/copperplate-hand",
    ),
    StyleSeedItem(
        slug="quill-script",
        display_name="Quill Script",
        asset_path="/styles/handwriting/quill-script",
    ),
    StyleSeedItem(
        slug="clerk-hand",
        display_name="Clerk's Hand",
        asset_path="/styles/handwriting/clerk-hand",
    ),
)

DEFAULT_INK_STYLES: Final[tuple[StyleSeedItem, ...]] = (
    StyleSeedItem(
        slug="iron-gall",
        display_name="Iron Gall",
        asset_path="/styles/ink/iron-gall",
    ),
    StyleSeedItem(
        slug="oxblood",
        display_name="Oxblood",
        asset_path="/styles/ink/oxblood",
    ),
    StyleSeedItem(
        slug="prussian-blue",
        display_name="Prussian Blue",
        asset_path="/styles/ink/prussian-blue",
    ),
    StyleSeedItem(
        slug="slate-graphite",
        display_name="Slate Graphite",
        asset_path="/styles/ink/slate-graphite",
    ),
    StyleSeedItem(
        slug="forest-gall",
        display_name="Forest Gall",
        asset_path="/styles/ink/forest-gall",
    ),
)

DEFAULT_PAPER_TEXTURES: Final[tuple[StyleSeedItem, ...]] = (
    StyleSeedItem(
        slug="warm-rag",
        display_name="Warm Rag",
        asset_path="/styles/paper/warm-rag",
    ),
    StyleSeedItem(
        slug="aged-parchment",
        display_name="Aged Parchment",
        asset_path="/styles/paper/aged-parchment",
    ),
    StyleSeedItem(
        slug="linen-laid",
        display_name="Laid Linen",
        asset_path="/styles/paper/linen-laid",
    ),
    StyleSeedItem(
        slug="dusky-vellum",
        display_name="Dusky Vellum",
        asset_path="/styles/paper/dusky-vellum",
    ),
)

CANONICAL_STYLE_SEEDS: Final[dict[StyleCategory, tuple[StyleSeedItem, ...]]] = {
    "handwriting_fonts": DEFAULT_HANDWRITING_FONTS,
    "ink_styles": DEFAULT_INK_STYLES,
    "paper_textures": DEFAULT_PAPER_TEXTURES,
}


def validate_username(raw: str) -> str:
    """Normalize and validate a reader username handle.

    Accepts 3-32 lowercase ASCII alphanumeric characters, underscores, and
    hyphens starting with an alphanumeric character, rejecting reserved handles.
    """
    if not isinstance(raw, str):
        raise ProfileValidationError("Username must be a string.")
    if _CONTROL_CHAR_RE.search(raw):
        raise ProfileValidationError("Username cannot contain control characters.")
    normalized = raw.strip().lower()
    if not _USERNAME_RE.match(normalized):
        raise ProfileValidationError(
            "Username must be 3-32 characters using lowercase letters, digits, '_' or '-', "
            "starting with a letter or digit."
        )
    if normalized in RESERVED_USERNAMES:
        raise ProfileValidationError("This username is reserved.")
    return normalized


def validate_display_name(raw: str) -> str:
    """Trim and validate a plain-text display name free of HTML and control characters."""
    if not isinstance(raw, str):
        raise ProfileValidationError("Display name must be a string.")
    if _CONTROL_CHAR_RE.search(raw):
        raise ProfileValidationError("Display name cannot contain control characters.")
    cleaned = raw.strip()
    if not cleaned or len(cleaned) > _DISPLAY_NAME_MAX_LEN:
        raise ProfileValidationError(
            f"Display name must be between 1 and {_DISPLAY_NAME_MAX_LEN} characters."
        )
    if "<" in cleaned or ">" in cleaned:
        raise ProfileValidationError("Display name must be plain text without angle brackets.")
    if not any(ch.isalnum() for ch in cleaned):
        raise ProfileValidationError("Display name must contain at least one letter or number.")
    return cleaned


def compute_styles_etag(catalog: StyleCatalog) -> str:
    """Compute a deterministic quoted ETag for an active style catalog snapshot."""
    payload = {
        "handwriting_fonts": [
            [str(item.id), item.slug, item.display_name, item.asset_path]
            for item in catalog.handwriting_fonts
        ],
        "ink_styles": [
            [str(item.id), item.slug, item.display_name, item.asset_path]
            for item in catalog.ink_styles
        ],
        "paper_textures": [
            [str(item.id), item.slug, item.display_name, item.asset_path]
            for item in catalog.paper_textures
        ],
    }
    digest = hashlib.sha256(
        json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    ).hexdigest()[:32]
    return f'"{digest}"'
