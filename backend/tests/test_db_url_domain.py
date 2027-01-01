"""Unit tests for pure PostgreSQL connection URL normalization and TLS parsing."""

from __future__ import annotations

import pytest

from app.domain.db_url import NormalizedPostgresUrl, normalize_postgres_url


def test_preserves_local_asyncpg_url_without_ssl_params() -> None:
    parsed = normalize_postgres_url(
        "postgresql+asyncpg://usher:secret@postgres:5432/usher_library"
    )
    assert parsed == NormalizedPostgresUrl(
        sqlalchemy_async_url="postgresql+asyncpg://usher:secret@postgres:5432/usher_library",
        asyncpg_dsn="postgresql://usher:secret@postgres:5432/usher_library",
        ssl_mode=None,
        has_password=True,
    )


def test_normalizes_neon_url_with_sslmode_and_channel_binding() -> None:
    parsed = normalize_postgres_url(
        "postgresql://neondb_owner:p%40ss%2Fword@ep-cool-forest-1234.us-east-2.aws.neon.tech/neondb"
        "?sslmode=require&channel_binding=require"
    )
    assert parsed.sqlalchemy_async_url == (
        "postgresql+asyncpg://neondb_owner:p%40ss%2Fword@"
        "ep-cool-forest-1234.us-east-2.aws.neon.tech/neondb"
    )
    assert parsed.asyncpg_dsn == (
        "postgresql://neondb_owner:p%40ss%2Fword@"
        "ep-cool-forest-1234.us-east-2.aws.neon.tech/neondb"
    )
    assert parsed.ssl_mode == "require"
    assert parsed.has_password is True


def test_normalizes_postgres_scheme_and_preserves_supported_query_params() -> None:
    parsed = normalize_postgres_url(
        "postgres://user:secret@db.example.com:6543/app"
        "?sslmode=verify-full&application_name=usher"
    )
    assert (
        parsed.sqlalchemy_async_url
        == "postgresql+asyncpg://user:secret@db.example.com:6543/app?application_name=usher"
    )
    assert (
        parsed.asyncpg_dsn
        == "postgresql://user:secret@db.example.com:6543/app?application_name=usher"
    )
    assert parsed.ssl_mode == "verify-full"
    assert parsed.has_password is True


@pytest.mark.parametrize(
    ("query", "expected_ssl_mode"),
    [
        ("sslmode=disable", "disable"),
        ("sslmode=prefer", "prefer"),
        ("sslmode=allow", "allow"),
        ("sslmode=require", "require"),
        ("sslmode=verify-ca", "verify-ca"),
        ("sslmode=verify-full", "verify-full"),
        ("ssl=true", "require"),
        ("ssl=require", "require"),
        ("ssl=false", "disable"),
    ],
)
def test_translates_ssl_and_sslmode_query_variants(
    query: str, expected_ssl_mode: str
) -> None:
    parsed = normalize_postgres_url(f"postgresql://user:secret@db.example.com/app?{query}")
    assert parsed.ssl_mode == expected_ssl_mode
    assert "?" not in parsed.sqlalchemy_async_url
    assert "?" not in parsed.asyncpg_dsn


def test_detects_missing_password() -> None:
    parsed = normalize_postgres_url("postgresql://usher@postgres:5432/usher_library")
    assert parsed.has_password is False


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "   ",
        "sqlite:///tmp/test.db",
        "mysql://user:pass@localhost/db",
        "postgresql://user:pass@host/db?sslmode=bogus",
    ],
)
def test_rejects_invalid_or_unsupported_urls(bad_url: str) -> None:
    with pytest.raises(ValueError):
        normalize_postgres_url(bad_url)
