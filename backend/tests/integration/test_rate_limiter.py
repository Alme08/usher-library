"""Integration tests for the atomic Lua RedisRateLimiter against a real Redis instance.

Runs inside ``scripts/verify.sh database`` (opt-in via ``USHER_RUN_INTEGRATION=1``).
"""

from __future__ import annotations

import os
from uuid import uuid4

import pytest

from app.domain.rate_limit import RateLimitPolicy
from app.infrastructure.rate_limiter import RedisRateLimiter

pytestmark = pytest.mark.integration


def _require_env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        pytest.skip(f"{name} is not set; integration suite requires disposable services")
    return value


@pytest.mark.asyncio
async def test_redis_rate_limiter_atomic_window_and_retry_after() -> None:
    redis_url = _require_env("REDIS_URL")
    limiter = RedisRateLimiter(redis_url=redis_url)
    policy = RateLimitPolicy(scope="auth", limit=3, window_seconds=30)
    subject_a = f"it-rl-a-{uuid4().hex[:8]}"
    subject_b = f"it-rl-b-{uuid4().hex[:8]}"

    try:
        for expected_count in (1, 2, 3):
            decision = await limiter.check(policy, subject_a)
            assert decision.allowed is True
            assert decision.current_count == expected_count
            assert 1 <= decision.retry_after_seconds <= 30

        blocked = await limiter.check(policy, subject_a)
        assert blocked.allowed is False
        assert blocked.current_count == 4
        assert 1 <= blocked.retry_after_seconds <= 30

        # Distinct subjects keep independent counters.
        other = await limiter.check(policy, subject_b)
        assert other.allowed is True
        assert other.current_count == 1
    finally:
        await limiter.reset_key(policy, subject_a)
        await limiter.reset_key(policy, subject_b)
        await limiter.close()
