"""Pure migration-guard domain function.

This module belongs to the ``domain`` layer and stays free of FastAPI,
SQLAlchemy, Alembic, and PostgreSQL imports. It decides how startup
should handle a database whose migration history is unknown:

* **Empty database** — no tables at all → ``"apply"`` so Alembic
  creates the initial schema.
* **Database with ``alembic_version``** — Alembic already manages it →
  ``"apply"`` so Alembic runs only pending revisions.
* **Database with user tables but no ``alembic_version``** — schema
  predates or bypassed Alembic → ``"abort"`` so startup logs a clear
  message and exits non-zero without touching existing data.

The ``"skip"`` literal is included for completeness to represent an
already-up-to-date state when inspected by infrastructure code.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


# A database state ready for the guard. The flags describe what the
# infrastructure layer has already observed about the live database.
@dataclass(frozen=True)
class DbState:
    """Snapshot of the database before the guard runs.

    Attributes:
        hasAlembicVersion: True when the ``alembic_version`` table
            exists in the current schema. ``True`` means Alembic has
            already been used against this database.
        hasUserTables: True when at least one table outside the
            Alembic bookkeeping tables (``alembic_version``) exists
            in the current schema. ``True`` means there is some
            application data in the database, regardless of whether
            Alembic knows about it.
    """

    hasAlembicVersion: bool
    hasUserTables: bool


# A migration action is one of three values. The infrastructure layer
# matches on it to decide whether to invoke ``alembic upgrade head``
# (apply), do nothing (skip) or refuse to start (abort).
MigrationAction = Literal["apply", "skip", "abort"]


def decideMigrationAction(dbState: DbState) -> MigrationAction:
    """Decide what the entrypoint should do with the database state.

    The rule:

    * Empty database (``hasUserTables=False``) → ``"apply"``.
      Typical first ``docker compose up`` against a fresh volume;
      Alembic creates the initial schema.
    * ``alembic_version`` present (``hasAlembicVersion=True``) →
      ``"apply"``. Alembic determines whether pending revisions exist
      and is a no-op when already at head.
    * User tables present *and* no Alembic history
      (``hasAlembicVersion=False`` and ``hasUserTables=True``) →
      ``"abort"``. Entrypoint logs a clear message and exits non-zero
      without modifying schema or data.

    Args:
        dbState: Snapshot of the database collected by the
            infrastructure layer.

    Returns:
        One of ``"apply"``, ``"skip"`` or ``"abort"``.
    """
    # Tables exist but Alembic has never recorded a revision: refuse
    # to start. This is the only "dangerous" state and the entire
    # reason the guard exists. Putting it first keeps the early-return
    # branch obvious to a reader skimming the code.
    if dbState.hasUserTables and not dbState.hasAlembicVersion:
        return "abort"

    # Everything else is a state Alembic can safely reason about:
    # either the database is empty (Alembic will create the schema)
    # or Alembic has been here before (Alembic will apply whatever is
    # still pending).
    return "apply"
