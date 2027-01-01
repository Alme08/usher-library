"""Offline API and negative security tests for flat annotation comment endpoints."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from fastapi.testclient import TestClient

from app.api.auth import get_auth_service, get_auth_settings
from app.api.comments import get_comment_service
from app.application.auth_service import AuthService
from app.application.comment_service import (
    CommentInfrastructureError,
    CommentService,
    CommentWithOwner,
)
from app.core.config import Settings
from app.domain.auth import (
    AuthenticatedUser,
    OidcIdentity,
    OidcLoginTransaction,
    SessionRecord,
    UserRole,
    UserStatus,
)
from app.domain.comments import (
    CommentAuthor,
    CommentItem,
    ModerationStatus,
    RawCommentRow,
)
from app.domain.reader_profile import StyleOption
from app.main import create_app


@dataclass
class _MemUser:
    id: UUID
    username: str
    display_name: str
    role: UserRole
    status: UserStatus
    ink_style: StyleOption | None = None


@dataclass
class _MemAnnotation:
    id: UUID
    user_id: UUID
    deleted: bool = False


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
    parent_comment_id: UUID | None = None


class _InMemoryCommentStore:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.users: dict[UUID, _MemUser] = {}
        self.annotations: dict[UUID, _MemAnnotation] = {}
        self.comments: dict[UUID, _MemComment] = {}
        self.audit_events: list[dict[str, object]] = []
        self._tick = 0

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
            username=username,
            display_name=display_name,
            role=role,
            status=status,
            ink_style=StyleOption(
                id=uuid4(),
                slug="prussian-blue",
                display_name="Prussian Blue",
                asset_path="/styles/ink/prussian-blue",
            ),
        )
        self.users[u.id] = u
        return u

    def add_annotation(self, user_id: UUID, *, deleted: bool = False) -> _MemAnnotation:
        ann = _MemAnnotation(id=uuid4(), user_id=user_id, deleted=deleted)
        self.annotations[ann.id] = ann
        return ann

    def _author(self, user_id: UUID) -> CommentAuthor:
        u = self.users[user_id]
        return CommentAuthor(
            username=u.username,
            display_name=u.display_name,
            ink_style=u.ink_style,
        )

    def _to_item(self, c: _MemComment) -> CommentItem:
        return CommentItem(
            id=c.id,
            annotation_id=c.annotation_id,
            body=c.body,
            created_at=c.created_at,
            updated_at=c.updated_at,
            author=self._author(c.user_id),
        )

    async def annotation_is_publicly_active(self, annotation_id: UUID) -> bool:
        if self.fail:
            raise CommentInfrastructureError("db down")
        ann = self.annotations.get(annotation_id)
        if ann is None or ann.deleted:
            return False
        return self.users[ann.user_id].status == "active"

    async def list_raw_comments_for_annotation(
        self,
        annotation_id: UUID,
    ) -> list[RawCommentRow]:
        if self.fail:
            raise CommentInfrastructureError("db down")
        rows = [
            RawCommentRow(
                id=c.id,
                annotation_id=c.annotation_id,
                parent_comment_id=c.parent_comment_id,
                body=c.body,
                moderation_status=c.moderation_status,
                created_at=c.created_at,
                updated_at=c.updated_at,
                deleted_at=c.deleted_at,
                author_active=self.users[c.user_id].status == "active",
                author=self._author(c.user_id),
            )
            for c in self.comments.values()
            if c.annotation_id == annotation_id and c.parent_comment_id is None
        ]
        rows.sort(key=lambda r: (r.created_at, str(r.id)))
        return rows

    async def create_comment(
        self,
        *,
        annotation_id: UUID,
        user_id: UUID,
        body: str,
        now: datetime,
    ) -> CommentItem:
        if self.fail:
            raise CommentInfrastructureError("db down")
        self._tick += 1
        ts = now + timedelta(seconds=self._tick)
        c = _MemComment(
            id=uuid4(),
            annotation_id=annotation_id,
            user_id=user_id,
            body=body,
            moderation_status="visible",
            created_at=ts,
            updated_at=ts,
        )
        self.comments[c.id] = c
        return self._to_item(c)

    async def get_active_comment_with_owner(self, comment_id: UUID) -> CommentWithOwner | None:
        if self.fail:
            raise CommentInfrastructureError("db down")
        c = self.comments.get(comment_id)
        if c is None or c.deleted_at is not None:
            return None
        return CommentWithOwner(
            comment=self._to_item(c),
            owner_user_id=c.user_id,
            moderation_status=c.moderation_status,
        )

    async def update_comment_body(
        self,
        comment_id: UUID,
        *,
        body: str,
        updated_at: datetime,
    ) -> CommentItem | None:
        if self.fail:
            raise CommentInfrastructureError("db down")
        c = self.comments.get(comment_id)
        if c is None or c.deleted_at is not None or c.moderation_status != "visible":
            return None
        c.body = body
        c.updated_at = updated_at
        return self._to_item(c)

    async def soft_delete_comment(self, comment_id: UUID, *, deleted_at: datetime) -> bool:
        if self.fail:
            raise CommentInfrastructureError("db down")
        c = self.comments.get(comment_id)
        if c is None or c.deleted_at is not None:
            return False
        c.deleted_at = deleted_at
        c.updated_at = deleted_at
        return True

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
            {
                "actor_user_id": actor_user_id,
                "action": action,
                "target_type": target_type,
                "target_id": target_id,
                "metadata": metadata,
            }
        )


class _AuthUserAdapter:
    def __init__(self, store: _InMemoryCommentStore) -> None:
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

    async def record_audit_event(self, **_kwargs) -> None:
        return None


class _MemorySessionStore:
    def __init__(self) -> None:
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
        ids = [sid for sid, s in self.sessions.items() if s.user_id == user_id]
        for sid in ids:
            self.sessions.pop(sid, None)
        return len(ids)


class _DummyOidcClient:
    async def build_authorization_url(self, **_kwargs) -> str:
        return "http://localhost:8080/auth"

    async def build_logout_url(self, **_kwargs) -> str | None:
        return None

    async def exchange_code_and_verify_id_token(self, **_kwargs):
        raise NotImplementedError


def _make_harness(*, fail_db: bool = False):
    now = datetime(2026, 12, 22, 10, 0, tzinfo=UTC)
    store = _InMemoryCommentStore(fail=fail_db)
    sessions = _MemorySessionStore()
    settings = Settings(
        app_origin="http://localhost:5173",
        session_cookie_secure=False,
        rate_limit_enabled=False,
    )
    auth_service = AuthService(
        user_repository=_AuthUserAdapter(store),
        session_store=sessions,
        oidc_client=_DummyOidcClient(),
        app_origin=settings.app_origin,
        clock=lambda: now,
    )
    comment_service = CommentService(repository=store, clock=lambda: now)

    app = create_app()
    app.dependency_overrides[get_auth_service] = lambda: auth_service
    app.dependency_overrides[get_auth_settings] = lambda: settings
    app.dependency_overrides[get_comment_service] = lambda: comment_service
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

    return client, store, sign_in


class TestCommentsApiAndSecurity:
    def test_flat_comment_lifecycle_and_audit_events(self) -> None:
        client, store, sign_in = _make_harness()
        roderick = store.add_user(username="roderick", display_name="Roderick Usher")
        madeline = store.add_user(username="madeline", display_name="Madeline Usher")
        ann = store.add_annotation(roderick.id)

        rod_headers = sign_in(roderick)
        c1 = client.post(
            f"/api/v1/annotations/{ann.id}/comments",
            headers=rod_headers,
            json={"body": "This passage echoes the poem later in the tale."},
        )
        assert c1.status_code == 201
        first = c1.json()
        assert "parent_comment_id" not in first
        assert first["author"]["username"] == "roderick"
        assert first["author"]["ink_style"]["slug"] == "prussian-blue"

        # Madeline adds a second comment directly on the same annotation.
        mad_headers = sign_in(madeline)
        c2 = client.post(
            f"/api/v1/annotations/{ann.id}/comments",
            headers=mad_headers,
            json={"body": "Especially the stanza on the banners yellow."},
        )
        assert c2.status_code == 201
        second = c2.json()

        # Madeline edits her own comment.
        ed = client.patch(
            f"/api/v1/comments/{second['id']}",
            headers=mad_headers,
            json={"body": "Especially the Haunted Palace stanza."},
        )
        assert ed.status_code == 200
        assert ed.json()["body"] == "Especially the Haunted Palace stanza."

        # Public GET works without session cookie and returns a flat ascending list.
        client.cookies.clear()
        listing = client.get(f"/api/v1/annotations/{ann.id}/comments")
        assert listing.status_code == 200
        items = listing.json()["comments"]
        assert [i["id"] for i in items] == [first["id"], second["id"]]
        assert items[1]["body"] == "Especially the Haunted Palace stanza."

        # Deleting the first comment removes it cleanly without placeholders.
        rod_headers = sign_in(roderick)
        assert (
            client.delete(f"/api/v1/comments/{first['id']}", headers=rod_headers).status_code == 200
        )

        after_del = client.get(f"/api/v1/annotations/{ann.id}/comments").json()["comments"]
        assert [i["id"] for i in after_del] == [second["id"]]

        # Deleting the second comment leaves an empty list.
        mad_headers = sign_in(madeline)
        assert (
            client.delete(f"/api/v1/comments/{second['id']}", headers=mad_headers).status_code
            == 200
        )
        assert client.get(f"/api/v1/annotations/{ann.id}/comments").json()["comments"] == []

        assert [e["action"] for e in store.audit_events] == [
            "comment.created",
            "comment.created",
            "comment.updated",
            "comment.deleted",
            "comment.deleted",
        ]

    def test_negative_security_nested_reply_csrf_ownership_and_mass_assignment(
        self,
    ) -> None:
        client, store, sign_in = _make_harness()
        roderick = store.add_user(username="roderick", display_name="Roderick Usher")
        madeline = store.add_user(username="madeline", display_name="Madeline Usher")
        admin = store.add_user(username="archivist", display_name="Archivist", role="ADMIN")
        ann = store.add_annotation(roderick.id)

        # Anonymous cannot create/edit/delete.
        assert (
            client.post(
                f"/api/v1/annotations/{ann.id}/comments",
                headers={"Origin": "http://localhost:5173"},
                json={"body": "Anon"},
            ).status_code
            == 401
        )

        rod_headers = sign_in(roderick)

        # Missing CSRF / foreign Origin -> 403 csrf_failed.
        bad_csrf = client.post(
            f"/api/v1/annotations/{ann.id}/comments",
            headers={"Origin": "https://evil.example", "X-CSRF-Token": rod_headers["X-CSRF-Token"]},
            json={"body": "CSRF test"},
        )
        assert bad_csrf.status_code == 403
        assert bad_csrf.json()["error"]["code"] == "csrf_failed"

        # Mass assignment, nested parent_comment_id, and invalid HTML body -> 422.
        for bad_payload in (
            {"body": "Valid", "parent_comment_id": str(uuid4())},
            {"body": "Valid", "user_id": str(madeline.id)},
            {"body": "Valid", "moderation_status": "hidden"},
            {"body": "<script>x</script>"},
            {"body": "   "},
        ):
            res = client.post(
                f"/api/v1/annotations/{ann.id}/comments",
                headers=rod_headers,
                json=bad_payload,
            )
            assert res.status_code == 422

        created = client.post(
            f"/api/v1/annotations/{ann.id}/comments",
            headers=rod_headers,
            json={"body": "First comment."},
        ).json()

        # Editing a hidden comment returns 404.
        store.comments[UUID(created["id"])].moderation_status = "hidden"
        assert (
            client.patch(
                f"/api/v1/comments/{created['id']}",
                headers=rod_headers,
                json={"body": "Edit hidden"},
            ).status_code
            == 404
        )
        store.comments[UUID(created["id"])].moderation_status = "visible"

        # Another READER cannot edit or delete Roderick's comment -> 403 forbidden.
        mad_headers = sign_in(madeline)
        assert (
            client.patch(
                f"/api/v1/comments/{created['id']}",
                headers=mad_headers,
                json={"body": "Hijack"},
            ).status_code
            == 403
        )
        assert (
            client.delete(f"/api/v1/comments/{created['id']}", headers=mad_headers).status_code
            == 403
        )

        # ADMIN cannot edit another user's comment, but CAN soft-delete.
        admin_headers = sign_in(admin)
        assert (
            client.patch(
                f"/api/v1/comments/{created['id']}",
                headers=admin_headers,
                json={"body": "Admin edit"},
            ).status_code
            == 403
        )
        assert (
            client.delete(f"/api/v1/comments/{created['id']}", headers=admin_headers).status_code
            == 200
        )

    def test_deleted_or_suspended_annotation_returns_404_and_db_outage_fails_closed(self) -> None:
        client, store, _ = _make_harness()
        roderick = store.add_user(username="roderick", display_name="Roderick Usher")
        ann = store.add_annotation(roderick.id)

        assert client.get(f"/api/v1/annotations/{ann.id}/comments").status_code == 200

        # Suspending annotation author hides its comments with 404.
        roderick.status = "suspended"
        assert client.get(f"/api/v1/annotations/{ann.id}/comments").status_code == 404

        # DB outage -> fail closed 503.
        store.fail = True
        assert client.get(f"/api/v1/annotations/{ann.id}/comments").status_code == 503
