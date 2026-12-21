"""Fail-closed Redis store for OIDC login transactions and server-side sessions.

Unlike the public book read cache (which fails open), authentication state must
fail closed whenever Redis is unreachable or returns errors so unverified
sessions are never accepted.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any
from uuid import UUID

from app.application.auth_service import AuthInfrastructureError
from app.domain.auth import (
    OidcLoginTransaction,
    SessionRecord,
    remaining_session_ttl_seconds,
)

logger = logging.getLogger("app.infrastructure.session_store")

_OIDC_KEY_PREFIX = "usher:auth:oidc:"
_SESSION_KEY_PREFIX = "usher:auth:session:"
_USER_SESSIONS_PREFIX = "usher:auth:user_sessions:"


def _oidc_key(state: str) -> str:
    return f"{_OIDC_KEY_PREFIX}{state}"


def _session_key(session_id: str) -> str:
    return f"{_SESSION_KEY_PREFIX}{session_id}"


def _user_sessions_key(user_id: UUID) -> str:
    return f"{_USER_SESSIONS_PREFIX}{user_id}"


class RedisSessionStore:
    """Async Redis adapter for single-use OIDC state and revocable sessions."""

    def __init__(
        self,
        *,
        redis_url: str,
        absolute_timeout_seconds: int = 604800,
        timeout_seconds: float = 1.0,
    ) -> None:
        self._redis_url = redis_url
        self._absolute_timeout_seconds = absolute_timeout_seconds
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

    async def save_login_transaction(
        self,
        tx: OidcLoginTransaction,
        *,
        ttl_seconds: int,
    ) -> None:
        payload = json.dumps(
            {
                "state": tx.state,
                "nonce": tx.nonce,
                "code_verifier": tx.code_verifier,
                "return_to": tx.return_to,
            },
            separators=(",", ":"),
        )
        try:
            await self._get_client().set(_oidc_key(tx.state), payload, ex=max(1, ttl_seconds))
        except Exception as exc:  # noqa: BLE001 - fail closed on session store errors
            raise AuthInfrastructureError(
                f"failed to store OIDC login state: {type(exc).__name__}"
            ) from exc

    async def consume_login_transaction(self, state: str) -> OidcLoginTransaction | None:
        """Atomically read and delete a login state via ``GETDEL`` (single-use)."""
        try:
            raw = await self._get_client().getdel(_oidc_key(state))
        except Exception as exc:  # noqa: BLE001 - fail closed on session store errors
            raise AuthInfrastructureError(
                f"failed to consume OIDC login state: {type(exc).__name__}"
            ) from exc

        if raw is None:
            return None
        try:
            data = json.loads(raw)
            return OidcLoginTransaction(
                state=str(data["state"]),
                nonce=str(data["nonce"]),
                code_verifier=str(data["code_verifier"]),
                return_to=str(data["return_to"]),
            )
        except (KeyError, TypeError, ValueError, json.JSONDecodeError):
            logger.warning("corrupt OIDC login transaction discarded")
            return None

    async def save_session(self, session: SessionRecord, *, now: datetime) -> None:
        ttl = remaining_session_ttl_seconds(session, now)
        if ttl <= 0:
            await self.delete_session(session.session_id, user_id=session.user_id)
            return

        payload = json.dumps(
            {
                "session_id": session.session_id,
                "user_id": str(session.user_id),
                "csrf_token": session.csrf_token,
                "created_at": session.created_at.isoformat(),
                "expires_at": session.expires_at.isoformat(),
                "absolute_expires_at": session.absolute_expires_at.isoformat(),
                "id_token_hint": session.id_token_hint,
            },
            separators=(",", ":"),
        )
        try:
            client = self._get_client()
            user_key = _user_sessions_key(session.user_id)
            await client.set(_session_key(session.session_id), payload, ex=ttl)
            await client.sadd(user_key, session.session_id)
            await client.expire(user_key, self._absolute_timeout_seconds)
        except Exception as exc:  # noqa: BLE001 - fail closed on session store errors
            raise AuthInfrastructureError(
                f"failed to persist session: {type(exc).__name__}"
            ) from exc

    async def get_session(self, session_id: str) -> SessionRecord | None:
        try:
            raw = await self._get_client().get(_session_key(session_id))
        except Exception as exc:  # noqa: BLE001 - fail closed on session store errors
            raise AuthInfrastructureError(
                f"failed to read session: {type(exc).__name__}"
            ) from exc

        if raw is None:
            return None
        try:
            data = json.loads(raw)
            return SessionRecord(
                session_id=str(data["session_id"]),
                user_id=UUID(str(data["user_id"])),
                csrf_token=str(data["csrf_token"]),
                created_at=datetime.fromisoformat(str(data["created_at"])),
                expires_at=datetime.fromisoformat(str(data["expires_at"])),
                absolute_expires_at=datetime.fromisoformat(str(data["absolute_expires_at"])),
                id_token_hint=(
                    str(data["id_token_hint"]) if data.get("id_token_hint") is not None else None
                ),
            )
        except (KeyError, TypeError, ValueError, json.JSONDecodeError):
            logger.warning("corrupt session record rejected")
            return None

    async def delete_session(self, session_id: str, *, user_id: UUID | None = None) -> None:
        try:
            client = self._get_client()
            await client.delete(_session_key(session_id))
            if user_id is not None:
                await client.srem(_user_sessions_key(user_id), session_id)
        except Exception as exc:  # noqa: BLE001 - fail closed on session store errors
            raise AuthInfrastructureError(
                f"failed to delete session: {type(exc).__name__}"
            ) from exc

    async def revoke_user_sessions(self, user_id: UUID) -> int:
        """Delete every active session indexed under ``user_id``."""
        user_key = _user_sessions_key(user_id)
        try:
            client = self._get_client()
            members = await client.smembers(user_key)
            keys = [_session_key(str(sid)) for sid in members]
            keys.append(user_key)
            if keys:
                await client.delete(*keys)
            return len(members)
        except Exception as exc:  # noqa: BLE001 - fail closed on session store errors
            raise AuthInfrastructureError(
                f"failed to revoke user sessions: {type(exc).__name__}"
            ) from exc

    async def close(self) -> None:
        if self._client is not None:
            try:
                await self._client.aclose()
            except Exception as exc:  # noqa: BLE001 - best-effort shutdown cleanup
                logger.warning("redis session store close failed: %s", exc)
            finally:
                self._client = None
