"""Application use cases for OIDC login, server-side sessions, and revocation."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol
from uuid import UUID

from app.domain.auth import (
    AuthenticatedUser,
    OidcIdentity,
    OidcLoginTransaction,
    SessionRecord,
    compute_pkce_s256_challenge,
    create_session_record,
    generate_opaque_token,
    generate_pkce_verifier,
    is_active_user,
    is_session_expired,
    refresh_session_expiry,
    sanitize_return_to,
)

logger = logging.getLogger("app.application.auth")


class AuthenticationFailedError(RuntimeError):
    """Raised when OIDC callback validation or code exchange fails."""


class UnauthenticatedError(RuntimeError):
    """Raised when a protected request lacks a valid active session."""


class AccountSuspendedError(RuntimeError):
    """Raised when an authenticated account is suspended."""


class ForbiddenError(RuntimeError):
    """Raised when an active user lacks permission for an action."""


class CsrfValidationError(RuntimeError):
    """Raised when an unsafe cookie-authenticated request fails CSRF validation."""


class AuthInfrastructureError(RuntimeError):
    """Raised when Keycloak, Redis, or PostgreSQL fails during an auth operation."""


@dataclass(frozen=True)
class VerifiedOidcTokens:
    """Verified identity extracted from Keycloak alongside server-only id_token hint."""

    identity: OidcIdentity
    id_token: str


@dataclass(frozen=True)
class LoginCompletionResult:
    """Outcome of a successful OIDC callback."""

    session: SessionRecord
    user: AuthenticatedUser
    return_to: str


@dataclass(frozen=True)
class ResolvedSession:
    """Validated server-side session paired with its authoritative PostgreSQL user."""

    session: SessionRecord
    user: AuthenticatedUser


class UserRepositoryPort(Protocol):
    """Authoritative PostgreSQL port for application users and append-only audit events."""

    async def get_by_id(self, user_id: UUID) -> AuthenticatedUser | None:
        """Load an application user by internal UUID."""

    async def provision_or_get_user(self, identity: OidcIdentity) -> AuthenticatedUser:
        """Resolve an existing user by keycloak_subject or provision a new active READER."""

    async def record_audit_event(
        self,
        *,
        actor_user_id: UUID | None,
        action: str,
        target_type: str,
        target_id: UUID | None = None,
        metadata: dict[str, object] | None = None,
    ) -> None:
        """Append a non-secret security audit event."""


class SessionStorePort(Protocol):
    """Fail-closed Redis port for short-lived OIDC transactions and server-side sessions."""

    async def save_login_transaction(
        self,
        tx: OidcLoginTransaction,
        *,
        ttl_seconds: int,
    ) -> None:
        """Persist a single-use OIDC login state transaction."""

    async def consume_login_transaction(self, state: str) -> OidcLoginTransaction | None:
        """Atomically fetch and delete a login transaction by state."""

    async def save_session(self, session: SessionRecord, *, now: datetime) -> None:
        """Persist or refresh a server-side session and index it under its user."""

    async def get_session(self, session_id: str) -> SessionRecord | None:
        """Fetch an active server-side session by opaque ID."""

    async def delete_session(self, session_id: str, *, user_id: UUID | None = None) -> None:
        """Delete a single session record."""

    async def revoke_user_sessions(self, user_id: UUID) -> int:
        """Revoke all active sessions belonging to ``user_id``."""


class OidcClientPort(Protocol):
    """Boundary encapsulating OIDC protocol interactions."""

    async def build_authorization_url(
        self,
        *,
        state: str,
        nonce: str,
        code_challenge: str,
        redirect_uri: str,
    ) -> str:
        """Build the provider browser authorization URL."""

    async def build_logout_url(
        self,
        *,
        post_logout_redirect_uri: str,
        id_token_hint: str | None = None,
    ) -> str | None:
        """Build the optional provider end-session URL (or None if unsupported)."""

    async def exchange_code_and_verify(
        self,
        *,
        code: str,
        code_verifier: str,
        expected_nonce: str,
        redirect_uri: str,
    ) -> VerifiedOidcTokens:
        """Exchange an authorization code and cryptographically verify the ID token."""


class AuthService:
    """Orchestrate backend-mediated OIDC authentication and server-side sessions."""

    def __init__(
        self,
        *,
        user_repository: UserRepositoryPort,
        session_store: SessionStorePort,
        oidc_client: OidcClientPort,
        app_origin: str,
        idle_timeout_seconds: int = 1800,
        absolute_timeout_seconds: int = 604800,
        login_state_ttl_seconds: int = 300,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._users = user_repository
        self._sessions = session_store
        self._oidc = oidc_client
        self._app_origin = app_origin.rstrip("/")
        self._idle_timeout_seconds = idle_timeout_seconds
        self._absolute_timeout_seconds = absolute_timeout_seconds
        self._login_state_ttl_seconds = login_state_ttl_seconds
        self._clock = clock

    @property
    def redirect_uri(self) -> str:
        return f"{self._app_origin}/auth/callback"

    @property
    def post_logout_redirect_uri(self) -> str:
        return f"{self._app_origin}/"

    async def _safe_audit(
        self,
        *,
        actor_user_id: UUID | None,
        action: str,
        target_type: str,
        target_id: UUID | None = None,
        metadata: dict[str, object] | None = None,
    ) -> None:
        try:
            await self._users.record_audit_event(
                actor_user_id=actor_user_id,
                action=action,
                target_type=target_type,
                target_id=target_id,
                metadata=metadata,
            )
        except Exception as exc:  # noqa: BLE001 - audit failure must never leak or mask auth result
            logger.warning("audit event '%s' could not be persisted: %s", action, exc)

    async def start_login(self, *, return_to: str | None = None) -> str:
        """Create a single-use PKCE+state+nonce transaction and return the Keycloak URL."""
        safe_return = sanitize_return_to(return_to)
        state = generate_opaque_token(32)
        nonce = generate_opaque_token(32)
        code_verifier = generate_pkce_verifier()
        code_challenge = compute_pkce_s256_challenge(code_verifier)

        tx = OidcLoginTransaction(
            state=state,
            nonce=nonce,
            code_verifier=code_verifier,
            return_to=safe_return,
        )
        await self._sessions.save_login_transaction(tx, ttl_seconds=self._login_state_ttl_seconds)
        return await self._oidc.build_authorization_url(
            state=state,
            nonce=nonce,
            code_challenge=code_challenge,
            redirect_uri=self.redirect_uri,
        )

    async def complete_callback(
        self,
        *,
        code: str | None,
        state: str | None,
        existing_session_id: str | None = None,
    ) -> LoginCompletionResult:
        """Validate OIDC callback, provision user, rotate session, and return login result."""
        if not code or not state:
            logger.warning("login_failure reason=missing_callback_parameters")
            await self._safe_audit(
                actor_user_id=None,
                action="auth.login_failure",
                target_type="auth",
                metadata={"reason": "missing_callback_parameters"},
            )
            raise AuthenticationFailedError("Missing OIDC authorization parameters.")

        tx = await self._sessions.consume_login_transaction(state)
        if tx is None:
            logger.warning("login_failure reason=invalid_or_reused_state")
            await self._safe_audit(
                actor_user_id=None,
                action="auth.login_failure",
                target_type="auth",
                metadata={"reason": "invalid_or_reused_state"},
            )
            raise AuthenticationFailedError("Invalid or expired login state.")

        try:
            verified = await self._oidc.exchange_code_and_verify(
                code=code,
                code_verifier=tx.code_verifier,
                expected_nonce=tx.nonce,
                redirect_uri=self.redirect_uri,
            )
        except AuthenticationFailedError as exc:
            logger.warning("login_failure reason=oidc_verification_failed")
            await self._safe_audit(
                actor_user_id=None,
                action="auth.login_failure",
                target_type="auth",
                metadata={"reason": "oidc_verification_failed"},
            )
            raise exc

        user = await self._users.provision_or_get_user(verified.identity)
        if not is_active_user(user):
            await self._sessions.revoke_user_sessions(user.id)
            logger.warning("login_failure user_id=%s reason=account_suspended", user.id)
            await self._safe_audit(
                actor_user_id=user.id,
                action="auth.login_failure",
                target_type="user",
                target_id=user.id,
                metadata={"reason": "account_suspended"},
            )
            raise AccountSuspendedError("This account has been suspended.")

        # Session fixation defense: always invalidate any pre-existing session before minting.
        if existing_session_id:
            await self._sessions.delete_session(existing_session_id)

        now = self._clock()
        session = create_session_record(
            user.id,
            now,
            idle_timeout_seconds=self._idle_timeout_seconds,
            absolute_timeout_seconds=self._absolute_timeout_seconds,
            id_token_hint=verified.id_token,
        )
        await self._sessions.save_session(session, now=now)

        logger.info("login_success user_id=%s role=%s", user.id, user.role)
        await self._safe_audit(
            actor_user_id=user.id,
            action="auth.login_success",
            target_type="user",
            target_id=user.id,
            metadata={"role": user.role},
        )
        return LoginCompletionResult(session=session, user=user, return_to=tx.return_to)

    async def resolve_session(self, *, session_id: str | None) -> ResolvedSession:
        """Validate a browser session cookie against Redis and authoritative PostgreSQL state."""
        if not session_id:
            raise UnauthenticatedError("Authentication is required.")

        session = await self._sessions.get_session(session_id)
        if session is None:
            raise UnauthenticatedError("Session is invalid or expired.")

        now = self._clock()
        if is_session_expired(session, now):
            await self._sessions.delete_session(session.session_id, user_id=session.user_id)
            raise UnauthenticatedError("Session has expired.")

        user = await self._users.get_by_id(session.user_id)
        if user is None:
            await self._sessions.delete_session(session.session_id, user_id=session.user_id)
            raise UnauthenticatedError("User account no longer exists.")

        if not is_active_user(user):
            await self.revoke_user_sessions(
                user.id,
                reason="account_suspended",
                actor_user_id=None,
            )
            raise AccountSuspendedError("This account has been suspended.")

        refreshed = refresh_session_expiry(
            session,
            now,
            idle_timeout_seconds=self._idle_timeout_seconds,
        )
        await self._sessions.save_session(refreshed, now=now)
        return ResolvedSession(session=refreshed, user=user)

    async def logout(self, *, session: SessionRecord) -> str | None:
        """Invalidate the server-side session and return an optional Keycloak logout URL."""
        await self._sessions.delete_session(session.session_id, user_id=session.user_id)
        logger.info("logout user_id=%s", session.user_id)
        await self._safe_audit(
            actor_user_id=session.user_id,
            action="auth.logout",
            target_type="user",
            target_id=session.user_id,
        )
        try:
            return await self._oidc.build_logout_url(
                post_logout_redirect_uri=self.post_logout_redirect_uri,
                id_token_hint=session.id_token_hint,
            )
        except Exception as exc:  # noqa: BLE001 - app logout must succeed even if provider fails
            logger.warning("provider logout URL unavailable: %s", exc)
            return None

    async def revoke_user_sessions(
        self,
        user_id: UUID,
        *,
        reason: str,
        actor_user_id: UUID | None = None,
    ) -> int:
        """Revoke every active session for ``user_id`` and record an audit event."""
        revoked = await self._sessions.revoke_user_sessions(user_id)
        logger.info("session_revoked user_id=%s count=%d reason=%s", user_id, revoked, reason)
        await self._safe_audit(
            actor_user_id=actor_user_id,
            action="auth.session_revoked",
            target_type="user",
            target_id=user_id,
            metadata={"reason": reason, "revoked_count": revoked},
        )
        return revoked
