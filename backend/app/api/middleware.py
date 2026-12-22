"""ASGI middleware for X-Request-ID correlation, base HTTP security headers, and access logs."""

from __future__ import annotations

import logging
import time
from typing import Final

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.domain.rate_limit import resolve_request_id

logger = logging.getLogger("app.api.access")

_BASE_SECURITY_HEADERS: Final[tuple[tuple[bytes, bytes], ...]] = (
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"strict-origin-when-cross-origin"),
    (b"permissions-policy", b"camera=(), microphone=(), geolocation=(), payment=(), usb=()"),
)


def _extract_header(scope: Scope, name: bytes) -> str | None:
    for raw_key, raw_val in scope.get("headers", ()):
        if raw_key.lower() == name:
            try:
                return raw_val.decode("latin-1")
            except UnicodeDecodeError:
                return None
    return None


class SecurityAndObservabilityMiddleware:
    """Attach sanitized X-Request-ID, baseline security headers, and structured access logs.

    Logs only path (never query strings, cookies, tokens, or request bodies) so
    OIDC codes, session cookies, and CSRF tokens cannot leak into logs.
    """

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        request_id = resolve_request_id(_extract_header(scope, b"x-request-id"))
        state = scope.setdefault("state", {})
        state["request_id"] = request_id

        started = time.perf_counter()
        status_code = 500

        async def send_with_headers(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
                raw_headers = list(message.get("headers", ()))
                existing = {k.lower() for k, _ in raw_headers}

                raw_headers = [
                    (k, v) for k, v in raw_headers if k.lower() != b"x-request-id"
                ]
                raw_headers.append((b"x-request-id", request_id.encode("ascii")))

                for header_name, header_value in _BASE_SECURITY_HEADERS:
                    if header_name not in existing:
                        raw_headers.append((header_name, header_value))

                message = {**message, "headers": raw_headers}
            await send(message)

        try:
            await self._app(scope, receive, send_with_headers)
        finally:
            duration_ms = (time.perf_counter() - started) * 1000.0
            logger.info(
                "http_request request_id=%s method=%s path=%s status=%d duration_ms=%.2f",
                request_id,
                scope.get("method", "UNKNOWN"),
                scope.get("path", ""),
                status_code,
                duration_ms,
            )
