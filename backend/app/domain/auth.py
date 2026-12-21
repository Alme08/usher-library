"""Pure domain models and security rules for authentication, sessions, CSRF, and authorization.

Uses only the Python standard library so PKCE generation, open-redirect
sanitization, username derivation, session lifetime limits, CSRF verification,
and RBAC/ownership checks stay decoupled from FastAPI, SQLAlchemy, Redis, and
Keycloak.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Final, Literal
from urllib.parse import urlsplit
from uuid import UUID

UserRole = Literal["READER", "ADMIN"]
UserStatus = Literal["active", "suspended"]

_USERNAME_DISALLOWED_RE: Final[re.Pattern[str]] = re.compile(r"[^a-z0-9_-]+")
_USERNAME_MAX_LEN: Final[int] = 32
_USERNAME_MIN_LEN: Final[int] = 3
_DISPLAY_NAME_MAX_LEN: Final[int] = 80
_CONTROL_CHAR_RE: Final[re.Pattern[str]] = re.compile(r"[\x00-\x1f\x7f]")


@dataclass(frozen=True)
class AuthenticatedUser:
    """Internal application identity abstraction independent of Keycloak claims."""

    id: UUID
    username: str
    display_name: str
    role: UserRole
    status: UserStatus


@dataclass(frozen=True)
class OidcIdentity:
    """Verified identity claims extracted from a Keycloak ID token."""

    subject: str
    preferred_username: str | None
    display_name: str | None
    email: str | None


@dataclass(frozen=True)
class OidcLoginTransaction:
    """Short-lived, single-use OIDC authorization state persisted in Redis."""

    state: str
    nonce: str
    code_verifier: str
    return_to: str


@dataclass(frozen=True)
class SessionRecord:
    """Server-side authenticated session stored in Redis."""

    session_id: str
    user_id: UUID
    csrf_token: str
    created_at: datetime
    expires_at: datetime
    absolute_expires_at: datetime
    id_token_hint: str | None = None


def generate_opaque_token(nbytes: int = 32) -> str:
    """Generate a cryptographically random URL-safe opaque token without padding."""
    return secrets.token_urlsafe(nbytes).rstrip("=")


def generate_pkce_verifier() -> str:
    """Generate a high-entropy PKCE code_verifier conforming to RFC 7636."""
    # 48 random bytes produce 64 unpadded base64url characters (RFC 7636 allows 43..128).
    return generate_opaque_token(48)


def compute_pkce_s256_challenge(code_verifier: str) -> str:
    """Compute RFC 7636 S256 code_challenge = BASE64URL(SHA256(ASCII(verifier)))."""
    digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def sanitize_return_to(raw: str | None) -> str:
    """Return a safe relative path starting with a single slash, or ``/``.

    Rejects absolute URLs, protocol-relative URLs (``//host``), backslashes,
    and control characters to prevent open redirects after OIDC callback.
    """
    if not raw or not isinstance(raw, str):
        return "/"
    if _CONTROL_CHAR_RE.search(raw) or "\\" in raw:
        return "/"
    if not raw.startswith("/") or raw.startswith("//"):
        return "/"
    parsed = urlsplit(raw)
    if parsed.scheme or parsed.netloc:
        return "/"
    return raw


def _slugify_username_candidate(raw: str | None) -> str:
    if not raw:
        return ""
    ascii_only = unicodedata.normalize("NFKD", raw).encode("ascii", "ignore").decode("ascii")
    cleaned = _USERNAME_DISALLOWED_RE.sub("-", ascii_only.lower()).strip("-_")
    return cleaned[:_USERNAME_MAX_LEN]


def derive_username_base(identity: OidcIdentity) -> str:
    """Derive a clean lowercase username base from verified OIDC identity claims."""
    candidates = [identity.preferred_username]
    if identity.email and "@" in identity.email:
        candidates.append(identity.email.split("@", 1)[0])

    for candidate in candidates:
        slug = _slugify_username_candidate(candidate)
        if len(slug) >= _USERNAME_MIN_LEN:
            return slug
    return "reader"


def format_suffixed_username(base: str, suffix: str) -> str:
    """Append a collision-resolving suffix while staying within ``_USERNAME_MAX_LEN``."""
    clean_suffix = _slugify_username_candidate(suffix) or "1"
    max_base = max(1, _USERNAME_MAX_LEN - len(clean_suffix) - 1)
    trimmed = base[:max_base].rstrip("-_") or "reader"
    return f"{trimmed}_{clean_suffix}"


def derive_display_name(identity: OidcIdentity, fallback_username: str) -> str:
    """Derive a non-empty human display name for a newly provisioned user."""
    for candidate in (identity.display_name, identity.preferred_username, fallback_username):
        if candidate:
            cleaned = unicodedata.normalize("NFC", candidate).strip()
            if cleaned and any(ch.isalnum() for ch in cleaned):
                return cleaned[:_DISPLAY_NAME_MAX_LEN]
    return "Reader"


def create_session_record(
    user_id: UUID,
    now: datetime,
    *,
    idle_timeout_seconds: int,
    absolute_timeout_seconds: int,
    id_token_hint: str | None = None,
) -> SessionRecord:
    """Create a fresh opaque server-side session with bounded idle and absolute lifetimes."""
    absolute_expiry = now + timedelta(seconds=absolute_timeout_seconds)
    idle_expiry = min(now + timedelta(seconds=idle_timeout_seconds), absolute_expiry)
    return SessionRecord(
        session_id=generate_opaque_token(32),
        user_id=user_id,
        csrf_token=generate_opaque_token(32),
        created_at=now,
        expires_at=idle_expiry,
        absolute_expires_at=absolute_expiry,
        id_token_hint=id_token_hint,
    )


def is_session_expired(session: SessionRecord, now: datetime) -> bool:
    """Return True when either the idle or absolute expiration timestamp has elapsed."""
    return now >= session.expires_at or now >= session.absolute_expires_at


def refresh_session_expiry(
    session: SessionRecord,
    now: datetime,
    *,
    idle_timeout_seconds: int,
) -> SessionRecord:
    """Advance sliding idle expiry without ever exceeding ``absolute_expires_at``."""
    next_expiry = min(now + timedelta(seconds=idle_timeout_seconds), session.absolute_expires_at)
    return replace(session, expires_at=next_expiry)


def remaining_session_ttl_seconds(session: SessionRecord, now: datetime) -> int:
    """Compute remaining Redis TTL seconds clamped to zero for expired sessions."""
    effective_expiry = min(session.expires_at, session.absolute_expires_at)
    delta = (effective_expiry - now).total_seconds()
    return max(0, int(delta))


def extract_origin(header_value: str | None) -> str | None:
    """Normalize an HTTP Origin or Referer URL to ``scheme://host[:port]``."""
    if not header_value:
        return None
    parsed = urlsplit(header_value.strip())
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return None
    host = parsed.hostname.lower()
    if parsed.port is not None:
        return f"{parsed.scheme.lower()}://{host}:{parsed.port}"
    return f"{parsed.scheme.lower()}://{host}"


def is_allowed_origin(
    *,
    origin: str | None,
    referer: str | None,
    allowed_origins: Sequence[str],
) -> bool:
    """Verify Origin (or Referer when Origin is absent) against an explicit allowlist."""
    normalized_allowed = {
        normalized
        for candidate in allowed_origins
        if (normalized := extract_origin(candidate)) is not None
    }
    if not normalized_allowed:
        return False

    # Prefer Origin when sent; fall back to Referer only when Origin is absent.
    source_header = origin if origin is not None else referer
    normalized_source = extract_origin(source_header)
    if normalized_source is None:
        return False
    return normalized_source in normalized_allowed


def verify_csrf_token(expected: str, provided: str | None) -> bool:
    """Validate a session-bound CSRF token in constant time."""
    if not expected or not provided:
        return False
    return hmac.compare_digest(expected, provided)


def is_active_user(user: AuthenticatedUser) -> bool:
    """Return True only when the application user account is active."""
    return user.status == "active"


def is_admin_user(user: AuthenticatedUser) -> bool:
    """Return True only when the user is active and holds the application ADMIN role."""
    return user.status == "active" and user.role == "ADMIN"


def can_modify_resource(actor: AuthenticatedUser, owner_user_id: UUID) -> bool:
    """Return True when an active user owns the resource or holds the ADMIN role."""
    if not is_active_user(actor):
        return False
    return actor.id == owner_user_id or actor.role == "ADMIN"
