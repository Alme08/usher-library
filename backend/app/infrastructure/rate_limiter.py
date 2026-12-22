"""Fail-closed atomic Redis rate limiter using an embedded Lua fixed-window script.

Uses a single Redis EVAL round-trip so counter increments and TTL expiration
execute atomically without leaving orphaned keys without expiration.
"""

from __future__ import annotations

import logging
from typing import Any, Final, Protocol

from app.domain.rate_limit import (
    RateLimitDecision,
    RateLimitPolicy,
    build_rate_limit_key,
    compute_retry_after_seconds,
)

logger = logging.getLogger("app.infrastructure.rate_limiter")

_ATOMIC_FIXED_WINDOW_LUA: Final[str] = """
local current = redis.call("INCR", KEYS[1])
if current == 1 then
    redis.call("PEXPIRE", KEYS[1], ARGV[1])
end
local pttl = redis.call("PTTL", KEYS[1])
if pttl < 0 then
    redis.call("PEXPIRE", KEYS[1], ARGV[1])
    pttl = tonumber(ARGV[1])
end
return {current, pttl}
"""


class RateLimitExceededError(Exception):
    """Raised when a subject exceeds the configured rate-limit quota."""

    def __init__(self, *, scope: str, retry_after_seconds: int) -> None:
        self.scope = scope
        self.retry_after_seconds = max(1, retry_after_seconds)
        super().__init__("Too many requests. Please slow down and try again shortly.")


class RateLimitInfrastructureError(Exception):
    """Raised when Redis is unavailable during a fail-closed rate-limit check."""


class RateLimiterPort(Protocol):
    async def check(self, policy: RateLimitPolicy, subject: str) -> RateLimitDecision: ...


class RedisRateLimiter:
    """Async Redis adapter enforcing atomic per-window rate limits (fail-closed)."""

    def __init__(self, *, redis_url: str, timeout_seconds: float = 1.0) -> None:
        self._redis_url = redis_url
        self._timeout_seconds = timeout_seconds
        self._client: Any | None = None

    def _get_client(self) -> Any:
        if self._client is None:
            import redis.asyncio as aioredis

            self._client = aioredis.from_url(
                self._redis_url,
                decode_responses=True,
                socket_connect_timeout=self._timeout_seconds,
                socket_timeout=self._timeout_seconds,
            )
        return self._client

    async def check(self, policy: RateLimitPolicy, subject: str) -> RateLimitDecision:
        """Increment and evaluate the subject's window counter atomically in Redis."""
        key = build_rate_limit_key(policy, subject)
        window_ms = max(1, policy.window_seconds) * 1000
        try:
            raw = await self._get_client().eval(
                _ATOMIC_FIXED_WINDOW_LUA,
                1,
                key,
                str(window_ms),
            )
            current_count = int(raw[0])
            pttl_ms = int(raw[1])
        except Exception as exc:  # noqa: BLE001 - security control must fail closed
            logger.error(
                "rate_limit_redis_failed scope=%s error=%s",
                policy.scope,
                type(exc).__name__,
            )
            raise RateLimitInfrastructureError(
                f"rate limit backend unavailable: {type(exc).__name__}"
            ) from exc

        retry_after = compute_retry_after_seconds(
            pttl_ms=pttl_ms,
            fallback_window_seconds=policy.window_seconds,
        )
        return RateLimitDecision(
            allowed=current_count <= policy.limit,
            current_count=current_count,
            limit=policy.limit,
            retry_after_seconds=retry_after,
        )

    async def reset_key(self, policy: RateLimitPolicy, subject: str) -> None:
        """Delete a specific rate-limit counter key (used by integration test cleanup)."""
        key = build_rate_limit_key(policy, subject)
        await self._get_client().delete(key)

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None
