"""CLI entrypoint for idempotent canonical book ingestion.

Usage:
    python -m app.cli.ingest_books [--content-dir PATH] [--publish-new-version]
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
from collections.abc import Sequence
from pathlib import Path

from app.application.book_ingestion import (
    BookIngestionService,
    ContentDriftError,
    IngestionResult,
)
from app.core.config import get_settings
from app.domain.book_content import BookContentError

logger = logging.getLogger("app.cli.ingest_books")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.cli.ingest_books",
        description="Ingest canonical book content into PostgreSQL.",
    )
    parser.add_argument(
        "--content-dir",
        type=Path,
        default=None,
        help="Path to the content root directory (defaults to CONTENT_DIR setting).",
    )
    parser.add_argument(
        "--publish-new-version",
        action="store_true",
        help="Publish a new immutable BookVersion and archive the previous one on content change.",
    )
    return parser


async def run_ingest(
    *,
    content_dir: Path,
    database_url: str,
    redis_url: str | None = None,
    allow_new_version: bool = False,
) -> list[IngestionResult]:
    """Connect to PostgreSQL, run ingestion, and cleanly dispose resources."""
    from app.infrastructure.book_repository import PostgresBookRepository
    from app.infrastructure.database import create_async_db_engine

    engine = create_async_db_engine(database_url)
    cache_invalidator = None
    if redis_url:
        try:
            from app.infrastructure.book_cache import RedisBookCache

            cache_invalidator = RedisBookCache(redis_url=redis_url)
        except Exception:  # noqa: BLE001 - cache invalidation is optional in CLI
            cache_invalidator = None

    try:
        repository = PostgresBookRepository(engine)
        service = BookIngestionService(repository, cache_invalidator=cache_invalidator)
        return await service.ingest_directory(
            content_dir,
            allow_new_version=allow_new_version,
        )
    finally:
        if cache_invalidator is not None:
            await cache_invalidator.close()
        await engine.dispose()


def main(argv: Sequence[str] | None = None) -> int:
    """Parse CLI arguments, execute ingestion, and map outcomes to exit codes."""
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    args = _build_parser().parse_args(argv)

    get_settings.cache_clear()
    settings = get_settings()
    content_dir = args.content_dir if args.content_dir is not None else Path(settings.content_dir)

    try:
        results = asyncio.run(
            run_ingest(
                content_dir=content_dir,
                database_url=settings.database_url,
                redis_url=settings.redis_url,
                allow_new_version=args.publish_new_version,
            )
        )
    except ContentDriftError as exc:
        logger.error("%s", exc)
        return 2
    except BookContentError as exc:
        logger.error("invalid canonical book content: %s", exc)
        return 1
    except Exception as exc:  # noqa: BLE001 - report operational failure clearly
        logger.error("book ingestion failed: %s: %s", type(exc).__name__, exc)
        return 1

    for result in results:
        logger.info(
            "book '%s': action=%s version=%d content_hash=%s",
            result.slug,
            result.action,
            result.version_number,
            result.content_hash,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
