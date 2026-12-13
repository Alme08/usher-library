"""Integration test configuration.

These tests talk to a real PostgreSQL and Redis and are skipped unless
``USHER_RUN_INTEGRATION=1`` is set so default ``pytest -q`` stays
offline. The disposable stack runs outside ``docker compose`` via
``scripts/verify.sh database`` and never touches ``usher_postgres_data``.
"""

from __future__ import annotations

import os

import pytest

INTEGRATION_FLAG = "USHER_RUN_INTEGRATION"

_REASON = (
    "integration tests are skipped by default; set "
    f"{INTEGRATION_FLAG}=1 to enable them."
)


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Skip every test marked ``integration`` unless the opt-in flag is set.

    The suite is collected (so coverage and collection errors are
    surfaced) but the items are reported as skipped instead of failing
    when the disposable stack is not available — the developer's
    default run never depends on Docker.
    """
    if os.environ.get(INTEGRATION_FLAG) == "1":
        return
    skip_marker = pytest.mark.skip(reason=_REASON)
    for item in items:
        if "integration" in item.keywords:
            item.add_marker(skip_marker)
