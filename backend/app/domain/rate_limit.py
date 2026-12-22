"""Pure domain rules for rate-limit policies, safe client IP extraction, and X-Request-ID.

Uses only the Python standard library so security boundaries for request
correlation, proxy IP trust, and rate-limit windows stay framework-free.
"""

from __future__ import annotations

import ipaddress
import math
import re
from dataclasses import dataclass
from typing import Final, Literal
from uuid import uuid4

RateLimitScope = Literal["auth", "annotations", "comments", "profile", "admin"]

MAX_REQUEST_ID_LENGTH: Final[int] = 128
_SAFE_REQUEST_ID_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
_RL_KEY_PREFIX: Final[str] = "usher:rl:v1"


@dataclass(frozen=True)
class RateLimitPolicy:
    """Bounded request quota for one rate-limited operation scope."""

    scope: RateLimitScope
    limit: int
    window_seconds: int


@dataclass(frozen=True)
class RateLimitDecision:
    """Outcome returned by a rate-limiter backend check."""

    allowed: bool
    current_count: int
    limit: int
    retry_after_seconds: int


def build_rate_limit_key(policy: RateLimitPolicy, subject: str) -> str:
    """Construct a deterministic Redis key for a scope and normalized subject."""
    clean_subject = subject.strip() or "unknown"
    return f"{_RL_KEY_PREFIX}:{policy.scope}:{clean_subject}"


def compute_retry_after_seconds(*, pttl_ms: int, fallback_window_seconds: int) -> int:
    """Convert Redis PTTL milliseconds into an integer Retry-After >= 1."""
    if pttl_ms <= 0:
        return max(1, fallback_window_seconds)
    return max(1, math.ceil(pttl_ms / 1000.0))


def _parse_valid_ip(candidate: str | None) -> str | None:
    if not candidate:
        return None
    stripped = candidate.strip()
    if not stripped:
        return None
    try:
        return str(ipaddress.ip_address(stripped))
    except ValueError:
        return None


def extract_client_ip(
    *,
    peer_host: str | None,
    x_forwarded_for: str | None,
    trust_proxy_headers: bool,
) -> str:
    """Resolve the client IP safely, honoring X-Forwarded-For only behind a trusted proxy."""
    if trust_proxy_headers and x_forwarded_for:
        first_hop = x_forwarded_for.split(",", 1)[0]
        parsed = _parse_valid_ip(first_hop)
        if parsed is not None:
            return parsed

    parsed_peer = _parse_valid_ip(peer_host)
    if parsed_peer is not None:
        return parsed_peer
    return (peer_host.strip() if peer_host and peer_host.strip() else "unknown")


def resolve_request_id(raw_header: str | None) -> str:
    """Accept a safe incoming X-Request-ID or generate a fresh UUIDv4 correlation ID."""
    if raw_header and _SAFE_REQUEST_ID_RE.fullmatch(raw_header):
        return raw_header
    return uuid4().hex
