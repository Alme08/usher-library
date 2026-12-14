"""Async PostgreSQL engine helpers with lazy SQLAlchemy asyncio imports.

Importing ``sqlalchemy.ext.asyncio`` inside functions preserves the ability to
collect and run offline unit tests without initializing database drivers or
greenlet at module import time.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine


def create_async_db_engine(database_url: str) -> AsyncEngine:
    """Create an ``AsyncEngine`` configured for PostgreSQL access."""
    from sqlalchemy.ext.asyncio import create_async_engine

    return create_async_engine(database_url, pool_pre_ping=True)
