"""FastAPI application factory.

The factory pattern lets tests instantiate an isolated application
with dependency overrides (see `tests/test_health_api.py`,
`tests/test_books_api.py`, and `tests/test_auth_api.py`). Production
entry points call `create_app()` to obtain the configured instance
and `uvicorn` runs it.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.admin import router as admin_router
from app.api.annotations import router as annotations_router
from app.api.auth import router as auth_router
from app.api.books import router as books_router
from app.api.comments import router as comments_router
from app.api.errors import register_error_handlers
from app.api.health import router as health_router
from app.api.middleware import SecurityAndObservabilityMiddleware
from app.api.styles import router as styles_router
from app.api.users import router as users_router


@asynccontextmanager
async def _lifespan(application: FastAPI) -> AsyncIterator[None]:
    """Dispose lazily created database, cache, session, and OIDC clients on shutdown."""
    try:
        yield
    finally:
        oidc_client = getattr(application.state, "oidc_client", None)
        if oidc_client is not None:
            await oidc_client.close()
        session_store = getattr(application.state, "session_store", None)
        if session_store is not None:
            await session_store.close()
        cache = getattr(application.state, "book_cache", None)
        if cache is not None:
            await cache.close()
        public_cache = getattr(application.state, "public_cache", None)
        if public_cache is not None:
            await public_cache.close()
        rate_limiter = getattr(application.state, "rate_limiter", None)
        if rate_limiter is not None:
            await rate_limiter.close()
        engine = getattr(application.state, "db_engine", None)
        if engine is not None:
            await engine.dispose()


def create_app() -> FastAPI:
    """Build and configure the FastAPI application.

    Routers and exception handlers are mounted explicitly here so the
    application's dependency graph stays auditable.
    """
    application = FastAPI(
        title="Usher Library API",
        version="0.1.0",
        lifespan=_lifespan,
    )
    application.add_middleware(SecurityAndObservabilityMiddleware)
    register_error_handlers(application)
    application.include_router(health_router)
    application.include_router(books_router)
    application.include_router(auth_router)
    application.include_router(styles_router)
    application.include_router(users_router)
    application.include_router(annotations_router)
    application.include_router(comments_router)
    application.include_router(admin_router)
    return application


# Module-level instance for `uvicorn app.main:app` in production. The
# factory above remains the source of truth; this binding just gives
# the ASGI server a stable import path.
app = create_app()
