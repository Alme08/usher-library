"""Backend startup entrypoint: wait for dependencies, migrate, ingest books, exec uvicorn.

Retries PostgreSQL and Redis probes with exponential backoff up to a
fixed total timeout. On timeout it raises `DependencyUnavailableError`
naming the failing dependency, logs a single structured error line, and
exits non-zero.

Once dependencies respond, it inspects PostgreSQL state and asks
`decideMigrationAction` whether to run `alembic upgrade head` (empty or
Alembic-managed database) or abort non-zero without touching data (user
tables present without `alembic_version`). After migrations succeed, it
runs idempotent canonical book ingestion with new-version publication
disabled so unexpected content drift aborts startup loudly rather than
mutating or versioning published text silently. Only then does it hand
off to uvicorn.

The wait helper accepts injectable `sleep` and `clock` callables so
tests run deterministically without sleeping.
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Final

# Imported eagerly here because ``app.domain.migration_guard`` only
# contains pure data classes and a literal-typed function (no I/O,
# no framework dependencies). Bringing the import to module level
# keeps ``_amain`` readable and lets type checkers resolve the
# return type of ``decideMigrationAction`` without a forward
# reference.
from app.domain.migration_guard import (
    DbState,
    decideMigrationAction,
)
from app.domain.startup_security import (
    InsecureProductionConfigError,
    StartupSecurityInputs,
    validate_production_security_config,
)

# A probe returns True when the dependency is reachable. Anything
# else (False, exception) is treated as "not ready yet".
Probe = Callable[[], Awaitable[bool]]


# A `SleepFn` is just `asyncio.sleep` typed for injection. Tests pass
# a recorder so they do not have to wait for real time.
SleepFn = Callable[[float], Awaitable[None]]


@dataclass(frozen=True)
class DependencyUnavailableError(Exception):
    """Raised when a dependency never became available.

    Attributes:
        dependency: Human-readable name of the dependency that never
            came up (e.g. ``"postgres"``) so startup logs identify it.
        attempts: Number of probe attempts performed before giving up.
        elapsed_seconds: Wall-clock time spent waiting.
        last_error: Optional stringified form of the last exception
            raised by the probe (or ``"probe returned False"`` when
            the probe declined without raising). Useful for debugging.
    """

    dependency: str
    attempts: int
    elapsed_seconds: float
    last_error: str | None

    def __str__(self) -> str:  # noqa: D401 - Exception __str__ override
        message = (
            f"dependency unavailable: {self.dependency} "
            f"(attempts={self.attempts}, elapsed={self.elapsed_seconds:.1f}s"
        )
        if self.last_error:
            message += f", last_error={self.last_error}"
        return message


# Defaults chosen so that with a 30s overall budget we get a useful
# schedule (0.5, 1, 2, 4, 8, capped at 5) without flooding the log
# during the typical Compose start window.
_DEFAULT_INITIAL_DELAY: Final[float] = 0.5
_DEFAULT_MAX_DELAY: Final[float] = 5.0
_DEFAULT_BACKOFF_FACTOR: Final[float] = 2.0


async def wait_for_dependency(
    name: str,
    probe: Probe,
    *,
    timeout_seconds: float,
    initial_delay: float = _DEFAULT_INITIAL_DELAY,
    max_delay: float = _DEFAULT_MAX_DELAY,
    backoff_factor: float = _DEFAULT_BACKOFF_FACTOR,
    sleep: SleepFn = asyncio.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> None:
    """Wait until ``probe()`` returns True.

    The probe is called repeatedly with exponential backoff between
    attempts. The function returns as soon as the probe reports
    success, and raises :class:`DependencyUnavailableError` if the
    probe never succeeds within ``timeout_seconds` of wall-clock
    time. The final scheduled delay is clamped to the remaining
    budget so the total wait never silently exceeds the cap.

    Args:
        name: Dependency identifier used in logs and error messages
            (e.g. ``"postgres"``).
        probe: Awaitable that returns ``True`` when the dependency is
            ready. Raising any exception is treated as "not ready".
        timeout_seconds: Total time budget for waiting.
        initial_delay: Delay before the second probe attempt.
        max_delay: Cap on the per-attempt delay.
        backoff_factor: Multiplicative growth factor between attempts.
        sleep: Awaitable used to wait between attempts; injected so
            tests can record the schedule without sleeping.
        clock: Callable returning the current monotonic time; injected
            so tests can drive the wait deterministically.

    Raises:
        DependencyUnavailableError: when the probe never reports
            success within ``timeout_seconds``.
    """
    if timeout_seconds <= 0:
        # Negative or zero budget cannot yield success; fail fast so
        # the entrypoint does not busy-loop.
        raise DependencyUnavailableError(
            dependency=name,
            attempts=0,
            elapsed_seconds=0.0,
            last_error="timeout_seconds must be positive",
        )

    start = clock()
    delay = initial_delay
    attempt = 0
    last_error: str | None = None

    while True:
        attempt += 1
        try:
            ok = await probe()
        except Exception as exc:  # noqa: BLE001 - intentionally broad
            last_error = f"{type(exc).__name__}: {exc}"
        else:
            if ok:
                return
            last_error = "probe returned False"

        elapsed = clock() - start
        if elapsed >= timeout_seconds:
            raise DependencyUnavailableError(
                dependency=name,
                attempts=attempt,
                elapsed_seconds=elapsed,
                last_error=last_error,
            )

        # Clamp the delay to the remaining budget so the loop never
        # overshoots the timeout on its very last sleep.
        remaining = max(timeout_seconds - elapsed, 0.0)
        await sleep(min(delay, remaining))

        delay = min(delay * backoff_factor, max_delay)


# ---------------------------------------------------------------------------
# Migration inspection and guard
# ---------------------------------------------------------------------------
#
# After the dependency probes succeed we know PostgreSQL is reachable,
# but we do not yet know whether the schema has been initialised. The
# migration guard (``app.domain.migration_guard.decideMigrationAction``)
# decides whether to apply migrations or abort:
#
#   1. ``_inspect_db_state`` queries ``pg_catalog`` via ``asyncpg`` for
#      ``alembic_version`` and any user tables.
#   2. ``_run_alembic_upgrade`` runs ``alembic.command.upgrade(cfg, "head")``
#      in a worker thread via ``asyncio.to_thread`` so the event loop
#      stays responsive.
#
# Both helpers are module-level so offline unit tests can patch them
# without a live PostgreSQL instance.


# SQL: check whether a table exists in the ``public`` schema. The
# query goes against ``pg_catalog`` so we do not depend on having
# access to any user tables.
_ALEMBIC_VERSION_EXISTS_SQL = (
    "SELECT EXISTS ("
    "  SELECT 1 FROM pg_catalog.pg_class c"
    "  JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace"
    "  WHERE c.relkind IN ('r', 'p')"
    "    AND c.relname = 'alembic_version'"
    "    AND n.nspname = 'public'"
    ")"
)

# SQL: count the *user* tables (i.e. everything except
# ``alembic_version``) in the ``public`` schema. The query is written
# against ``pg_catalog`` so it works even when the schema is empty.
_USER_TABLE_COUNT_SQL = (
    "SELECT COUNT(*) FROM pg_catalog.pg_class c"
    " JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace"
    " WHERE c.relkind IN ('r', 'p')"
    "   AND n.nspname = 'public'"
    "   AND c.relname <> 'alembic_version'"
)


# Repository layout: ``backend/alembic.ini`` sits next to ``app/`` and
# ``tests/``. Resolving it relative to this file keeps the entrypoint
# runnable from any working directory, which matters for the
# ``python -m app.core.startup`` invocation in the Dockerfile.
_BACKEND_DIR: Final[Path] = Path(__file__).resolve().parent.parent.parent
_ALEMBIC_INI: Final[Path] = _BACKEND_DIR / "alembic.ini"


@dataclass(frozen=True)
class MigrationUpgradeError(Exception):
    """Raised when ``alembic upgrade head`` fails.

    Attributes:
        revision: The Alembic revision we tried to reach (always
            ``"head"`` in this entrypoint).
        last_error: The stringified form of the underlying exception
            raised by Alembic. Kept as a string so the entrypoint log
            can render it without re-raising.
    """

    revision: str
    last_error: str


async def _inspect_db_state(settings) -> DbState:
    """Read the database state consumed by the migration guard.

    Connects via ``asyncpg`` and runs two ``pg_catalog`` queries to
    detect ``alembic_version`` and user tables in ``public``.
    ``asyncpg`` is imported lazily so offline tests can import this
    module without a database driver.

    Args:
        settings: The application settings; used for the connection
            parameters (``postgres_host``/``postgres_port``/...).

    Returns:
        A ``DbState`` reflecting what ``alembic_version`` and user
        tables look like right now.

    Raises:
        asyncpg.PostgresError / OSError / asyncio.TimeoutError: when
            the database cannot be reached. The entrypoint treats
            these as "dependency unavailable: postgres", mirroring
            the existing dependency wait.
    """
    # Local import: the helper runs only inside the container, where
    # ``asyncpg`` is installed. Importing at module top would force
    # the offline test suite to depend on it.
    import asyncpg

    from app.infrastructure.database import build_asyncpg_connect_args

    dsn, connect_kwargs = build_asyncpg_connect_args(
        settings.database_url,
        timeout=settings.probe_timeout_seconds,
    )
    connection = await asyncpg.connect(dsn, **connect_kwargs)
    try:
        has_alembic_version = bool(
            await connection.fetchval(_ALEMBIC_VERSION_EXISTS_SQL)
        )
        user_table_count = int(
            await connection.fetchval(_USER_TABLE_COUNT_SQL)
        )
    finally:
        await connection.close()

    return DbState(
        hasAlembicVersion=has_alembic_version,
        hasUserTables=user_table_count > 0,
    )


def _run_alembic_upgrade(settings) -> None:
    """Synchronous wrapper around ``alembic upgrade head``.

    Builds an Alembic ``Config`` pointing at ``alembic.ini`` and runs
    ``upgrade head`` against the URL injected by ``env.py``. Raises
    :class:`MigrationUpgradeError` on failure so startup logs the cause
    and exits non-zero.

    Args:
        settings: Application settings (kept in signature for parity
            with other startup helpers).
    """
    # Imported lazily so offline tests do not require Alembic at import time.
    from alembic.config import Config

    from alembic import command

    try:
        cfg = Config(str(_ALEMBIC_INI))
        command.upgrade(cfg, "head")
    except Exception as exc:  # noqa: BLE001 - log full cause
        raise MigrationUpgradeError(
            revision="head",
            last_error=f"{type(exc).__name__}: {exc}",
        ) from exc


async def _run_book_ingestion(settings):
    """Run idempotent canonical book ingestion without silent version bumps."""
    from app.cli.ingest_books import run_ingest

    return await run_ingest(
        content_dir=Path(settings.content_dir),
        database_url=settings.database_url,
        redis_url=settings.redis_url,
        allow_new_version=False,
    )


async def _run_style_seeding(settings):
    """Seed canonical handwriting, ink, and paper styles idempotently."""
    from app.application.reader_profile_service import ReaderProfileService
    from app.infrastructure.database import create_async_db_engine
    from app.infrastructure.profile_repository import PostgresProfileRepository

    engine = create_async_db_engine(settings.database_url)
    try:
        service = ReaderProfileService(repository=PostgresProfileRepository(engine))
        return await service.seed_styles()
    finally:
        await engine.dispose()


logger = logging.getLogger("app.core.startup")


async def _probe_postgres_alive() -> bool:
    """Lightweight readiness probe used only at startup.

    The function intentionally mirrors :func:`check_postgres` from the
    infrastructure layer so the readiness signal matches what ``/health``
    would report. Any failure is converted into ``False``; the helper
    does not raise.
    """
    # Imported lazily so importing this module never requires
    # asyncpg/redis at test-collection time.
    from app.infrastructure.probes import check_postgres

    settings = _get_settings_or_cached()
    result = await check_postgres(settings)
    return result.ok


async def _probe_redis_alive() -> bool:
    """Lightweight readiness probe used only at startup (see above)."""
    from app.infrastructure.probes import check_redis

    settings = _get_settings_or_cached()
    result = await check_redis(settings)
    return result.ok


def _get_settings_or_cached():
    """Return the cached `Settings` instance, falling back to a fresh one.

    The wrapper exists so test suites that monkey-patch environment
    variables between imports still see the patched values.
    """
    from app.core.config import get_settings

    get_settings.cache_clear()  # type: ignore[attr-defined]
    return get_settings()


async def _wait_for_all(settings) -> None:
    """Wait for PostgreSQL and Redis with the configured schedule.

    Raises:
        DependencyUnavailableError: when any dependency never comes
            up. The error identifies the dependency by name and
            records the last observed failure cause.
    """
    await wait_for_dependency(
        "postgres",
        _probe_postgres_alive,
        timeout_seconds=settings.startup_timeout_seconds,
        initial_delay=settings.startup_initial_delay,
        max_delay=settings.startup_max_delay,
        backoff_factor=settings.startup_backoff_factor,
    )
    await wait_for_dependency(
        "redis",
        _probe_redis_alive,
        timeout_seconds=settings.startup_timeout_seconds,
        initial_delay=settings.startup_initial_delay,
        max_delay=settings.startup_max_delay,
        backoff_factor=settings.startup_backoff_factor,
    )


def _configure_logging() -> None:
    """Configure a minimal, line-oriented log format for container logs.

    The backend does not configure logging yet (it stays inside uvicorn
    once we hand off). This entrypoint needs to surface the
    "dependency unavailable" message clearly, which is why we configure
    logging here rather than relying on uvicorn's defaults.
    """
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )


def _exec_uvicorn(settings) -> None:
    """Replace the current process with uvicorn via ``os.execvp``.

    ``exec`` keeps PID 1 in the container, so Docker signals (SIGTERM
    from Compose on shutdown) reach uvicorn directly without an extra
    layer of signal forwarding.
    """
    args = [
        "uvicorn",
        "app.main:app",
        "--host",
        settings.backend_host,
        "--port",
        str(settings.backend_port),
        "--proxy-headers",
    ]
    logger.info("Starting uvicorn on %s:%s", settings.backend_host, settings.backend_port)
    os.execvp(args[0], args)


async def _amain() -> int:
    """Async entrypoint: wait for deps, decide migration, hand off to uvicorn.

    Returns the process exit code (0 on success, non-zero on failure).
    """
    settings = _get_settings_or_cached()
    try:
        validate_production_security_config(
            StartupSecurityInputs(
                app_origin=settings.app_origin,
                trust_proxy_headers=settings.trust_proxy_headers,
                session_cookie_secure=settings.session_cookie_secure,
                postgres_password=settings.postgres_password,
                database_url=settings.database_url,
                keycloak_client_secret=settings.keycloak_client_secret,
                oidc_issuer_url=settings.oidc_issuer_url,
                oidc_client_id=settings.oidc_client_id,
                oidc_client_secret=settings.oidc_client_secret,
            )
        )
    except InsecureProductionConfigError as exc:
        logger.error("refusing to start with insecure production configuration: %s", exc)
        return 7

    try:
        await _wait_for_all(settings)
    except DependencyUnavailableError as exc:
        # Log a single line naming the dependency and last observed error.
        logger.error(
            "dependency unavailable: %s after %.1fs (%d attempts); last_error=%s",
            exc.dependency,
            exc.elapsed_seconds,
            exc.attempts,
            exc.last_error,
        )
        return 1

    # Migration step: inspect database state and delegate decision to domain guard.
    db_state = await _inspect_db_state(settings)
    action = decideMigrationAction(db_state)

    if action == "abort":
        # User tables without Alembic history: refuse auto-migration and
        # instruct the operator how to baseline or reset safely.
        logger.error(
            "refusing to auto-migrate: database has user tables "
            "but no alembic_version; inspect the volume and either "
            "run 'alembic stamp head' to baseline the schema or "
            "drop the conflicting tables before restarting"
        )
        return 2

    if action == "apply":
        # Run Alembic in a worker thread so the synchronous driver
        # does not block the event loop. ``asyncio.to_thread`` keeps
        # the exception chain intact and lets the ``except`` branch
        # below observe the real cause.
        try:
            await asyncio.to_thread(_run_alembic_upgrade, settings)
        except MigrationUpgradeError as exc:
            logger.error(
                "migration failed: alembic upgrade %s; last_error=%s",
                exc.revision,
                exc.last_error,
            )
            return 3
        logger.info("migrations applied successfully")

    # ``action == "skip"`` falls through: migrations are already up to date.

    # Idempotent book ingestion: publish v1 on a clean database, skip when
    # unchanged, and abort loudly on content drift so published text is never
    # versioned silently at startup.
    from app.application.book_ingestion import ContentDriftError

    try:
        ingestion_results = await _run_book_ingestion(settings)
    except ContentDriftError as exc:
        logger.error("refusing to auto-ingest: %s", exc)
        return 4
    except Exception as exc:  # noqa: BLE001 - fail fast with clear diagnostic
        logger.error("book ingestion failed: %s: %s", type(exc).__name__, exc)
        return 5

    for result in ingestion_results:
        logger.info(
            "canonical book '%s': action=%s version=%d",
            result.slug,
            result.action,
            result.version_number,
        )

    try:
        seed_summary = await _run_style_seeding(settings)
    except Exception as exc:  # noqa: BLE001 - fail fast with clear diagnostic
        logger.error("style seeding failed: %s: %s", type(exc).__name__, exc)
        return 6

    logger.info(
        "reference styles seeded: handwriting_fonts=%d ink_styles=%d paper_textures=%d",
        seed_summary.handwriting_fonts,
        seed_summary.ink_styles,
        seed_summary.paper_textures,
    )

    _exec_uvicorn(settings)
    # `os.execvp` does not return on success, so the line below is
    # only reached if the exec itself fails.
    return 0


def main() -> int:
    """Synchronous entrypoint invoked by ``python -m app.core.startup``."""
    _configure_logging()
    return asyncio.run(_amain())


if __name__ == "__main__":
    sys.exit(main())
