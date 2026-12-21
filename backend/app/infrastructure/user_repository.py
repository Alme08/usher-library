"""PostgreSQL repository for application users and append-only audit events."""

from __future__ import annotations

import secrets
from datetime import UTC, datetime
from typing import TYPE_CHECKING, cast
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.application.auth_service import AuthInfrastructureError
from app.domain.auth import (
    AuthenticatedUser,
    OidcIdentity,
    UserRole,
    UserStatus,
    derive_display_name,
    derive_username_base,
    format_suffixed_username,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine

_metadata = sa.MetaData()

users_table = sa.Table(
    "users",
    _metadata,
    sa.Column(
        "id",
        postgresql.UUID(as_uuid=True),
        primary_key=True,
        server_default=sa.text("gen_random_uuid()"),
    ),
    sa.Column("keycloak_subject", sa.String(), nullable=False),
    sa.Column("username", sa.String(), nullable=False),
    sa.Column("display_name", sa.String(), nullable=False),
    sa.Column("role", sa.String(), nullable=False),
    sa.Column("status", sa.String(), nullable=False),
    sa.Column("handwriting_font_id", postgresql.UUID(as_uuid=True), nullable=True),
    sa.Column("ink_style_id", postgresql.UUID(as_uuid=True), nullable=True),
    sa.Column("paper_texture_id", postgresql.UUID(as_uuid=True), nullable=True),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
)

audit_events_table = sa.Table(
    "audit_events",
    _metadata,
    sa.Column(
        "id",
        postgresql.UUID(as_uuid=True),
        primary_key=True,
        server_default=sa.text("gen_random_uuid()"),
    ),
    sa.Column("actor_user_id", postgresql.UUID(as_uuid=True), nullable=True),
    sa.Column("action", sa.String(), nullable=False),
    sa.Column("target_type", sa.String(), nullable=False),
    sa.Column("target_id", postgresql.UUID(as_uuid=True), nullable=True),
    sa.Column("metadata", postgresql.JSONB(), nullable=True),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
)

_MAX_USERNAME_ATTEMPTS = 12


def _row_to_authenticated_user(row) -> AuthenticatedUser:
    return AuthenticatedUser(
        id=row.id,
        username=row.username,
        display_name=row.display_name,
        role=cast(UserRole, row.role),
        status=cast(UserStatus, row.status),
    )


class PostgresUserRepository:
    """Authoritative PostgreSQL adapter for application users and audit events."""

    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def get_by_id(self, user_id: UUID) -> AuthenticatedUser | None:
        """Load an application user by internal UUID; fail closed on DB outages."""
        try:
            async with self._engine.connect() as conn:
                stmt = sa.select(
                    users_table.c.id,
                    users_table.c.username,
                    users_table.c.display_name,
                    users_table.c.role,
                    users_table.c.status,
                ).where(users_table.c.id == user_id)
                row = (await conn.execute(stmt)).first()
        except (SQLAlchemyError, OSError, TimeoutError) as exc:
            raise AuthInfrastructureError(f"user lookup failed: {type(exc).__name__}") from exc

        return _row_to_authenticated_user(row) if row is not None else None

    async def provision_or_get_user(self, identity: OidcIdentity) -> AuthenticatedUser:
        """Resolve an existing user by ``keycloak_subject`` or create an active ``READER``.

        Uses a transaction-scoped advisory lock per ``keycloak_subject`` to
        prevent duplicate provisioning races and SAVEPOINT retries to resolve
        ``UNIQUE(username)`` collisions cleanly.
        """
        base_username = derive_username_base(identity)
        now = datetime.now(UTC)

        try:
            async with self._engine.begin() as conn:
                await conn.execute(
                    sa.text("SELECT pg_advisory_xact_lock(hashtext(:sub))"),
                    {"sub": identity.subject},
                )

                existing = (
                    await conn.execute(
                        sa.select(
                            users_table.c.id,
                            users_table.c.username,
                            users_table.c.display_name,
                            users_table.c.role,
                            users_table.c.status,
                        ).where(users_table.c.keycloak_subject == identity.subject)
                    )
                ).first()
                if existing is not None:
                    return _row_to_authenticated_user(existing)

                for attempt in range(_MAX_USERNAME_ATTEMPTS):
                    candidate = (
                        base_username
                        if attempt == 0
                        else format_suffixed_username(base_username, secrets.token_hex(3))
                    )
                    display_name = derive_display_name(identity, candidate)
                    try:
                        async with conn.begin_nested():
                            inserted = (
                                await conn.execute(
                                    sa.insert(users_table)
                                    .values(
                                        keycloak_subject=identity.subject,
                                        username=candidate,
                                        display_name=display_name,
                                        role="READER",
                                        status="active",
                                        created_at=now,
                                        updated_at=now,
                                    )
                                    .returning(
                                        users_table.c.id,
                                        users_table.c.username,
                                        users_table.c.display_name,
                                        users_table.c.role,
                                        users_table.c.status,
                                    )
                                )
                            ).one()
                            return _row_to_authenticated_user(inserted)
                    except IntegrityError:
                        # Retry with a fresh random suffix on username collision.
                        continue

                raise AuthInfrastructureError("could not allocate a unique username")
        except AuthInfrastructureError:
            raise
        except (SQLAlchemyError, OSError, TimeoutError) as exc:
            raise AuthInfrastructureError(
                f"user provisioning failed: {type(exc).__name__}"
            ) from exc

    async def record_audit_event(
        self,
        *,
        actor_user_id: UUID | None,
        action: str,
        target_type: str,
        target_id: UUID | None = None,
        metadata: dict[str, object] | None = None,
    ) -> None:
        """Append an immutable security event to ``audit_events``."""
        now = datetime.now(UTC)
        try:
            async with self._engine.begin() as conn:
                await conn.execute(
                    sa.insert(audit_events_table).values(
                        actor_user_id=actor_user_id,
                        action=action,
                        target_type=target_type,
                        target_id=target_id,
                        metadata=metadata,
                        created_at=now,
                    )
                )
        except (SQLAlchemyError, OSError, TimeoutError) as exc:
            raise AuthInfrastructureError(f"audit write failed: {type(exc).__name__}") from exc
