"""FastAPI rate-limiter provider and scope enforcement helpers (zero auth import cycle)."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Request

from app.core.config import Settings, get_settings
from app.domain.rate_limit import RateLimitPolicy, RateLimitScope, extract_client_ip
from app.infrastructure.rate_limiter import (
    RateLimiterPort,
    RateLimitExceededError,
    RedisRateLimiter,
)


def get_rate_limiter(request: Request) -> RateLimiterPort:
    """Resolve or lazily initialize the shared ``RedisRateLimiter`` on ``app.state``."""
    limiter: RateLimiterPort | None = getattr(request.app.state, "rate_limiter", None)
    if limiter is None:
        settings = get_settings()
        limiter = RedisRateLimiter(
            redis_url=settings.redis_url,
            timeout_seconds=settings.probe_timeout_seconds,
        )
        request.app.state.rate_limiter = limiter
    return limiter


RateLimiterDep = Annotated[RateLimiterPort, Depends(get_rate_limiter)]


def policy_for_scope(settings: Settings, scope: RateLimitScope) -> RateLimitPolicy:
    """Build the configured ``RateLimitPolicy`` for one operation scope."""
    limits: dict[RateLimitScope, int] = {
        "auth": settings.rate_limit_auth_max,
        "annotations": settings.rate_limit_annotations_max,
        "comments": settings.rate_limit_comments_max,
        "profile": settings.rate_limit_profile_max,
        "admin": settings.rate_limit_admin_max,
    }
    return RateLimitPolicy(
        scope=scope,
        limit=limits[scope],
        window_seconds=settings.rate_limit_window_seconds,
    )


async def enforce_rate_limit(
    *,
    limiter: RateLimiterPort,
    settings: Settings,
    scope: RateLimitScope,
    subject: str,
) -> None:
    """Check and enforce a configured rate-limit policy for ``subject``."""
    if not settings.rate_limit_enabled:
        return
    policy = policy_for_scope(settings, scope)
    decision = await limiter.check(policy, subject)
    if not decision.allowed:
        raise RateLimitExceededError(
            scope=scope,
            retry_after_seconds=decision.retry_after_seconds,
        )


async def enforce_ip_rate_limit(
    *,
    request: Request,
    limiter: RateLimiterPort,
    settings: Settings,
    scope: RateLimitScope,
) -> None:
    """Enforce an IP-keyed rate-limit policy honoring ``trust_proxy_headers``."""
    peer_host = request.client.host if request.client is not None else None
    client_ip = extract_client_ip(
        peer_host=peer_host,
        x_forwarded_for=request.headers.get("x-forwarded-for"),
        trust_proxy_headers=settings.trust_proxy_headers,
    )
    await enforce_rate_limit(limiter=limiter, settings=settings, scope=scope, subject=client_ip)
