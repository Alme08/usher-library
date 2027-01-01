"""Offline API and negative security tests for collaborative annotations endpoints."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from fastapi.testclient import TestClient

from app.api.annotations import get_annotation_service
from app.api.auth import get_auth_service, get_auth_settings
from app.application.annotation_service import (
    MAX_ANNOTATIONS_LIMIT,
    AnnotationAlreadyExistsError,
    AnnotationInfrastructureError,
    AnnotationService,
    AnnotationWithOwner,
)
from app.application.auth_service import AuthService
from app.application.book_reading import BookNotFoundError, ChapterNotFoundError
from app.core.config import Settings
from app.domain.annotations import AnnotationAuthor, AnnotationKind, AnnotationRecord
from app.domain.auth import (
    AuthenticatedUser,
    OidcIdentity,
    OidcLoginTransaction,
    SessionRecord,
    UserRole,
    UserStatus,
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
    handwriting_font: StyleOption | None = None
    ink_style: StyleOption | None = None


@dataclass
class _MemAnnotation:
    id: UUID
    paragraph_id: UUID
    user_id: UUID
    start_offset: int
    end_offset: int
    selected_text: str
    kind: AnnotationKind
    body: str | None
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None = None


class _InMemoryAnnotationStore:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.slug = "the-fall-of-the-house-of-usher"
        self.chapter_number = 1
        self.p1_id = uuid4()
        self.p2_id = uuid4()
        self.paragraphs: dict[UUID, tuple[int, str]] = {
            self.p1_id: (1, "During the whole of a dull, dark, and soundless day."),
            self.p2_id: (2, "Upon the vacant eye-like windows 😀 of the house."),
        }
        self.users: dict[UUID, _MemUser] = {}
        self.annotations: dict[UUID, _MemAnnotation] = {}
        self.audit_events: list[dict[str, object]] = []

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
            handwriting_font=StyleOption(
                id=uuid4(),
                slug="quill-script",
                display_name="Quill Script",
                asset_path="/styles/handwriting/quill-script",
            ),
            ink_style=StyleOption(
                id=uuid4(),
                slug="oxblood",
                display_name="Oxblood",
                asset_path="/styles/ink/oxblood",
            ),
        )
        self.users[u.id] = u
        return u

    def _to_record(self, row: _MemAnnotation) -> AnnotationRecord:
        author = self.users[row.user_id]
        return AnnotationRecord(
            id=row.id,
            paragraph_id=row.paragraph_id,
            start_offset=row.start_offset,
            end_offset=row.end_offset,
            selected_text=row.selected_text,
            kind=row.kind,
            body=row.body,
            created_at=row.created_at,
            updated_at=row.updated_at,
            author=AnnotationAuthor(
                username=author.username,
                display_name=author.display_name,
                handwriting_font=author.handwriting_font,
                ink_style=author.ink_style,
            ),
        )

    async def list_chapter_annotations(
        self,
        *,
        slug: str,
        chapter_number: int,
        paragraph_id: UUID | None = None,
        limit: int = MAX_ANNOTATIONS_LIMIT,
    ) -> list[AnnotationRecord]:
        if self.fail:
            raise AnnotationInfrastructureError("postgres down")
        if slug != self.slug:
            raise BookNotFoundError(slug)
        if chapter_number != self.chapter_number:
            raise ChapterNotFoundError(slug, chapter_number)
        rows = [
            row
            for row in self.annotations.values()
            if row.deleted_at is None
            and self.users[row.user_id].status == "active"
            and (paragraph_id is None or row.paragraph_id == paragraph_id)
        ]
        rows.sort(
            key=lambda r: (
                self.paragraphs[r.paragraph_id][0],
                r.start_offset,
                r.created_at,
                str(r.id),
            )
        )
        return [self._to_record(r) for r in rows[:limit]]

    async def get_published_paragraph_text(self, paragraph_id: UUID) -> str | None:
        if self.fail:
            raise AnnotationInfrastructureError("postgres down")
        entry = self.paragraphs.get(paragraph_id)
        return entry[1] if entry is not None else None

    async def create_annotation(
        self,
        *,
        paragraph_id: UUID,
        user_id: UUID,
        start_offset: int,
        end_offset: int,
        selected_text: str,
        kind: AnnotationKind,
        body: str | None,
        now: datetime,
    ) -> AnnotationRecord:
        if self.fail:
            raise AnnotationInfrastructureError("postgres down")
        for existing in self.annotations.values():
            if (
                existing.deleted_at is None
                and existing.paragraph_id == paragraph_id
                and existing.user_id == user_id
                and existing.start_offset == start_offset
                and existing.end_offset == end_offset
            ):
                raise AnnotationAlreadyExistsError("duplicate active range")
        row = _MemAnnotation(
            id=uuid4(),
            paragraph_id=paragraph_id,
            user_id=user_id,
            start_offset=start_offset,
            end_offset=end_offset,
            selected_text=selected_text,
            kind=kind,
            body=body,
            created_at=now,
            updated_at=now,
        )
        self.annotations[row.id] = row
        return self._to_record(row)

    async def get_active_annotation_with_owner(
        self,
        annotation_id: UUID,
    ) -> AnnotationWithOwner | None:
        if self.fail:
            raise AnnotationInfrastructureError("postgres down")
        row = self.annotations.get(annotation_id)
        if row is None or row.deleted_at is not None:
            return None
        return AnnotationWithOwner(annotation=self._to_record(row), owner_user_id=row.user_id)

    async def update_annotation_to_note(
        self,
        annotation_id: UUID,
        *,
        body: str,
        updated_at: datetime,
    ) -> AnnotationRecord | None:
        if self.fail:
            raise AnnotationInfrastructureError("postgres down")
        row = self.annotations.get(annotation_id)
        if row is None or row.deleted_at is not None:
            return None
        row.kind = "note"
        row.body = body
        row.updated_at = updated_at
        return self._to_record(row)

    async def soft_delete_annotation(
        self,
        annotation_id: UUID,
        *,
        deleted_at: datetime,
    ) -> bool:
        if self.fail:
            raise AnnotationInfrastructureError("postgres down")
        row = self.annotations.get(annotation_id)
        if row is None or row.deleted_at is not None:
            return False
        row.deleted_at = deleted_at
        row.updated_at = deleted_at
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
    def __init__(self, store: _InMemoryAnnotationStore) -> None:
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
    now = datetime(2026, 12, 21, 14, 0, tzinfo=UTC)
    store = _InMemoryAnnotationStore(fail=fail_db)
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
    annotation_service = AnnotationService(repository=store, clock=lambda: now)

    app = create_app()
    app.dependency_overrides[get_auth_service] = lambda: auth_service
    app.dependency_overrides[get_auth_settings] = lambda: settings
    app.dependency_overrides[get_annotation_service] = lambda: annotation_service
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


class TestAnnotationsCrudAndSecurity:
    def test_full_lifecycle_create_list_promote_edit_delete_and_recreate(self) -> None:
        client, store, sign_in = _make_harness()
        roderick = store.add_user(username="roderick", display_name="Roderick Usher")
        headers = sign_in(roderick)

        # Create a highlight -> server computes selected_text from canonical UTF-16 slice.
        res_h = client.post(
            "/api/v1/annotations",
            headers=headers,
            json={
                "paragraph_id": str(store.p1_id),
                "start_offset": 22,
                "end_offset": 26,
                "kind": "highlight",
            },
        )
        assert res_h.status_code == 201
        h = res_h.json()
        assert h["selected_text"] == "dull"
        assert h["kind"] == "highlight"
        assert h["body"] is None
        assert h["author"]["username"] == "roderick"
        assert h["author"]["ink_style"]["slug"] == "oxblood"
        assert "role" not in h["author"] and "status" not in h["author"]

        # Duplicate exact active range -> 409 annotation_already_exists.
        dup = client.post(
            "/api/v1/annotations",
            headers=headers,
            json={
                "paragraph_id": str(store.p1_id),
                "start_offset": 22,
                "end_offset": 26,
                "kind": "note",
                "body": "Duplicate",
            },
        )
        assert dup.status_code == 409
        assert dup.json()["error"]["code"] == "annotation_already_exists"

        # Overlapping but distinct range succeeds.
        res_n = client.post(
            "/api/v1/annotations",
            headers=headers,
            json={
                "paragraph_id": str(store.p1_id),
                "start_offset": 22,
                "end_offset": 32,
                "kind": "note",
                "body": "Mood-setting adjectives.",
            },
        )
        assert res_n.status_code == 201
        assert res_n.json()["selected_text"] == "dull, dark"

        # Public listing works without cookies and exposes both annotations.
        client.cookies.clear()
        listed = client.get(
            "/api/v1/books/the-fall-of-the-house-of-usher/chapters/1/annotations"
        )
        assert listed.status_code == 200
        assert len(listed.json()["annotations"]) == 2

        # Owner promotes highlight -> note, then edits body.
        headers = sign_in(roderick)
        promoted = client.patch(
            f"/api/v1/annotations/{h['id']}",
            headers=headers,
            json={"body": "Promoted into a margin note."},
        )
        assert promoted.status_code == 200
        assert promoted.json()["kind"] == "note"
        assert promoted.json()["body"] == "Promoted into a margin note."

        # Soft-delete removes annotation from public listing and allows re-creating the same range.
        deleted = client.delete(f"/api/v1/annotations/{h['id']}", headers=headers)
        assert deleted.status_code == 200
        assert deleted.json() == {"status": "deleted"}

        listed_after = client.get(
            "/api/v1/books/the-fall-of-the-house-of-usher/chapters/1/annotations"
        )
        assert len(listed_after.json()["annotations"]) == 1

        recreated = client.post(
            "/api/v1/annotations",
            headers=headers,
            json={
                "paragraph_id": str(store.p1_id),
                "start_offset": 22,
                "end_offset": 26,
                "kind": "highlight",
            },
        )
        assert recreated.status_code == 201
        assert recreated.json()["id"] != h["id"]

        actions = [e["action"] for e in store.audit_events]
        assert actions == [
            "annotation.created",
            "annotation.created",
            "annotation.updated",
            "annotation.deleted",
            "annotation.created",
        ]

    def test_negative_security_auth_csrf_ownership_admin_mass_assignment_and_utf16(self) -> None:
        client, store, sign_in = _make_harness()
        roderick = store.add_user(username="roderick", display_name="Roderick Usher")
        madeline = store.add_user(username="madeline", display_name="Madeline Usher")
        admin = store.add_user(username="archivist", display_name="Archivist", role="ADMIN")

        # Anonymous cannot create, edit, or delete.
        assert (
            client.post(
                "/api/v1/annotations",
                headers={"Origin": "http://localhost:5173"},
                json={
                    "paragraph_id": str(store.p1_id),
                    "start_offset": 0,
                    "end_offset": 6,
                    "kind": "highlight",
                },
            ).status_code
            == 401
        )

        rod_headers = sign_in(roderick)

        # Missing CSRF / foreign Origin rejected with 403 csrf_failed.
        bad_csrf = client.post(
            "/api/v1/annotations",
            headers={"Origin": "https://evil.example", "X-CSRF-Token": rod_headers["X-CSRF-Token"]},
            json={
                "paragraph_id": str(store.p1_id),
                "start_offset": 0,
                "end_offset": 6,
                "kind": "highlight",
            },
        )
        assert bad_csrf.status_code == 403
        assert bad_csrf.json()["error"]["code"] == "csrf_failed"

        # Mass assignment (spoofing user_id / selected_text) rejected with 422.
        for bad_payload in (
            {
                "paragraph_id": str(store.p1_id),
                "start_offset": 0,
                "end_offset": 6,
                "kind": "highlight",
                "user_id": str(madeline.id),
            },
            {
                "paragraph_id": str(store.p1_id),
                "start_offset": 0,
                "end_offset": 6,
                "kind": "highlight",
                "selected_text": "spoofed",
            },
            # Splitting surrogate pair on p2 ("😀" sits at UTF-16 offsets 33..35).
            {
                "paragraph_id": str(store.p2_id),
                "start_offset": 33,
                "end_offset": 34,
                "kind": "highlight",
            },
            # Highlight with body.
            {
                "paragraph_id": str(store.p1_id),
                "start_offset": 0,
                "end_offset": 6,
                "kind": "highlight",
                "body": "not allowed",
            },
            # Note with HTML.
            {
                "paragraph_id": str(store.p1_id),
                "start_offset": 0,
                "end_offset": 6,
                "kind": "note",
                "body": "<img src=x onerror=alert(1)>",
            },
        ):
            res = client.post("/api/v1/annotations", headers=rod_headers, json=bad_payload)
            assert res.status_code == 422

        # Unknown paragraph -> 404 paragraph_not_found.
        missing_p = client.post(
            "/api/v1/annotations",
            headers=rod_headers,
            json={
                "paragraph_id": str(uuid4()),
                "start_offset": 0,
                "end_offset": 4,
                "kind": "highlight",
            },
        )
        assert missing_p.status_code == 404
        assert missing_p.json()["error"]["code"] == "paragraph_not_found"

        # Create one annotation owned by Roderick.
        created = client.post(
            "/api/v1/annotations",
            headers=rod_headers,
            json={
                "paragraph_id": str(store.p1_id),
                "start_offset": 0,
                "end_offset": 6,
                "kind": "note",
                "body": "Opening word.",
            },
        ).json()

        # Mass assignment on PATCH (attempting to mutate offsets) -> 422.
        assert (
            client.patch(
                f"/api/v1/annotations/{created['id']}",
                headers=rod_headers,
                json={"body": "Updated", "start_offset": 1},
            ).status_code
            == 422
        )

        # Another READER cannot edit or delete Roderick's annotation -> 403 forbidden.
        mad_headers = sign_in(madeline)
        assert (
            client.patch(
                f"/api/v1/annotations/{created['id']}",
                headers=mad_headers,
                json={"body": "Hijacked"},
            ).status_code
            == 403
        )
        assert (
            client.delete(
                f"/api/v1/annotations/{created['id']}",
                headers=mad_headers,
            ).status_code
            == 403
        )

        # ADMIN cannot edit another user's prose, but CAN soft-delete for moderation.
        admin_headers = sign_in(admin)
        assert (
            client.patch(
                f"/api/v1/annotations/{created['id']}",
                headers=admin_headers,
                json={"body": "Admin edit"},
            ).status_code
            == 403
        )
        assert (
            client.delete(f"/api/v1/annotations/{created['id']}", headers=admin_headers).status_code
            == 200
        )
        # Deleting an already soft-deleted annotation -> 404.
        assert (
            client.delete(f"/api/v1/annotations/{created['id']}", headers=admin_headers).status_code
            == 404
        )

    def test_suspended_user_annotations_hidden_and_db_outage_fails_closed(self) -> None:
        client, store, sign_in = _make_harness()
        roderick = store.add_user(username="roderick", display_name="Roderick Usher")
        headers = sign_in(roderick)

        client.post(
            "/api/v1/annotations",
            headers=headers,
            json={
                "paragraph_id": str(store.p1_id),
                "start_offset": 0,
                "end_offset": 6,
                "kind": "highlight",
            },
        )
        assert (
            len(
                client.get(
                    "/api/v1/books/the-fall-of-the-house-of-usher/chapters/1/annotations"
                ).json()["annotations"]
            )
            == 1
        )

        # Suspending the author hides their annotations immediately from public reads.
        roderick.status = "suspended"
        assert (
            len(
                client.get(
                    "/api/v1/books/the-fall-of-the-house-of-usher/chapters/1/annotations"
                ).json()["annotations"]
            )
            == 0
        )

        # DB outage -> fail closed 503.
        store.fail = True
        assert (
            client.get(
                "/api/v1/books/the-fall-of-the-house-of-usher/chapters/1/annotations"
            ).status_code
            == 503
        )
