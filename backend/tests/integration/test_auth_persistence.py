"""Integration tests for PostgreSQL user/audit persistence and Redis auth store.

Runs against the disposable PostgreSQL and Redis containers provisioned by
``scripts/verify.sh database`` (opt-in via ``USHER_RUN_INTEGRATION=1``).
Every test cleans up its inserted rows and Redis keys so the migration round
trip and sibling schema tests always observe a clean state.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
import sqlalchemy as sa

from app.application.auth_service import AuthInfrastructureError
from app.domain.auth import OidcIdentity, OidcLoginTransaction, SessionRecord
from app.infrastructure.database import create_async_db_engine
from app.infrastructure.session_store import RedisSessionStore
from app.infrastructure.user_repository import (
    PostgresUserRepository,
    audit_events_table,
    users_table,
)

pytestmark = pytest.mark.integration


def _require_env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        pytest.skip(f"{name} is not set; integration suite requires disposable services")
    return value


async def _cleanup_users(engine, subjects: list[str]) -> None:
    """Delete test audit events and users in reverse foreign-key order."""
    async with engine.begin() as conn:
        user_ids = list(
            (
                await conn.execute(
                    sa.select(users_table.c.id).where(
                        users_table.c.keycloak_subject.in_(subjects)
                    )
                )
            ).scalars()
        )
        if not user_ids:
            return
        await conn.execute(
            sa.delete(audit_events_table).where(
                sa.or_(
                    audit_events_table.c.actor_user_id.in_(user_ids),
                    audit_events_table.c.target_id.in_(user_ids),
                )
            )
        )
        await conn.execute(sa.delete(users_table).where(users_table.c.id.in_(user_ids)))


@pytest.mark.asyncio
async def test_postgres_user_provisioning_collision_and_audit_events() -> None:
    database_url = _require_env("DATABASE_URL")
    engine = create_async_db_engine(database_url)
    repo = PostgresUserRepository(engine)

    suffix = uuid4().hex[:8]
    sub_one = f"it-sub-1-{suffix}"
    sub_two = f"it-sub-2-{suffix}"
    shared_username = f"usher_{suffix}"

    try:
        first = await repo.provision_or_get_user(
            OidcIdentity(
                subject=sub_one,
                preferred_username=shared_username,
                display_name="Roderick Usher",
                email="roderick@example.test",
            )
        )
        assert first.role == "READER"
        assert first.status == "active"
        assert first.username == shared_username
        assert first.display_name == "Roderick Usher"

        # Repeated lookup by the same Keycloak subject is idempotent.
        again = await repo.provision_or_get_user(
            OidcIdentity(
                subject=sub_one,
                preferred_username="ignored-new-name",
                display_name="Ignored",
                email=None,
            )
        )
        assert again.id == first.id
        assert again.username == first.username

        # Distinct subject requesting the same preferred_username gets a safe suffix.
        second = await repo.provision_or_get_user(
            OidcIdentity(
                subject=sub_two,
                preferred_username=shared_username,
                display_name="Madeline Usher",
                email="madeline@example.test",
            )
        )
        assert second.id != first.id
        assert second.username != first.username
        assert second.username.startswith(f"{shared_username}_")
        assert second.role == "READER"
        assert second.status == "active"

        fetched = await repo.get_by_id(first.id)
        assert fetched == first

        await repo.record_audit_event(
            actor_user_id=first.id,
            action="auth.login_success",
            target_type="user",
            target_id=first.id,
            metadata={"method": "oidc_pkce"},
        )

        async with engine.connect() as conn:
            row = (
                await conn.execute(
                    sa.select(
                        audit_events_table.c.action,
                        audit_events_table.c.target_type,
                        audit_events_table.c.metadata,
                    ).where(audit_events_table.c.actor_user_id == first.id)
                )
            ).one()
            assert row.action == "auth.login_success"
            assert row.target_type == "user"
            assert row.metadata == {"method": "oidc_pkce"}
    finally:
        await _cleanup_users(engine, [sub_one, sub_two])
        await engine.dispose()


@pytest.mark.asyncio
async def test_redis_login_transaction_single_use_and_session_revocation() -> None:
    redis_url = _require_env("REDIS_URL")
    store = RedisSessionStore(redis_url=redis_url)
    now = datetime.now(UTC)
    user_id: UUID = uuid4()
    state = f"it-state-{uuid4().hex}"
    sid_one = f"it-sess-1-{uuid4().hex}"
    sid_two = f"it-sess-2-{uuid4().hex}"

    try:
        tx = OidcLoginTransaction(
            state=state,
            nonce="it-nonce-value",
            code_verifier="it-verifier-value",
            return_to="/books/the-fall-of-the-house-of-usher",
        )
        await store.save_login_transaction(tx, ttl_seconds=60)

        consumed = await store.consume_login_transaction(state)
        assert consumed is not None
        assert consumed.state == state
        assert consumed.nonce == "it-nonce-value"
        assert consumed.code_verifier == "it-verifier-value"
        assert consumed.return_to == "/books/the-fall-of-the-house-of-usher"

        # Atomic GETDEL guarantees replay returns None.
        assert await store.consume_login_transaction(state) is None

        s1 = SessionRecord(
            session_id=sid_one,
            user_id=user_id,
            csrf_token="csrf-1",
            created_at=now,
            expires_at=now + timedelta(minutes=30),
            absolute_expires_at=now + timedelta(days=7),
            id_token_hint="id-tok-1",
        )
        s2 = SessionRecord(
            session_id=sid_two,
            user_id=user_id,
            csrf_token="csrf-2",
            created_at=now,
            expires_at=now + timedelta(minutes=30),
            absolute_expires_at=now + timedelta(days=7),
            id_token_hint=None,
        )
        await store.save_session(s1, now=now)
        await store.save_session(s2, now=now)

        loaded = await store.get_session(sid_one)
        assert loaded is not None
        assert loaded.user_id == user_id
        assert loaded.csrf_token == "csrf-1"
        assert loaded.id_token_hint == "id-tok-1"

        revoked_count = await store.revoke_user_sessions(user_id)
        assert revoked_count == 2
        assert await store.get_session(sid_one) is None
        assert await store.get_session(sid_two) is None
    finally:
        await store.revoke_user_sessions(user_id)
        await store.close()


@pytest.mark.asyncio
async def test_redis_session_store_fails_closed_when_unreachable() -> None:
    store = RedisSessionStore(redis_url="redis://127.0.0.1:1/0")
    now = datetime.now(UTC)
    try:
        with pytest.raises(AuthInfrastructureError):
            await store.get_session("any-session-id")
        with pytest.raises(AuthInfrastructureError):
            await store.consume_login_transaction("any-state")
        with pytest.raises(AuthInfrastructureError):
            await store.save_session(
                SessionRecord(
                    session_id="sid",
                    user_id=uuid4(),
                    csrf_token="csrf",
                    created_at=now,
                    expires_at=now + timedelta(minutes=30),
                    absolute_expires_at=now + timedelta(hours=2),
                ),
                now=now,
            )
    finally:
        await store.close()
