"""PostgreSQL repository for administrative moderation and audit inspection."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, cast
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.exc import SQLAlchemyError

from app.application.moderation_service import ModerationInfrastructureError
from app.domain.annotations import AnnotationKind
from app.domain.auth import UserRole, UserStatus
from app.domain.comments import ModerationStatus
from app.domain.moderation import (
    AdminAnnotationSummary,
    AdminCommentSummary,
    AdminUserSummary,
    AuditEventSummary,
    CommentStatusFilter,
    ModerationGuardrailError,
    PaginatedResult,
    UserRoleFilter,
    UserStatusFilter,
    validate_user_role_change,
    validate_user_status_change,
)
from app.infrastructure.annotation_repository import annotations_table
from app.infrastructure.comment_repository import comments_table
from app.infrastructure.user_repository import audit_events_table, users_table

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine


_ADMIN_LOCK_SQL = sa.text("SELECT pg_advisory_xact_lock(hashtext('usher:admins'))")


def _row_to_comment_summary(row: Any) -> AdminCommentSummary:
    return AdminCommentSummary(
        id=row.id,
        annotation_id=row.annotation_id,
        body=row.body,
        moderation_status=cast(ModerationStatus, row.moderation_status),
        selected_text=row.selected_text,
        author_id=row.author_id,
        author_username=row.author_username,
        author_display_name=row.author_display_name,
        author_status=cast(UserStatus, row.author_status),
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _row_to_user_summary(row: Any) -> AdminUserSummary:
    return AdminUserSummary(
        id=row.id,
        username=row.username,
        display_name=row.display_name,
        role=cast(UserRole, row.role),
        status=cast(UserStatus, row.status),
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _admin_comment_select() -> sa.Select[Any]:
    return (
        sa.select(
            comments_table.c.id,
            comments_table.c.annotation_id,
            comments_table.c.body,
            comments_table.c.moderation_status,
            comments_table.c.created_at,
            comments_table.c.updated_at,
            annotations_table.c.selected_text,
            users_table.c.id.label("author_id"),
            users_table.c.username.label("author_username"),
            users_table.c.display_name.label("author_display_name"),
            users_table.c.status.label("author_status"),
        )
        .select_from(
            comments_table.join(
                annotations_table, comments_table.c.annotation_id == annotations_table.c.id
            ).join(users_table, comments_table.c.user_id == users_table.c.id)
        )
    )


def _admin_user_columns() -> tuple[Any, ...]:
    # Never select keycloak_subject for administrative API responses.
    return (
        users_table.c.id,
        users_table.c.username,
        users_table.c.display_name,
        users_table.c.role,
        users_table.c.status,
        users_table.c.created_at,
        users_table.c.updated_at,
    )


class PostgresModerationRepository:
    """Authoritative PostgreSQL adapter for ADMIN moderation queries and mutations."""

    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def list_comments(
        self,
        *,
        status_filter: CommentStatusFilter,
        limit: int,
        offset: int,
    ) -> PaginatedResult[AdminCommentSummary]:
        conditions: list[Any] = [
            comments_table.c.deleted_at.is_(None),
            comments_table.c.parent_comment_id.is_(None),
        ]
        if status_filter != "all":
            conditions.append(comments_table.c.moderation_status == status_filter)
        where_clause = sa.and_(*conditions)

        try:
            async with self._engine.connect() as conn:
                total = int(
                    (
                        await conn.execute(
                            sa.select(sa.func.count(comments_table.c.id)).where(where_clause)
                        )
                    ).scalar_one()
                )
                rows = (
                    await conn.execute(
                        _admin_comment_select()
                        .where(where_clause)
                        .order_by(comments_table.c.created_at.desc(), comments_table.c.id.desc())
                        .limit(limit)
                        .offset(offset)
                    )
                ).all()
        except (SQLAlchemyError, OSError, TimeoutError) as exc:
            raise ModerationInfrastructureError(
                f"admin comments query failed: {type(exc).__name__}"
            ) from exc

        return PaginatedResult(
            items=[_row_to_comment_summary(row) for row in rows],
            total=total,
            limit=limit,
            offset=offset,
        )

    async def set_comment_moderation_status(
        self,
        comment_id: UUID,
        *,
        moderation_status: ModerationStatus,
        updated_at: datetime,
    ) -> AdminCommentSummary | None:
        try:
            async with self._engine.begin() as conn:
                res = await conn.execute(
                    sa.update(comments_table)
                    .where(
                        sa.and_(
                            comments_table.c.id == comment_id,
                            comments_table.c.deleted_at.is_(None),
                        )
                    )
                    .values(moderation_status=moderation_status, updated_at=updated_at)
                    .returning(comments_table.c.id)
                )
                if res.first() is None:
                    return None
                row = (
                    await conn.execute(
                        _admin_comment_select().where(comments_table.c.id == comment_id)
                    )
                ).first()
        except (SQLAlchemyError, OSError, TimeoutError) as exc:
            raise ModerationInfrastructureError(
                f"comment moderation update failed: {type(exc).__name__}"
            ) from exc

        return _row_to_comment_summary(row) if row is not None else None

    async def list_annotations(
        self,
        *,
        limit: int,
        offset: int,
    ) -> PaginatedResult[AdminAnnotationSummary]:
        comment_authors = users_table.alias("cmt_authors")
        counts = (
            sa.select(
                comments_table.c.annotation_id.label("annotation_id"),
                sa.func.count(comments_table.c.id).label("comment_count"),
            )
            .select_from(
                comments_table.join(
                    comment_authors, comments_table.c.user_id == comment_authors.c.id
                )
            )
            .where(
                sa.and_(
                    comments_table.c.parent_comment_id.is_(None),
                    comments_table.c.deleted_at.is_(None),
                    comments_table.c.moderation_status == "visible",
                    comment_authors.c.status == "active",
                )
            )
            .group_by(comments_table.c.annotation_id)
            .subquery("admin_ann_comment_counts")
        )

        where_clause = annotations_table.c.deleted_at.is_(None)
        try:
            async with self._engine.connect() as conn:
                total = int(
                    (
                        await conn.execute(
                            sa.select(sa.func.count(annotations_table.c.id)).where(where_clause)
                        )
                    ).scalar_one()
                )
                rows = (
                    await conn.execute(
                        sa.select(
                            annotations_table.c.id,
                            annotations_table.c.paragraph_id,
                            annotations_table.c.kind,
                            annotations_table.c.selected_text,
                            annotations_table.c.body,
                            annotations_table.c.created_at,
                            annotations_table.c.updated_at,
                            users_table.c.id.label("author_id"),
                            users_table.c.username.label("author_username"),
                            users_table.c.display_name.label("author_display_name"),
                            users_table.c.status.label("author_status"),
                            sa.func.coalesce(counts.c.comment_count, 0).label("comment_count"),
                        )
                        .select_from(
                            annotations_table.join(
                                users_table, annotations_table.c.user_id == users_table.c.id
                            ).outerjoin(counts, annotations_table.c.id == counts.c.annotation_id)
                        )
                        .where(where_clause)
                        .order_by(
                            annotations_table.c.created_at.desc(),
                            annotations_table.c.id.desc(),
                        )
                        .limit(limit)
                        .offset(offset)
                    )
                ).all()
        except (SQLAlchemyError, OSError, TimeoutError) as exc:
            raise ModerationInfrastructureError(
                f"admin annotations query failed: {type(exc).__name__}"
            ) from exc

        items = [
            AdminAnnotationSummary(
                id=row.id,
                paragraph_id=row.paragraph_id,
                kind=cast(AnnotationKind, row.kind),
                selected_text=row.selected_text,
                body=row.body,
                author_id=row.author_id,
                author_username=row.author_username,
                author_display_name=row.author_display_name,
                author_status=cast(UserStatus, row.author_status),
                comment_count=int(row.comment_count or 0),
                created_at=row.created_at,
                updated_at=row.updated_at,
            )
            for row in rows
        ]
        return PaginatedResult(items=items, total=total, limit=limit, offset=offset)

    async def soft_delete_annotation(
        self,
        annotation_id: UUID,
        *,
        deleted_at: datetime,
    ) -> bool:
        try:
            async with self._engine.begin() as conn:
                res = await conn.execute(
                    sa.update(annotations_table)
                    .where(
                        sa.and_(
                            annotations_table.c.id == annotation_id,
                            annotations_table.c.deleted_at.is_(None),
                        )
                    )
                    .values(deleted_at=deleted_at, updated_at=deleted_at)
                    .returning(annotations_table.c.id)
                )
                return res.first() is not None
        except (SQLAlchemyError, OSError, TimeoutError) as exc:
            raise ModerationInfrastructureError(
                f"admin annotation delete failed: {type(exc).__name__}"
            ) from exc

    async def list_users(
        self,
        *,
        query: str | None,
        status_filter: UserStatusFilter,
        role_filter: UserRoleFilter,
        limit: int,
        offset: int,
    ) -> PaginatedResult[AdminUserSummary]:
        conditions: list[Any] = []
        if status_filter != "all":
            conditions.append(users_table.c.status == status_filter)
        if role_filter != "all":
            conditions.append(users_table.c.role == role_filter)
        if query:
            pattern = f"%{query}%"
            conditions.append(
                sa.or_(
                    users_table.c.username.ilike(pattern),
                    users_table.c.display_name.ilike(pattern),
                )
            )
        where_clause = sa.and_(*conditions) if conditions else sa.true()

        try:
            async with self._engine.connect() as conn:
                total = int(
                    (
                        await conn.execute(
                            sa.select(sa.func.count(users_table.c.id)).where(where_clause)
                        )
                    ).scalar_one()
                )
                rows = (
                    await conn.execute(
                        sa.select(*_admin_user_columns())
                        .where(where_clause)
                        .order_by(users_table.c.created_at.desc(), users_table.c.id.desc())
                        .limit(limit)
                        .offset(offset)
                    )
                ).all()
        except (SQLAlchemyError, OSError, TimeoutError) as exc:
            raise ModerationInfrastructureError(
                f"admin users query failed: {type(exc).__name__}"
            ) from exc

        return PaginatedResult(
            items=[_row_to_user_summary(row) for row in rows],
            total=total,
            limit=limit,
            offset=offset,
        )

    async def set_user_status(
        self,
        target_user_id: UUID,
        *,
        actor_user_id: UUID,
        next_status: UserStatus,
        updated_at: datetime,
    ) -> tuple[AdminUserSummary, UserStatus] | None:
        try:
            async with self._engine.begin() as conn:
                # Serialize admin-role/status transitions to guarantee >= 1 active ADMIN.
                await conn.execute(_ADMIN_LOCK_SQL)
                target = (
                    await conn.execute(
                        sa.select(*_admin_user_columns()).where(users_table.c.id == target_user_id)
                    )
                ).first()
                if target is None:
                    return None

                active_admin_count = int(
                    (
                        await conn.execute(
                            sa.select(sa.func.count(users_table.c.id)).where(
                                sa.and_(
                                    users_table.c.role == "ADMIN",
                                    users_table.c.status == "active",
                                )
                            )
                        )
                    ).scalar_one()
                )
                previous_status = cast(UserStatus, target.status)
                validate_user_status_change(
                    actor_user_id=actor_user_id,
                    target_user_id=target_user_id,
                    target_current_role=cast(UserRole, target.role),
                    target_current_status=previous_status,
                    next_status=next_status,
                    active_admin_count=active_admin_count,
                )

                updated_row = (
                    await conn.execute(
                        sa.update(users_table)
                        .where(users_table.c.id == target_user_id)
                        .values(status=next_status, updated_at=updated_at)
                        .returning(*_admin_user_columns())
                    )
                ).one()
        except ModerationGuardrailError:
            raise
        except (SQLAlchemyError, OSError, TimeoutError) as exc:
            raise ModerationInfrastructureError(
                f"user status update failed: {type(exc).__name__}"
            ) from exc

        return _row_to_user_summary(updated_row), previous_status

    async def set_user_role(
        self,
        target_user_id: UUID,
        *,
        actor_user_id: UUID,
        next_role: UserRole,
        updated_at: datetime,
    ) -> tuple[AdminUserSummary, UserRole] | None:
        try:
            async with self._engine.begin() as conn:
                await conn.execute(_ADMIN_LOCK_SQL)
                target = (
                    await conn.execute(
                        sa.select(*_admin_user_columns()).where(users_table.c.id == target_user_id)
                    )
                ).first()
                if target is None:
                    return None

                active_admin_count = int(
                    (
                        await conn.execute(
                            sa.select(sa.func.count(users_table.c.id)).where(
                                sa.and_(
                                    users_table.c.role == "ADMIN",
                                    users_table.c.status == "active",
                                )
                            )
                        )
                    ).scalar_one()
                )
                previous_role = cast(UserRole, target.role)
                validate_user_role_change(
                    actor_user_id=actor_user_id,
                    target_user_id=target_user_id,
                    target_current_role=previous_role,
                    target_current_status=cast(UserStatus, target.status),
                    next_role=next_role,
                    active_admin_count=active_admin_count,
                )

                updated_row = (
                    await conn.execute(
                        sa.update(users_table)
                        .where(users_table.c.id == target_user_id)
                        .values(role=next_role, updated_at=updated_at)
                        .returning(*_admin_user_columns())
                    )
                ).one()
        except ModerationGuardrailError:
            raise
        except (SQLAlchemyError, OSError, TimeoutError) as exc:
            raise ModerationInfrastructureError(
                f"user role update failed: {type(exc).__name__}"
            ) from exc

        return _row_to_user_summary(updated_row), previous_role

    async def promote_active_user_to_admin_by_username(
        self,
        username: str,
        *,
        updated_at: datetime,
    ) -> tuple[AdminUserSummary, UserRole] | None:
        try:
            async with self._engine.begin() as conn:
                await conn.execute(_ADMIN_LOCK_SQL)
                target = (
                    await conn.execute(
                        sa.select(*_admin_user_columns()).where(
                            sa.func.lower(users_table.c.username) == username.lower()
                        )
                    )
                ).first()
                if target is None:
                    return None
                if target.status != "active":
                    raise ModerationGuardrailError(
                        f"Cannot promote suspended user '{target.username}' to ADMIN."
                    )
                previous_role = cast(UserRole, target.role)
                if previous_role == "ADMIN":
                    return _row_to_user_summary(target), previous_role

                updated_row = (
                    await conn.execute(
                        sa.update(users_table)
                        .where(users_table.c.id == target.id)
                        .values(role="ADMIN", updated_at=updated_at)
                        .returning(*_admin_user_columns())
                    )
                ).one()
        except ModerationGuardrailError:
            raise
        except (SQLAlchemyError, OSError, TimeoutError) as exc:
            raise ModerationInfrastructureError(
                f"promote admin failed: {type(exc).__name__}"
            ) from exc

        return _row_to_user_summary(updated_row), previous_role

    async def list_audit_events(
        self,
        *,
        action_filter: str | None,
        limit: int,
        offset: int,
    ) -> PaginatedResult[AuditEventSummary]:
        actor_users = users_table.alias("actor_users")
        where_clause = (
            audit_events_table.c.action == action_filter if action_filter else sa.true()
        )
        try:
            async with self._engine.connect() as conn:
                total = int(
                    (
                        await conn.execute(
                            sa.select(sa.func.count(audit_events_table.c.id)).where(where_clause)
                        )
                    ).scalar_one()
                )
                rows = (
                    await conn.execute(
                        sa.select(
                            audit_events_table.c.id,
                            audit_events_table.c.actor_user_id,
                            actor_users.c.username.label("actor_username"),
                            audit_events_table.c.action,
                            audit_events_table.c.target_type,
                            audit_events_table.c.target_id,
                            audit_events_table.c.metadata,
                            audit_events_table.c.created_at,
                        )
                        .select_from(
                            audit_events_table.outerjoin(
                                actor_users,
                                audit_events_table.c.actor_user_id == actor_users.c.id,
                            )
                        )
                        .where(where_clause)
                        .order_by(
                            audit_events_table.c.created_at.desc(),
                            audit_events_table.c.id.desc(),
                        )
                        .limit(limit)
                        .offset(offset)
                    )
                ).all()
        except (SQLAlchemyError, OSError, TimeoutError) as exc:
            raise ModerationInfrastructureError(
                f"audit events query failed: {type(exc).__name__}"
            ) from exc

        items = [
            AuditEventSummary(
                id=row.id,
                actor_user_id=row.actor_user_id,
                actor_username=row.actor_username,
                action=row.action,
                target_type=row.target_type,
                target_id=row.target_id,
                metadata=dict(row.metadata) if isinstance(row.metadata, dict) else None,
                created_at=row.created_at,
            )
            for row in rows
        ]
        return PaginatedResult(items=items, total=total, limit=limit, offset=offset)

    async def record_audit_event(
        self,
        *,
        actor_user_id: UUID | None,
        action: str,
        target_type: str,
        target_id: UUID | None = None,
        metadata: dict[str, object] | None = None,
    ) -> None:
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
            raise ModerationInfrastructureError(
                f"audit event insert failed: {type(exc).__name__}"
            ) from exc
