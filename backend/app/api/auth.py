"""Backend-mediated OIDC authentication endpoints and authorization dependencies.

Exposes:
- ``GET /auth/login``    -> initiates OIDC Authorization Code + PKCE (S256) flow
- ``GET /auth/callback`` -> verifies callback, provisions user, rotates session cookie
- ``GET /auth/me``       -> returns application user summary + session CSRF token
- ``POST /auth/logout``  -> revokes server-side session and clears cookie (CSRF protected)

Reusable dependencies ``get_current_user``, ``require_admin``, and
``require_csrf`` establish the server-side authorization boundary for all
protected application endpoints.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, status
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel

from app.api.rate_limit import RateLimiterDep, enforce_ip_rate_limit, enforce_rate_limit
from app.application.auth_service import (
    AuthenticationFailedError,
    AuthService,
    CsrfValidationError,
    ForbiddenError,
    ResolvedSession,
)
from app.core.config import Settings, get_settings
from app.domain.auth import (
    AuthenticatedUser,
    UserRole,
    UserStatus,
    is_admin_user,
    is_allowed_origin,
    verify_csrf_token,
)
from app.domain.rate_limit import RateLimitScope

router = APIRouter(prefix="/auth", tags=["auth"])

_NO_STORE_HEADERS = {"Cache-Control": "no-store"}


class AuthMeResponse(BaseModel):
    """Application-level identity response for ``GET /auth/me``.

    Intentionally excludes ``keycloak_subject``, OIDC tokens, and session IDs.
    """

    id: UUID
    username: str
    display_name: str
    role: UserRole
    status: UserStatus
    csrf_token: str


class LogoutResponse(BaseModel):
    """Response payload for ``POST /auth/logout``."""

    status: str
    logout_url: str | None


def get_auth_settings() -> Settings:
    """Resolve current settings (overridable in offline security tests)."""
    return get_settings()


def build_oidc_client(settings: Settings):
    """Instantiate GenericOidcClient when OIDC_ISSUER_URL is configured, else Keycloak."""
    from app.infrastructure.oidc_client import GenericOidcClient, KeycloakOidcClient

    generic_issuer = (settings.oidc_issuer_url or "").strip()
    if generic_issuer:
        return GenericOidcClient(
            issuer_url=generic_issuer,
            client_id=settings.oidc_client_id,
            client_secret=settings.oidc_client_secret,
            token_auth_method=settings.oidc_token_auth_method,
            end_session_endpoint_override=settings.oidc_end_session_endpoint,
            timeout_seconds=settings.oidc_timeout_seconds,
            discovery_ttl_seconds=settings.oidc_discovery_ttl_seconds,
        )
    return KeycloakOidcClient(
        realm=settings.keycloak_realm,
        public_url=settings.keycloak_public_url,
        internal_url=settings.keycloak_internal_url,
        client_id=settings.keycloak_client_id,
        client_secret=settings.keycloak_client_secret,
        timeout_seconds=settings.oidc_timeout_seconds,
    )


def get_auth_service(request: Request) -> AuthService:
    """Resolve or lazily initialize the ``AuthService`` on ``app.state``."""
    service: AuthService | None = getattr(request.app.state, "auth_service", None)
    if service is None:
        from app.infrastructure.database import create_async_db_engine
        from app.infrastructure.session_store import RedisSessionStore
        from app.infrastructure.user_repository import PostgresUserRepository

        settings = get_settings()
        engine = getattr(request.app.state, "db_engine", None)
        if engine is None:
            engine = create_async_db_engine(settings.database_url)
            request.app.state.db_engine = engine

        session_store = RedisSessionStore(
            redis_url=settings.redis_url,
            absolute_timeout_seconds=settings.session_absolute_timeout_seconds,
            timeout_seconds=settings.probe_timeout_seconds,
        )
        oidc_client = build_oidc_client(settings)
        service = AuthService(
            user_repository=PostgresUserRepository(engine),
            session_store=session_store,
            oidc_client=oidc_client,
            app_origin=settings.app_origin,
            idle_timeout_seconds=settings.session_idle_timeout_seconds,
            absolute_timeout_seconds=settings.session_absolute_timeout_seconds,
            login_state_ttl_seconds=settings.oidc_login_state_ttl_seconds,
        )
        request.app.state.session_store = session_store
        request.app.state.oidc_client = oidc_client
        request.app.state.auth_service = service
    return service


AuthSettingsDep = Annotated[Settings, Depends(get_auth_settings)]
AuthServiceDep = Annotated[AuthService, Depends(get_auth_service)]


async def get_resolved_session(
    request: Request,
    service: AuthServiceDep,
    settings: AuthSettingsDep,
) -> ResolvedSession:
    """Validate the opaque session cookie and resolve the authoritative user."""
    session_id = request.cookies.get(settings.session_cookie_name)
    return await service.resolve_session(session_id=session_id)


ResolvedSessionDep = Annotated[ResolvedSession, Depends(get_resolved_session)]


async def get_current_user(resolved: ResolvedSessionDep) -> AuthenticatedUser:
    """Return the authenticated, active ``AuthenticatedUser`` for protected routes."""
    return resolved.user


CurrentUserDep = Annotated[AuthenticatedUser, Depends(get_current_user)]


async def require_admin(user: CurrentUserDep) -> AuthenticatedUser:
    """Require an active user with the application ``ADMIN`` role."""
    if not is_admin_user(user):
        raise ForbiddenError("Administrator privileges are required.")
    return user


AdminUserDep = Annotated[AuthenticatedUser, Depends(require_admin)]


async def require_csrf(
    resolved: ResolvedSessionDep,
    settings: AuthSettingsDep,
    origin: Annotated[str | None, Header(alias="Origin")] = None,
    referer: Annotated[str | None, Header(alias="Referer")] = None,
    csrf_header: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
) -> ResolvedSession:
    """Enforce Origin/Referer allowlist and session-bound ``X-CSRF-Token`` validation."""
    if not is_allowed_origin(
        origin=origin,
        referer=referer,
        allowed_origins=(settings.app_origin,),
    ):
        raise CsrfValidationError("Request origin is not allowed.")
    if not verify_csrf_token(resolved.session.csrf_token, csrf_header):
        raise CsrfValidationError("Invalid or missing CSRF token.")
    return resolved


CsrfVerifiedSessionDep = Annotated[ResolvedSession, Depends(require_csrf)]


async def require_admin_csrf(resolved: CsrfVerifiedSessionDep) -> ResolvedSession:
    """Require both CSRF verification and an active application ``ADMIN`` role."""
    if not is_admin_user(resolved.user):
        raise ForbiddenError("Administrator privileges are required.")
    return resolved


AdminCsrfSessionDep = Annotated[ResolvedSession, Depends(require_admin_csrf)]


async def require_auth_rate_limit(
    request: Request,
    limiter: RateLimiterDep,
    settings: AuthSettingsDep,
) -> None:
    """Apply IP-keyed fail-closed rate limiting on OIDC login and callback endpoints."""
    await enforce_ip_rate_limit(
        request=request,
        limiter=limiter,
        settings=settings,
        scope="auth",
    )


AuthRateLimitDep = Annotated[None, Depends(require_auth_rate_limit)]


def make_user_rate_limit_dep(scope: RateLimitScope) -> Callable[..., Awaitable[None]]:
    """Build a CSRF-authenticated, user-keyed rate-limit dependency for ``scope``."""

    async def _dependency(
        resolved: CsrfVerifiedSessionDep,
        limiter: RateLimiterDep,
        settings: AuthSettingsDep,
    ) -> None:
        await enforce_rate_limit(
            limiter=limiter,
            settings=settings,
            scope=scope,
            subject=str(resolved.user.id),
        )

    return _dependency


AnnotationsRateLimitDep = Annotated[None, Depends(make_user_rate_limit_dep("annotations"))]
CommentsRateLimitDep = Annotated[None, Depends(make_user_rate_limit_dep("comments"))]
ProfileRateLimitDep = Annotated[None, Depends(make_user_rate_limit_dep("profile"))]


async def require_admin_rate_limit(
    resolved: AdminCsrfSessionDep,
    limiter: RateLimiterDep,
    settings: AuthSettingsDep,
) -> None:
    """Apply user-keyed fail-closed rate limiting on ADMIN moderation mutations."""
    await enforce_rate_limit(
        limiter=limiter,
        settings=settings,
        scope="admin",
        subject=str(resolved.user.id),
    )


AdminRateLimitDep = Annotated[None, Depends(require_admin_rate_limit)]


@router.get("/login")
async def login(
    service: AuthServiceDep,
    _rate_limit: AuthRateLimitDep,
    return_to: Annotated[str | None, Query()] = None,
) -> RedirectResponse:
    """Start OIDC Authorization Code + PKCE (S256) login and redirect to Keycloak."""
    authorization_url = await service.start_login(return_to=return_to)
    return RedirectResponse(
        url=authorization_url,
        status_code=status.HTTP_302_FOUND,
        headers=_NO_STORE_HEADERS,
    )


@router.get("/callback")
async def callback(
    request: Request,
    service: AuthServiceDep,
    settings: AuthSettingsDep,
    _rate_limit: AuthRateLimitDep,
    code: Annotated[str | None, Query()] = None,
    state: Annotated[str | None, Query()] = None,
    error: Annotated[str | None, Query()] = None,
) -> RedirectResponse:
    """Complete OIDC callback, rotate session cookie, and redirect to ``return_to``."""
    if error:
        await service.complete_callback(code=None, state=None)
        raise AuthenticationFailedError("Identity provider returned an error.")

    existing_session_id = request.cookies.get(settings.session_cookie_name)
    result = await service.complete_callback(
        code=code,
        state=state,
        existing_session_id=existing_session_id,
    )

    response = RedirectResponse(
        url=result.return_to,
        status_code=status.HTTP_302_FOUND,
        headers=_NO_STORE_HEADERS,
    )
    response.set_cookie(
        key=settings.session_cookie_name,
        value=result.session.session_id,
        max_age=settings.session_absolute_timeout_seconds,
        path="/",
        httponly=True,
        secure=settings.session_cookie_secure,
        samesite="lax",
    )
    return response


@router.get("/me", response_model=AuthMeResponse)
async def me(resolved: ResolvedSessionDep) -> JSONResponse:
    """Return the authenticated application user and session CSRF token."""
    user = resolved.user
    payload = AuthMeResponse(
        id=user.id,
        username=user.username,
        display_name=user.display_name,
        role=user.role,
        status=user.status,
        csrf_token=resolved.session.csrf_token,
    )
    return JSONResponse(
        status_code=status.HTTP_200_OK,
        content=payload.model_dump(mode="json"),
        headers=_NO_STORE_HEADERS,
    )


@router.post("/logout", response_model=LogoutResponse)
async def logout(
    resolved: CsrfVerifiedSessionDep,
    service: AuthServiceDep,
    settings: AuthSettingsDep,
) -> JSONResponse:
    """Revoke the server-side session and clear the browser session cookie."""
    logout_url = await service.logout(session=resolved.session)
    payload = LogoutResponse(status="logged_out", logout_url=logout_url)
    response = JSONResponse(
        status_code=status.HTTP_200_OK,
        content=payload.model_dump(mode="json"),
        headers=_NO_STORE_HEADERS,
    )
    response.delete_cookie(
        key=settings.session_cookie_name,
        path="/",
        httponly=True,
        secure=settings.session_cookie_secure,
        samesite="lax",
    )
    return response
