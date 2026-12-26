"""Operational backend CLI for privileged maintenance tasks (e.g. admin bootstrap).

Runs only with direct container/shell access to PostgreSQL rather than exposing
any remote HTTP bootstrap endpoint or hardcoded credentials.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Sequence

from app.application.moderation_service import (
    ModerationInfrastructureError,
    ModerationService,
)
from app.application.reader_profile_service import UserNotFoundError
from app.cli.seed_demo import clean_demo_data, seed_demo_data
from app.core.config import get_settings
from app.domain.moderation import ModerationGuardrailError, ModerationValidationError
from app.infrastructure.database import create_async_db_engine
from app.infrastructure.moderation_repository import PostgresModerationRepository
from app.infrastructure.public_cache import RedisPublicReadCache


async def _run_promote_admin(username: str) -> int:
    settings = get_settings()
    engine = create_async_db_engine(settings.database_url)
    try:
        service = ModerationService(repository=PostgresModerationRepository(engine))
        user, changed = await service.promote_admin_by_username(username)
    except (
        ModerationValidationError,
        ModerationGuardrailError,
        ModerationInfrastructureError,
        UserNotFoundError,
    ) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    finally:
        await engine.dispose()

    if changed:
        print(f"Promoted '{user.username}' to ADMIN.")
    else:
        print(f"User '{user.username}' is already an ADMIN.")
    return 0


async def _run_seed_demo(*, clean: bool) -> int:
    settings = get_settings()
    engine = create_async_db_engine(settings.database_url)
    cache = RedisPublicReadCache(redis_url=settings.redis_url)
    try:
        if clean:
            summary = await clean_demo_data(engine)
            await cache.invalidate_chapter_annotations()
            print(
                f"Removed demo records: {summary.users_removed} readers, "
                f"{summary.annotations_removed} annotations, "
                f"{summary.comments_removed} comments."
            )
        else:
            summary = await seed_demo_data(engine)
            await cache.invalidate_chapter_annotations()
            print(
                f"Seeded demo records: {summary.users_created} readers, "
                f"{summary.annotations_created} annotations, "
                f"{summary.comments_created} comments."
            )
    except Exception as exc:  # noqa: BLE001 - surface operational error cleanly
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    finally:
        await cache.close()
        await engine.dispose()
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.cli",
        description="Operational maintenance commands for Usher Library.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    promote_parser = subparsers.add_parser(
        "promote-admin",
        help="Promote an existing active reader to ADMIN and record an audit event.",
    )
    promote_parser.add_argument("username", help="Application username to promote.")

    seed_parser = subparsers.add_parser(
        "seed-demo",
        help="Idempotently populate (or --clean) curated literary demo annotations and comments.",
    )
    seed_parser.add_argument(
        "--clean",
        action="store_true",
        help="Remove only synthetic demo:* accounts, annotations, and comments.",
    )

    args = parser.parse_args(argv)
    if args.command == "promote-admin":
        return asyncio.run(_run_promote_admin(args.username))
    if args.command == "seed-demo":
        return asyncio.run(_run_seed_demo(clean=args.clean))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
