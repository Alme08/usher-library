"""Async PostgreSQL engine and asyncpg connection helpers.

Importing ``sqlalchemy.ext.asyncio`` inside functions preserves the ability to
collect and run offline unit tests without initializing database drivers or
greenlet at module import time.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from app.domain.db_url import normalize_postgres_url

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine


def build_asyncpg_connect_args(
    database_url: str,
    *,
    timeout: float,
) -> tuple[str, dict[str, Any]]:
    """Build ``(dsn, kwargs)`` for ``asyncpg.connect`` with managed TLS support."""
    normalized = normalize_postgres_url(database_url)
    kwargs: dict[str, Any] = {"timeout": timeout}
    if normalized.ssl_mode is not None:
        kwargs["ssl"] = normalized.ssl_mode
    return normalized.asyncpg_dsn, kwargs


def create_async_db_engine(
    database_url: str,
    *,
    use_null_pool: bool = False,
) -> AsyncEngine:
    """Create an ``AsyncEngine`` configured for local or managed TLS PostgreSQL."""
    from sqlalchemy import pool
    from sqlalchemy.ext.asyncio import create_async_engine

    normalized = normalize_postgres_url(database_url)
    engine_kwargs: dict[str, Any] = {}
    if use_null_pool:
        engine_kwargs["poolclass"] = pool.NullPool
    else:
        engine_kwargs["pool_pre_ping"] = True
    if normalized.ssl_mode is not None:
        engine_kwargs["connect_args"] = {"ssl": normalized.ssl_mode}
    return create_async_engine(normalized.sqlalchemy_async_url, **engine_kwargs)
