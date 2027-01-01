"""Offline API and negative security tests for ``/api/v1/admin/*`` endpoints."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from fastapi.testclient import TestClient

from app.api.admin import get_moderation_service
from app.api.auth import get_auth_service, get_auth_settings
from app.application.auth_service import AuthService
from app.application.moderation_service import (
    ModerationInfrastructureError,
    ModerationService,
)
from app.core.config import Settings
from app.domain.annotations import AnnotationKind
from app.domain.auth import (
    AuthenticatedUser,
    OidcIdentity,
    OidcLoginTransaction,
    SessionRecord,
    UserRole,
    UserStatus,
)
from app.domain.comments import ModerationStatus
from app.domain.moderation import (
    AdminAnnotationSummary,
    AdminCommentSummary,
    AdminUserSummary,
    AuditEventSummary,
    CommentStatusFilter,
    PaginatedResult,
    UserRoleFilter,
    UserStatusFilter,
    validate_user_role_change,
    validate_user_status_change,
)
from app.main import create_app


@dataclass
class _MemUser:
    id: UUID
    keycloak_subject: str
    username: str
    display_name: str
    role: UserRole
    status: UserStatus
    created_at: datetime
    updated_at: datetime


@dataclass
class _MemAnnotation:
    id: UUID
    paragraph_id: UUID
    user_id: UUID
    kind: AnnotationKind
    selected_text: str
    body: str | None
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None = None


@dataclass
class _MemComment:
    id: UUID
    annotation_id: UUID
    user_id: UUID
    body: str
    moderation_status: ModerationStatus
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None = None


@dataclass
class _MemAudit:
    id: UUID
    actor_user_id: UUID | None
    action: str
    target_type: str
    target_id: UUID | None
    metadata: dict[str, object] | None
    created_at: datetime


class _InMemoryModerationStore:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.users: dict[UUID, _MemUser] = {}
        self.annotations: dict[UUID, _MemAnnotation] = {}
        self.comments: dict[UUID, _MemComment] = {}
        self.audit_events: list[_MemAudit] = []
        self.revoked_users: list[UUID] = []
        self.invalidated_profiles: list[str] = []
        self.annotations_invalidations: int = 0
        self._now = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)

    def _check(self) -> None:
        if self.fail:
            raise ModerationInfrastructureError("db unavailable")

    def add_user(
        self,
        *,
        username: str,
        display_name: str,
        role: UserRole = "READER",
        status: UserStatus = "active",
    ) -> _MemUser:
        u = _MemUser(
            id=uuid4(),
            keycloak_subject=f"kc-secret-sub-{uuid4().hex[:8]}",
            username=username,
            display_name=display_name,
            role=role,
            status=status,
            created_at=self._now,
            updated_at=self._now,
        )
        self.users[u.id] = u
        return u

    def add_annotation(
        self,
        user_id: UUID,
        *,
        selected_text: str = "dull, dark, and soundless day",
        kind: AnnotationKind = "note",
        body: str | None = "Atmospheric opening.",
    ) -> _MemAnnotation:
        ann = _MemAnnotation(
            id=uuid4(),
            paragraph_id=uuid4(),
            user_id=user_id,
            kind=kind,
            selected_text=selected_text,
            body=body,
            created_at=self._now,
            updated_at=self._now,
        )
        self.annotations[ann.id] = ann
        return ann

    def add_comment(
        self,
        annotation_id: UUID,
        user_id: UUID,
        *,
        body: str = "A visible comment.",
        moderation_status: ModerationStatus = "visible",
    ) -> _MemComment:
        cmt = _MemComment(
            id=uuid4(),
            annotation_id=annotation_id,
            user_id=user_id,
            body=body,
            moderation_status=moderation_status,
            created_at=self._now,
            updated_at=self._now,
        )
        self.comments[cmt.id] = cmt
        return cmt

    def _to_user_summary(self, u: _MemUser) -> AdminUserSummary:
        return AdminUserSummary(
            id=u.id,
            username=u.username,
            display_name=u.display_name,
            role=u.role,
            status=u.status,
            created_at=u.created_at,
            updated_at=u.updated_at,
        )

    def _to_comment_summary(self, c: _MemComment) -> AdminCommentSummary:
        ann = self.annotations[c.annotation_id]
        u = self.users[c.user_id]
        return AdminCommentSummary(
            id=c.id,
            annotation_id=c.annotation_id,
            body=c.body,
            moderation_status=c.moderation_status,
            selected_text=ann.selected_text,
            author_id=u.id,
            author_username=u.username,
            author_display_name=u.display_name,
            author_status=u.status,
            created_at=c.created_at,
            updated_at=c.updated_at,
        )

    async def list_comments(
        self,
        *,
        status_filter: CommentStatusFilter,
        limit: int,
        offset: int,
    ) -> PaginatedResult[AdminCommentSummary]:
        self._check()
        rows = [
            c
            for c in self.comments.values()
            if c.deleted_at is None
            and (status_filter == "all" or c.moderation_status == status_filter)
        ]
        rows.sort(key=lambda c: (c.created_at, str(c.id)), reverse=True)
        items = [self._to_comment_summary(c) for c in rows[offset : offset + limit]]
        return PaginatedResult(items=items, total=len(rows), limit=limit, offset=offset)

    async def set_comment_moderation_status(
        self,
        comment_id: UUID,
        *,
        moderation_status: ModerationStatus,
        updated_at: datetime,
    ) -> AdminCommentSummary | None:
        self._check()
        c = self.comments.get(comment_id)
        if c is None or c.deleted_at is not None:
            return None
        c.moderation_status = moderation_status
        c.updated_at = updated_at
        return self._to_comment_summary(c)

    async def list_annotations(
        self,
        *,
        limit: int,
        offset: int,
    ) -> PaginatedResult[AdminAnnotationSummary]:
        self._check()
        rows = [a for a in self.annotations.values() if a.deleted_at is None]
        rows.sort(key=lambda a: (a.created_at, str(a.id)), reverse=True)
        items = []
        for a in rows[offset : offset + limit]:
            u = self.users[a.user_id]
            cnt = sum(
                1
                for c in self.comments.values()
                if c.annotation_id == a.id
                and c.deleted_at is None
                and c.moderation_status == "visible"
                and self.users[c.user_id].status == "active"
            )
            items.append(
                AdminAnnotationSummary(
                    id=a.id,
                    paragraph_id=a.paragraph_id,
                    kind=a.kind,
                    selected_text=a.selected_text,
                    body=a.body,
                    author_id=u.id,
                    author_username=u.username,
                    author_display_name=u.display_name,
                    author_status=u.status,
                    comment_count=cnt,
                    created_at=a.created_at,
                    updated_at=a.updated_at,
                )
            )
        return PaginatedResult(items=items, total=len(rows), limit=limit, offset=offset)

    async def soft_delete_annotation(
        self,
        annotation_id: UUID,
        *,
        deleted_at: datetime,
    ) -> bool:
        self._check()
        a = self.annotations.get(annotation_id)
        if a is None or a.deleted_at is not None:
            return False
        a.deleted_at = deleted_at
        a.updated_at = deleted_at
        return True

    async def list_users(
        self,
        *,
        query: str | None,
        status_filter: UserStatusFilter,
        role_filter: UserRoleFilter,
        limit: int,
        offset: int,
    ) -> PaginatedResult[AdminUserSummary]:
        self._check()
        rows = []
        for u in self.users.values():
            if status_filter != "all" and u.status != status_filter:
                continue
            if role_filter != "all" and u.role != role_filter:
                continue
            if query:
                ql = query.lower()
                if ql not in u.username.lower() and ql not in u.display_name.lower():
                    continue
            rows.append(u)
        rows.sort(key=lambda u: (u.created_at, str(u.id)), reverse=True)
        return PaginatedResult(
            items=[self._to_user_summary(u) for u in rows[offset : offset + limit]],
            total=len(rows),
            limit=limit,
            offset=offset,
        )

    def _active_admin_count(self) -> int:
        return sum(1 for u in self.users.values() if u.role == "ADMIN" and u.status == "active")

    async def set_user_status(
        self,
        target_user_id: UUID,
        *,
        actor_user_id: UUID,
        next_status: UserStatus,
        updated_at: datetime,
    ) -> tuple[AdminUserSummary, UserStatus] | None:
        self._check()
        u = self.users.get(target_user_id)
        if u is None:
            return None
        validate_user_status_change(
            actor_user_id=actor_user_id,
            target_user_id=target_user_id,
            target_current_role=u.role,
            target_current_status=u.status,
            next_status=next_status,
            active_admin_count=self._active_admin_count(),
        )
        prev = u.status
        u.status = next_status
        u.updated_at = updated_at
        return self._to_user_summary(u), prev

    async def set_user_role(
        self,
        target_user_id: UUID,
        *,
        actor_user_id: UUID,
        next_role: UserRole,
        updated_at: datetime,
    ) -> tuple[AdminUserSummary, UserRole] | None:
        self._check()
        u = self.users.get(target_user_id)
        if u is None:
            return None
        validate_user_role_change(
            actor_user_id=actor_user_id,
            target_user_id=target_user_id,
            target_current_role=u.role,
            target_current_status=u.status,
            next_role=next_role,
            active_admin_count=self._active_admin_count(),
        )
        prev = u.role
        u.role = next_role
        u.updated_at = updated_at
        return self._to_user_summary(u), prev

    async def promote_active_user_to_admin_by_username(
        self,
        username: str,
        *,
        updated_at: datetime,
    ) -> tuple[AdminUserSummary, UserRole] | None:
        self._check()
        for u in self.users.values():
            if u.username.lower() == username.lower():
                prev = u.role
                u.role = "ADMIN"
                u.updated_at = updated_at
                return self._to_user_summary(u), prev
        return None

    async def list_audit_events(
        self,
        *,
        action_filter: str | None,
        limit: int,
        offset: int,
    ) -> PaginatedResult[AuditEventSummary]:
        self._check()
        rows = [
            e
            for e in self.audit_events
            if action_filter is None or e.action == action_filter
        ]
        rows.sort(key=lambda e: (e.created_at, str(e.id)), reverse=True)
        items = [
            AuditEventSummary(
                id=e.id,
                actor_user_id=e.actor_user_id,
                actor_username=(
                    self.users[e.actor_user_id].username
                    if e.actor_user_id is not None and e.actor_user_id in self.users
                    else None
                ),
                action=e.action,
                target_type=e.target_type,
                target_id=e.target_id,
                metadata=e.metadata,
                created_at=e.created_at,
            )
            for e in rows[offset : offset + limit]
        ]
        return PaginatedResult(items=items, total=len(rows), limit=limit, offset=offset)

    async def record_audit_event(
        self,
        *,
        actor_user_id: UUID | None,
        action: str,
        target_type: str,
        target_id: UUID | None = None,
        metadata: dict[str, object] | None = None,
    ) -> None:
        self.audit_events.append(
            _MemAudit(
                id=uuid4(),
                actor_user_id=actor_user_id,
                action=action,
                target_type=target_type,
                target_id=target_id,
                metadata=metadata,
                created_at=datetime.now(UTC),
            )
        )

    async def invalidate_public_profile(self, username: str) -> None:
        self.invalidated_profiles.append(username)

    async def invalidate_chapter_annotations(self) -> None:
        self.annotations_invalidations += 1


class _AuthUsersAdapter:
    def __init__(self, store: _InMemoryModerationStore) -> None:
        self._store = store

    async def get_by_id(self, user_id: UUID) -> AuthenticatedUser | None:
        u = self._store.users.get(user_id)
        if u is None:
            return None
        return AuthenticatedUser(
            id=u.id,
            username=u.username,
            display_name=u.display_name,
            role=u.role,
            status=u.status,
        )

    async def provision_or_get_user(self, identity: OidcIdentity) -> AuthenticatedUser:
        raise NotImplementedError

    async def record_audit_event(self, **_kwargs: Any) -> None:
        return None


class _MemSessionStore:
    def __init__(self, store: _InMemoryModerationStore) -> None:
        self._store = store
        self.sessions: dict[str, SessionRecord] = {}

    async def save_login_transaction(self, tx: OidcLoginTransaction, *, ttl_seconds: int) -> None:
        return None

    async def consume_login_transaction(self, state: str) -> OidcLoginTransaction | None:
        return None

    async def save_session(self, session: SessionRecord, *, now: datetime) -> None:
        self.sessions[session.session_id] = session

    async def get_session(self, session_id: str) -> SessionRecord | None:
        return self.sessions.get(session_id)

    async def delete_session(self, session_id: str, *, user_id: UUID | None = None) -> None:
        self.sessions.pop(session_id, None)

    async def revoke_user_sessions(self, user_id: UUID) -> int:
        self._store.revoked_users.append(user_id)
        ids = [sid for sid, s in self.sessions.items() if s.user_id == user_id]
        for sid in ids:
            self.sessions.pop(sid, None)
        return len(ids)


class _DummyOidc:
    async def build_authorization_url(self, **_kwargs: Any) -> str:
        return "http://localhost:8080/auth"

    async def build_logout_url(self, **_kwargs: Any) -> str | None:
        return None

    async def exchange_code_and_verify_id_token(self, **_kwargs: Any) -> Any:
        raise NotImplementedError


def _make_harness():
    now = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
    store = _InMemoryModerationStore()
    sessions = _MemSessionStore(store)
    settings = Settings(
        app_origin="http://localhost:5173",
        session_cookie_secure=False,
        rate_limit_enabled=False,
    )
    auth_service = AuthService(
        user_repository=_AuthUsersAdapter(store),
        session_store=sessions,
        oidc_client=_DummyOidc(),
        app_origin=settings.app_origin,
        clock=lambda: now,
    )
    mod_service = ModerationService(
        repository=store,
        session_revoker=sessions,
        cache=store,
        clock=lambda: now,
    )

    app = create_app()
    app.dependency_overrides[get_auth_service] = lambda: auth_service
    app.dependency_overrides[get_auth_settings] = lambda: settings
    app.dependency_overrides[get_moderation_service] = lambda: mod_service
    client = TestClient(app, base_url="http://localhost:5173")

    def sign_in(user: _MemUser) -> dict[str, str]:
        sid = f"sid-{uuid4().hex}"
        csrf = f"csrf-{uuid4().hex}"
        sessions.sessions[sid] = SessionRecord(
            session_id=sid,
            user_id=user.id,
            csrf_token=csrf,
            created_at=now,
            expires_at=now + timedelta(minutes=30),
            absolute_expires_at=now + timedelta(days=7),
        )
        client.cookies.set("usher_session", sid)
        return {"Origin": "http://localhost:5173", "X-CSRF-Token": csrf}

    return client, store, sessions, sign_in


class TestModerationApiAndSecurity:
    def test_blocks_anonymous_readers_csrf_failures_and_suspended_admins(self) -> None:
        client, store, _sessions, sign_in = _make_harness()
        reader = store.add_user(username="reader1", display_name="Reader One", role="READER")
        admin = store.add_user(username="archivist", display_name="Archivist", role="ADMIN")
        ann = store.add_annotation(reader.id)
        cmt = store.add_comment(ann.id, reader.id)

        # Anonymous requests fail closed with 401.
        assert client.get("/api/v1/admin/users").status_code == 401
        assert client.get("/api/v1/admin/comments").status_code == 401
        assert client.get("/api/v1/admin/annotations").status_code == 401
        assert client.get("/api/v1/admin/audit-events").status_code == 401

        # Authenticated READER is forbidden from every admin read/mutation (403).
        reader_headers = sign_in(reader)
        assert client.get("/api/v1/admin/users").status_code == 403
        assert client.get("/api/v1/admin/comments").status_code == 403
        assert (
            client.patch(
                f"/api/v1/admin/comments/{cmt.id}/moderation",
                headers=reader_headers,
                json={"moderation_status": "hidden"},
            ).status_code
            == 403
        )
        assert (
            client.patch(
                f"/api/v1/admin/users/{reader.id}/role",
                headers=reader_headers,
                json={"role": "ADMIN"},
            ).status_code
            == 403
        )

        # ADMIN mutation without CSRF token or with foreign Origin -> 403 csrf_failed.
        admin_headers = sign_in(admin)
        bad_origin = client.patch(
            f"/api/v1/admin/comments/{cmt.id}/moderation",
            headers={
                "Origin": "https://evil.example",
                "X-CSRF-Token": admin_headers["X-CSRF-Token"],
            },
            json={"moderation_status": "hidden"},
        )
        assert bad_origin.status_code == 403
        assert bad_origin.json()["error"]["code"] == "csrf_failed"

        missing_csrf = client.patch(
            f"/api/v1/admin/comments/{cmt.id}/moderation",
            headers={"Origin": "http://localhost:5173"},
            json={"moderation_status": "hidden"},
        )
        assert missing_csrf.status_code == 403
        assert missing_csrf.json()["error"]["code"] == "csrf_failed"

        # Suspended ADMIN is blocked with 403 account_suspended and session revoked.
        admin.status = "suspended"
        susp_res = client.get("/api/v1/admin/users")
        assert susp_res.status_code == 403
        assert susp_res.json()["error"]["code"] == "account_suspended"

    def test_full_moderation_workflow_guardrails_session_revocation_and_no_secret_leak(
        self,
    ) -> None:
        client, store, sessions, sign_in = _make_harness()
        admin = store.add_user(username="archivist", display_name="Archivist", role="ADMIN")
        reader = store.add_user(username="roderick", display_name="Roderick Usher", role="READER")
        ann = store.add_annotation(reader.id)
        cmt = store.add_comment(ann.id, reader.id, body="Needs review.")

        # Give reader an active session so we can assert immediate revocation on suspend.
        sign_in(reader)
        assert any(s.user_id == reader.id for s in sessions.sessions.values())

        admin_headers = sign_in(admin)

        # Users list returns no-store and NEVER exposes keycloak_subject.
        users_res = client.get("/api/v1/admin/users?q=roderick")
        assert users_res.status_code == 200
        assert users_res.headers["cache-control"] == "no-store"
        body_users = users_res.json()
        assert body_users["total"] == 1
        assert body_users["items"][0]["username"] == "roderick"
        assert "keycloak_subject" not in body_users["items"][0]

        # Hide & restore comment -> invalidates annotations cache & audits reason.
        hide_res = client.patch(
            f"/api/v1/admin/comments/{cmt.id}/moderation",
            headers=admin_headers,
            json={"moderation_status": "hidden", "reason": "Off-topic spam."},
        )
        assert hide_res.status_code == 200
        assert hide_res.json()["moderation_status"] == "hidden"
        assert store.annotations_invalidations == 1

        hidden_only = client.get("/api/v1/admin/comments?status=hidden").json()
        assert [i["id"] for i in hidden_only["items"]] == [str(cmt.id)]

        restore_res = client.patch(
            f"/api/v1/admin/comments/{cmt.id}/moderation",
            headers=admin_headers,
            json={"moderation_status": "visible"},
        )
        assert restore_res.status_code == 200
        assert restore_res.json()["moderation_status"] == "visible"

        # Soft-delete annotation with reason.
        del_ann = client.request(
            "DELETE",
            f"/api/v1/admin/annotations/{ann.id}",
            headers=admin_headers,
            json={"reason": "Abusive margin note."},
        )
        assert del_ann.status_code == 200
        assert client.get("/api/v1/admin/annotations").json()["total"] == 0

        # Anti-lockout guardrails return 409 moderation_guardrail.
        self_susp = client.patch(
            f"/api/v1/admin/users/{admin.id}/status",
            headers=admin_headers,
            json={"status": "suspended"},
        )
        assert self_susp.status_code == 409
        assert self_susp.json()["error"]["code"] == "moderation_guardrail"

        self_demote = client.patch(
            f"/api/v1/admin/users/{admin.id}/role",
            headers=admin_headers,
            json={"role": "READER"},
        )
        assert self_demote.status_code == 409
        assert self_demote.json()["error"]["code"] == "moderation_guardrail"

        # Mass assignment and HTML reason rejected with 422.
        assert (
            client.patch(
                f"/api/v1/admin/users/{reader.id}/status",
                headers=admin_headers,
                json={"status": "suspended", "role": "ADMIN"},
            ).status_code
            == 422
        )
        assert (
            client.patch(
                f"/api/v1/admin/users/{reader.id}/status",
                headers=admin_headers,
                json={"status": "suspended", "reason": "<script>x</script>"},
            ).status_code
            == 422
        )

        # Suspend reader -> revokes active sessions, invalidates caches, audits event.
        susp_res = client.patch(
            f"/api/v1/admin/users/{reader.id}/status",
            headers=admin_headers,
            json={"status": "suspended", "reason": "Repeated harassment."},
        )
        assert susp_res.status_code == 200
        assert susp_res.json()["status"] == "suspended"
        assert not any(s.user_id == reader.id for s in sessions.sessions.values())
        assert "roderick" in store.invalidated_profiles

        # Reactivate and promote reader to ADMIN.
        react_res = client.patch(
            f"/api/v1/admin/users/{reader.id}/status",
            headers=admin_headers,
            json={"status": "active"},
        )
        assert react_res.status_code == 200
        promo_res = client.patch(
            f"/api/v1/admin/users/{reader.id}/role",
            headers=admin_headers,
            json={"role": "ADMIN", "reason": "Appointed co-moderator."},
        )
        assert promo_res.status_code == 200
        assert promo_res.json()["role"] == "ADMIN"

        # Audit events endpoint lists all recorded moderation actions cleanly.
        audit_res = client.get("/api/v1/admin/audit-events")
        assert audit_res.status_code == 200
        actions = [e["action"] for e in audit_res.json()["items"]]
        assert "comment.hidden" in actions
        assert "comment.restored" in actions
        assert "annotation.deleted" in actions
        assert "user.suspended" in actions
        assert "user.reactivated" in actions
        assert "user.role_changed" in actions

        # Nonexistent targets return 404 and DB outage fails closed with 503.
        assert (
            client.patch(
                f"/api/v1/admin/users/{uuid4()}/status",
                headers=admin_headers,
                json={"status": "suspended"},
            ).status_code
            == 404
        )
        store.fail = True
        assert client.get("/api/v1/admin/users").status_code == 503
