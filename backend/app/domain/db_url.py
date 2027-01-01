"""Pure PostgreSQL URL normalization for asyncpg, SQLAlchemy, and managed TLS.

Managed PostgreSQL providers (such as Neon and Supabase) issue standard libpq
connection strings with ``postgresql://`` or ``postgres://`` schemes and query
parameters like ``sslmode=require&channel_binding=require``. ``asyncpg`` and
SQLAlchemy's asyncpg dialect reject libpq-only query parameters and expect the
TLS policy to be passed through the driver's ``ssl`` argument instead.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

SslMode = Literal["disable", "allow", "prefer", "require", "verify-ca", "verify-full"]

_ALLOWED_SCHEMES: Final[frozenset[str]] = frozenset(
    {"postgres", "postgresql", "postgresql+asyncpg"}
)
_VALID_SSL_MODES: Final[frozenset[str]] = frozenset(
    {"disable", "allow", "prefer", "require", "verify-ca", "verify-full"}
)
_SSL_BOOL_ALIASES: Final[dict[str, SslMode]] = {
    "true": "require",
    "1": "require",
    "yes": "require",
    "on": "require",
    "false": "disable",
    "0": "disable",
    "no": "disable",
    "off": "disable",
}
_STRIPPED_LIBPQ_PARAMS: Final[frozenset[str]] = frozenset(
    {"sslmode", "ssl", "channel_binding"}
)


@dataclass(frozen=True)
class NormalizedPostgresUrl:
    """Driver-ready PostgreSQL connection parameters extracted from a URL."""

    sqlalchemy_async_url: str
    asyncpg_dsn: str
    ssl_mode: SslMode | None
    has_password: bool


def _parse_ssl_mode(raw: str, *, allow_bool_aliases: bool) -> SslMode:
    normalized = raw.strip().lower()
    if normalized in _VALID_SSL_MODES:
        return normalized  # type: ignore[return-value]
    if allow_bool_aliases and normalized in _SSL_BOOL_ALIASES:
        return _SSL_BOOL_ALIASES[normalized]
    raise ValueError(f"Unsupported PostgreSQL SSL mode: {raw!r}")


def normalize_postgres_url(raw_url: str) -> NormalizedPostgresUrl:
    """Normalize a PostgreSQL URL for SQLAlchemy asyncpg and raw asyncpg.

    Preserves percent-encoded credentials verbatim, strips libpq-only TLS
    parameters (``sslmode``, ``ssl``, ``channel_binding``) from the query
    string, and surfaces the requested ``ssl_mode`` explicitly.
    """
    cleaned = raw_url.strip()
    if not cleaned:
        raise ValueError("PostgreSQL URL must not be empty.")

    parts = urlsplit(cleaned)
    scheme = parts.scheme.lower()
    if scheme not in _ALLOWED_SCHEMES:
        raise ValueError(f"Unsupported PostgreSQL URL scheme: {parts.scheme!r}")
    if not parts.hostname:
        raise ValueError("PostgreSQL URL must include a hostname.")

    sslmode_raw: str | None = None
    ssl_raw: str | None = None
    kept_params: list[tuple[str, str]] = []

    for key, value in parse_qsl(parts.query, keep_blank_values=True):
        lower_key = key.lower()
        if lower_key == "sslmode":
            sslmode_raw = value
        elif lower_key == "ssl":
            ssl_raw = value
        elif lower_key in _STRIPPED_LIBPQ_PARAMS:
            continue
        else:
            kept_params.append((key, value))

    ssl_mode: SslMode | None = None
    if sslmode_raw is not None:
        ssl_mode = _parse_ssl_mode(sslmode_raw, allow_bool_aliases=False)
    elif ssl_raw is not None:
        ssl_mode = _parse_ssl_mode(ssl_raw, allow_bool_aliases=True)

    rebuilt_query = urlencode(kept_params, doseq=True)
    sqlalchemy_async_url = urlunsplit(
        ("postgresql+asyncpg", parts.netloc, parts.path, rebuilt_query, parts.fragment)
    )
    asyncpg_dsn = urlunsplit(
        ("postgresql", parts.netloc, parts.path, rebuilt_query, parts.fragment)
    )
    has_password = parts.password is not None and parts.password != ""

    return NormalizedPostgresUrl(
        sqlalchemy_async_url=sqlalchemy_async_url,
        asyncpg_dsn=asyncpg_dsn,
        ssl_mode=ssl_mode,
        has_password=has_password,
    )
