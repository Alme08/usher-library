"""Offline API and negative security tests for styles and reader profile endpoints."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from fastapi.testclient import TestClient

from app.api.auth import get_auth_service, get_auth_settings
from app.api.styles import get_reader_profile_service
from app.application.auth_service import AuthService
from app.application.reader_profile_service import (
    InvalidStyleError,
    ProfileInfrastructureError,
    ReaderProfileService,
    StyleSeedSummary,
    UsernameTakenError,
    _UnsetType,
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
from app.domain.reader_profile import (
    CANONICAL_STYLE_SEEDS,
    PublicReaderProfile,
    ReaderProfile,
    StyleCatalog,
    StyleCategory,
    StyleOption,
    StyleSeedItem,
)
from app.main import create_app


@dataclass
class _StoredUser:
    id: UUID
    keycloak_subject: str
    username: str
    display_name: str
    role: UserRole
    status: UserStatus
    handwriting_font_id: UUID | None
    ink_style_id: UUID | None
    paper_texture_id: UUID | None
    created_at: datetime
    updated_at: datetime


@dataclass
class _StoredStyle:
    id: UUID
    slug: str
    display_name: str
    asset_path: str
    is_active: bool


class _InMemoryProfileStore:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.styles: dict[StyleCategory, dict[UUID, _StoredStyle]] = {
            "handwriting_fonts": {},
            "ink_styles": {},
            "paper_textures": {},
        }
        self.users: dict[UUID, _StoredUser] = {}
        self.audit_events: list[dict[str, object]] = []
        for category, items in CANONICAL_STYLE_SEEDS.items():
            for item in items:
                sid = uuid4()
                self.styles[category][sid] = _StoredStyle(
                    id=sid,
                    slug=item.slug,
                    display_name=item.display_name,
                    asset_path=item.asset_path,
                    is_active=item.is_active,
                )

    def add_style(
        self,
        category: StyleCategory,
        *,
        slug: str,
        display_name: str,
        is_active: bool = True,
    ) -> UUID:
        sid = uuid4()
        self.styles[category][sid] = _StoredStyle(
            id=sid,
            slug=slug,
            display_name=display_name,
            asset_path=f"/styles/{category}/{slug}",
            is_active=is_active,
        )
        return sid

    def add_user(
        self,
        *,
        username: str,
        display_name: str,
        role: UserRole = "READER",
        status: UserStatus = "active",
    ) -> _StoredUser:
        now = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
        user = _StoredUser(
            id=uuid4(),
            keycloak_subject=f"kc-{uuid4().hex}",
            username=username,
            display_name=display_name,
            role=role,
            status=status,
            handwriting_font_id=None,
            ink_style_id=None,
            paper_texture_id=None,
            created_at=now,
            updated_at=now,
        )
        self.users[user.id] = user
        return user

    def _to_option(self, category: StyleCategory, style_id: UUID | None) -> StyleOption | None:
        if style_id is None:
            return None
        row = self.styles[category].get(style_id)
        if row is None:
            return None
        return StyleOption(
            id=row.id,
            slug=row.slug,
            display_name=row.display_name,
            asset_path=row.asset_path,
        )

    def _to_profile(self, user: _StoredUser) -> ReaderProfile:
        return ReaderProfile(
            id=user.id,
            username=user.username,
            display_name=user.display_name,
            role=user.role,
            status=user.status,
            handwriting_font=self._to_option("handwriting_fonts", user.handwriting_font_id),
            ink_style=self._to_option("ink_styles", user.ink_style_id),
            paper_texture=self._to_option("paper_textures", user.paper_texture_id),
            created_at=user.created_at,
            updated_at=user.updated_at,
        )

    async def seed_canonical_styles(
        self,
        seeds: dict[StyleCategory, tuple[StyleSeedItem, ...]],
    ) -> StyleSeedSummary:
        return StyleSeedSummary(
            handwriting_fonts=len(seeds["handwriting_fonts"]),
            ink_styles=len(seeds["ink_styles"]),
            paper_textures=len(seeds["paper_textures"]),
        )

    async def list_active_styles(self) -> StyleCatalog:
        if self.fail:
            raise ProfileInfrastructureError("postgres unavailable")
        return StyleCatalog(
            handwriting_fonts=tuple(
                StyleOption(s.id, s.slug, s.display_name, s.asset_path)
                for s in self.styles["handwriting_fonts"].values()
                if s.is_active
            ),
            ink_styles=tuple(
                StyleOption(s.id, s.slug, s.display_name, s.asset_path)
                for s in self.styles["ink_styles"].values()
                if s.is_active
            ),
            paper_textures=tuple(
                StyleOption(s.id, s.slug, s.display_name, s.asset_path)
                for s in self.styles["paper_textures"].values()
                if s.is_active
            ),
        )

    async def get_reader_profile(self, user_id: UUID) -> ReaderProfile | None:
        if self.fail:
            raise ProfileInfrastructureError("postgres unavailable")
        user = self.users.get(user_id)
        return self._to_profile(user) if user is not None else None

    async def get_public_profile_by_username(self, username: str) -> PublicReaderProfile | None:
        if self.fail:
            raise ProfileInfrastructureError("postgres unavailable")
        for user in self.users.values():
            if user.username == username and user.status == "active":
                return PublicReaderProfile(
                    username=user.username,
                    display_name=user.display_name,
                    handwriting_font=self._to_option(
                        "handwriting_fonts", user.handwriting_font_id
                    ),
                    ink_style=self._to_option("ink_styles", user.ink_style_id),
                    paper_texture=self._to_option("paper_textures", user.paper_texture_id),
                )
        return None

    async def update_reader_profile(
        self,
        user_id: UUID,
        *,
        username: str | _UnsetType,
        display_name: str | _UnsetType,
        handwriting_font_id: UUID | None | _UnsetType,
        ink_style_id: UUID | None | _UnsetType,
        paper_texture_id: UUID | None | _UnsetType,
        updated_at: datetime,
    ) -> ReaderProfile | None:
        if self.fail:
            raise ProfileInfrastructureError("postgres unavailable")
        user = self.users.get(user_id)
        if user is None:
            return None

        for category, sid in (
            ("handwriting_fonts", handwriting_font_id),
            ("ink_styles", ink_style_id),
            ("paper_textures", paper_texture_id),
        ):
            if isinstance(sid, _UnsetType) or sid is None:
                continue
            style = self.styles[category].get(sid)
            if style is None or not style.is_active:
                raise InvalidStyleError(f"Invalid style for {category}")

        if not isinstance(username, _UnsetType):
            for other in self.users.values():
                if other.id != user_id and other.username == username:
                    raise UsernameTakenError("taken")
            user.username = username

        if not isinstance(display_name, _UnsetType):
            user.display_name = display_name
        if not isinstance(handwriting_font_id, _UnsetType):
            user.handwriting_font_id = handwriting_font_id
        if not isinstance(ink_style_id, _UnsetType):
            user.ink_style_id = ink_style_id
        if not isinstance(paper_texture_id, _UnsetType):
            user.paper_texture_id = paper_texture_id
        user.updated_at = updated_at
        return self._to_profile(user)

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
    def __init__(self, store: _InMemoryProfileStore) -> None:
        self._store = store

    async def get_by_id(self, user_id: UUID) -> AuthenticatedUser | None:
        user = self._store.users.get(user_id)
        if user is None:
            return None
        return AuthenticatedUser(
            id=user.id,
            username=user.username,
            display_name=user.display_name,
            role=user.role,
            status=user.status,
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
    now = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
    store = _InMemoryProfileStore(fail=fail_db)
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
    profile_service = ReaderProfileService(repository=store, clock=lambda: now)

    app = create_app()
    app.dependency_overrides[get_auth_service] = lambda: auth_service
    app.dependency_overrides[get_auth_settings] = lambda: settings
    app.dependency_overrides[get_reader_profile_service] = lambda: profile_service

    client = TestClient(app, base_url="http://localhost:5173")

    def sign_in(user: _StoredUser) -> tuple[str, str]:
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
        return sid, csrf

    return client, store, sign_in


class TestStylesCatalogApi:
    def test_lists_active_styles_only_with_etag_and_304(self) -> None:
        client, store, _ = _make_harness()
        store.add_style(
            "handwriting_fonts",
            slug="retired-script",
            display_name="Retired Script",
            is_active=False,
        )

        res = client.get("/api/v1/styles")
        assert res.status_code == 200
        etag = res.headers["etag"]
        assert etag.startswith('"')
        body = res.json()
        assert len(body["handwriting_fonts"]) == 4
        assert len(body["ink_styles"]) == 5
        assert len(body["paper_textures"]) == 4
        assert all(f["slug"] != "retired-script" for f in body["handwriting_fonts"])

        res_304 = client.get("/api/v1/styles", headers={"If-None-Match": etag})
        assert res_304.status_code == 304
        assert res_304.headers["etag"] == etag

    def test_styles_endpoint_fails_closed_on_db_outage(self) -> None:
        client, _, _ = _make_harness(fail_db=True)
        res = client.get("/api/v1/styles")
        assert res.status_code == 503
        assert res.json()["error"]["code"] == "service_unavailable"


class TestReaderProfileApiAndSecurity:
    def test_get_and_patch_my_profile_happy_path_and_clear_style(self) -> None:
        client, store, sign_in = _make_harness()
        roderick = store.add_user(username="roderick", display_name="Roderick Usher")
        _, csrf = sign_in(roderick)

        me = client.get("/api/v1/users/me")
        assert me.status_code == 200
        assert me.headers["cache-control"] == "no-store"
        data = me.json()
        assert data["username"] == "roderick"
        assert data["display_name"] == "Roderick Usher"
        assert data["handwriting_font"] is None
        assert data["ink_style"] is None
        assert data["paper_texture"] is None
        assert "keycloak_subject" not in data
        assert roderick.keycloak_subject not in me.text

        styles = client.get("/api/v1/styles").json()
        font_id = styles["handwriting_fonts"][1]["id"]
        ink_id = styles["ink_styles"][1]["id"]
        paper_id = styles["paper_textures"][1]["id"]

        patched = client.patch(
            "/api/v1/users/me",
            headers={"Origin": "http://localhost:5173", "X-CSRF-Token": csrf},
            json={
                "username": "  Roderick_1839 ",
                "display_name": "  Roderick of Usher  ",
                "handwriting_font_id": font_id,
                "ink_style_id": ink_id,
                "paper_texture_id": paper_id,
            },
        )
        assert patched.status_code == 200
        assert patched.headers["cache-control"] == "no-store"
        p_body = patched.json()
        assert p_body["username"] == "roderick_1839"
        assert p_body["display_name"] == "Roderick of Usher"
        assert p_body["handwriting_font"]["id"] == font_id
        assert p_body["ink_style"]["id"] == ink_id
        assert p_body["paper_texture"]["id"] == paper_id

        # Setting a style explicitly to null restores default cleanly, and own username is allowed.
        cleared = client.patch(
            "/api/v1/users/me",
            headers={"Origin": "http://localhost:5173", "X-CSRF-Token": csrf},
            json={"username": "roderick_1839", "paper_texture_id": None},
        )
        assert cleared.status_code == 200
        assert cleared.json()["paper_texture"] is None
        assert cleared.json()["handwriting_font"]["id"] == font_id

        assert len(store.audit_events) == 2
        assert store.audit_events[0]["action"] == "user.profile_updated"
        assert "username" in store.audit_events[0]["metadata"]["fields"]

    def test_negative_security_auth_csrf_mass_assignment_conflicts_and_styles(self) -> None:
        client, store, sign_in = _make_harness()
        roderick = store.add_user(username="roderick", display_name="Roderick Usher")
        store.add_user(username="madeline", display_name="Madeline Usher")
        inactive_font_id = store.add_style(
            "handwriting_fonts",
            slug="retired-hand",
            display_name="Retired Hand",
            is_active=False,
        )

        # Anonymous cannot read or edit /me.
        assert client.get("/api/v1/users/me").status_code == 401
        assert (
            client.patch(
                "/api/v1/users/me",
                headers={"Origin": "http://localhost:5173"},
                json={"display_name": "Anon"},
            ).status_code
            == 401
        )

        _, csrf = sign_in(roderick)

        # Missing CSRF token, wrong token, or foreign Origin -> 403 csrf_failed.
        for bad_headers in (
            {"Origin": "http://localhost:5173"},
            {"Origin": "http://localhost:5173", "X-CSRF-Token": "wrong"},
            {"Origin": "https://evil.example", "X-CSRF-Token": csrf},
        ):
            res = client.patch(
                "/api/v1/users/me",
                headers=bad_headers,
                json={"display_name": "Should Fail"},
            )
            assert res.status_code == 403
            assert res.json()["error"]["code"] == "csrf_failed"

        valid_headers = {"Origin": "http://localhost:5173", "X-CSRF-Token": csrf}

        # Mass assignment attempts rejected with 422 and never mutate role/status.
        for forbidden_payload in (
            {"role": "ADMIN"},
            {"status": "suspended"},
            {"keycloak_subject": "spoofed"},
            {"display_name": "Valid", "role": "ADMIN"},
        ):
            res = client.patch("/api/v1/users/me", headers=valid_headers, json=forbidden_payload)
            assert res.status_code == 422
            assert res.json()["error"]["code"] == "validation_error"
        assert roderick.role == "READER"

        # Empty payload or explicit null username/display_name -> 422.
        for bad_payload in (
            {},
            {"username": None},
            {"display_name": None},
            {"username": "admin"},
            {"display_name": "<script>x</script>"},
        ):
            res = client.patch("/api/v1/users/me", headers=valid_headers, json=bad_payload)
            assert res.status_code == 422
            assert res.json()["error"]["code"] == "validation_error"

        # Username collision -> 409 username_taken.
        conflict = client.patch(
            "/api/v1/users/me",
            headers=valid_headers,
            json={"username": "madeline"},
        )
        assert conflict.status_code == 409
        assert conflict.json()["error"]["code"] == "username_taken"

        # Nonexistent, inactive, or wrong-category style UUID -> 422 invalid_style.
        styles = client.get("/api/v1/styles").json()
        ink_id = styles["ink_styles"][0]["id"]
        for bad_style_payload in (
            {"handwriting_font_id": str(uuid4())},
            {"handwriting_font_id": str(inactive_font_id)},
            {"handwriting_font_id": ink_id},
        ):
            res = client.patch("/api/v1/users/me", headers=valid_headers, json=bad_style_payload)
            assert res.status_code == 422
            assert res.json()["error"]["code"] == "invalid_style"

        # Suspended user gets 403 account_suspended and their session is revoked immediately.
        roderick.status = "suspended"
        assert client.get("/api/v1/users/me").status_code == 403
        # Subsequent request with the revoked session fails closed with 401.
        assert (
            client.patch(
                "/api/v1/users/me",
                headers=valid_headers,
                json={"display_name": "Suspended"},
            ).status_code
            == 401
        )
        # Even with a newly planted session, PATCH rejects suspended accounts with 403.
        _, csrf2 = sign_in(roderick)
        assert (
            client.patch(
                "/api/v1/users/me",
                headers={"Origin": "http://localhost:5173", "X-CSRF-Token": csrf2},
                json={"display_name": "Suspended"},
            ).status_code
            == 403
        )

    def test_public_profile_hides_internal_fields_and_suspended_accounts(self) -> None:
        client, store, _ = _make_harness()
        active_user = store.add_user(username="madeline", display_name="Madeline Usher")
        suspended_user = store.add_user(
            username="banned_reader",
            display_name="Banned",
            status="suspended",
        )
        assert active_user.id != suspended_user.id

        res = client.get("/api/v1/users/Madeline")
        assert res.status_code == 200
        body = res.json()
        assert set(body.keys()) == {
            "username",
            "display_name",
            "handwriting_font",
            "ink_style",
            "paper_texture",
        }
        assert body["username"] == "madeline"
        assert body["display_name"] == "Madeline Usher"

        # Suspended and nonexistent users return identical 404 without enumeration.
        res_susp = client.get("/api/v1/users/banned_reader")
        res_missing = client.get("/api/v1/users/does_not_exist")
        assert res_susp.status_code == 404
        assert res_missing.status_code == 404
        assert res_susp.json() == res_missing.json()

    def test_profile_endpoints_fail_closed_on_db_outage(self) -> None:
        client, store, sign_in = _make_harness()
        user = store.add_user(username="roderick", display_name="Roderick Usher")
        _, csrf = sign_in(user)
        store.fail = True

        assert client.get("/api/v1/users/me").status_code == 503
        assert (
            client.patch(
                "/api/v1/users/me",
                headers={"Origin": "http://localhost:5173", "X-CSRF-Token": csrf},
                json={"display_name": "Roderick"},
            ).status_code
            == 503
        )
        assert client.get("/api/v1/users/roderick").status_code == 503
