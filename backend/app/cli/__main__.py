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
from app.core.config import get_settings
from app.domain.moderation import ModerationGuardrailError, ModerationValidationError
from app.infrastructure.database import create_async_db_engine
from app.infrastructure.moderation_repository import PostgresModerationRepository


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

    args = parser.parse_args(argv)
    if args.command == "promote-admin":
        return asyncio.run(_run_promote_admin(args.username))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
