"""Offline security tests for rate limiting, anti-spoofing, HTTP headers, and X-Request-ID."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from fastapi.testclient import TestClient

from app.api.admin import get_moderation_service
from app.api.annotations import get_annotation_service
from app.api.auth import get_auth_service, get_auth_settings
from app.api.comments import get_comment_service
from app.api.rate_limit import get_rate_limiter
from app.api.styles import get_reader_profile_service
from app.application.auth_service import AuthService
from app.core.config import Settings
from app.domain.auth import (
    AuthenticatedUser,
    OidcIdentity,
    OidcLoginTransaction,
    SessionRecord,
)
from app.domain.rate_limit import RateLimitDecision, RateLimitPolicy
from app.infrastructure.rate_limiter import RateLimitInfrastructureError
from app.main import create_app


class _InMemoryRateLimiter:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.counts: dict[tuple[str, str], int] = {}

    async def check(self, policy: RateLimitPolicy, subject: str) -> RateLimitDecision:
        if self.fail:
            raise RateLimitInfrastructureError("redis down")
        key = (policy.scope, subject)
        nxt = self.counts.get(key, 0) + 1
        self.counts[key] = nxt
        return RateLimitDecision(
            allowed=nxt <= policy.limit,
            current_count=nxt,
            limit=policy.limit,
            retry_after_seconds=policy.window_seconds,
        )


class _MemUsers:
    def __init__(self, user: AuthenticatedUser) -> None:
        self._user = user

    async def get_by_id(self, user_id: UUID) -> AuthenticatedUser | None:
        return self._user if user_id == self._user.id else None

    async def provision_or_get_user(self, identity: OidcIdentity) -> AuthenticatedUser:
        return self._user

    async def record_audit_event(self, **_kwargs: Any) -> None:
        return None


class _MemSessions:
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
        return 0


class _DummyOidc:
    async def build_authorization_url(self, **_kwargs: Any) -> str:
        return "http://localhost:8080/auth"

    async def build_logout_url(self, **_kwargs: Any) -> str | None:
        return None

    async def exchange_code_and_verify_id_token(self, **_kwargs: Any) -> Any:
        raise NotImplementedError


class _StubService:
    """Stub domain service returning empty/not-found cleanly after rate limit passes."""

    async def create_annotation(self, *_args: Any, **_kwargs: Any) -> Any:
        from app.application.annotation_service import ParagraphNotFoundError

        raise ParagraphNotFoundError("not found")

    async def create_comment(self, *_args: Any, **_kwargs: Any) -> Any:
        from app.application.annotation_service import AnnotationNotFoundError

        raise AnnotationNotFoundError("not found")

    async def update_my_profile(self, *_args: Any, **_kwargs: Any) -> Any:
        from app.domain.reader_profile import ProfileValidationError

        raise ProfileValidationError("empty")

    async def set_comment_moderation_status(self, *_args: Any, **_kwargs: Any) -> Any:
        from app.application.comment_service import CommentNotFoundError

        raise CommentNotFoundError("not found")


def _make_hardening_harness(*, trust_proxy: bool = False):
    now = datetime(2026, 12, 22, 14, 0, tzinfo=UTC)
    admin = AuthenticatedUser(
        id=uuid4(),
        username="archivist",
        display_name="Archivist",
        role="ADMIN",
        status="active",
    )
    sessions = _MemSessions()
    limiter = _InMemoryRateLimiter()
    settings = Settings(
        app_origin="http://localhost:5173",
        session_cookie_secure=False,
        rate_limit_enabled=True,
        rate_limit_window_seconds=45,
        rate_limit_auth_max=2,
        rate_limit_annotations_max=2,
        rate_limit_comments_max=2,
        rate_limit_profile_max=2,
        rate_limit_admin_max=2,
        trust_proxy_headers=trust_proxy,
    )
    auth_service = AuthService(
        user_repository=_MemUsers(admin),
        session_store=sessions,
        oidc_client=_DummyOidc(),
        app_origin=settings.app_origin,
        clock=lambda: now,
    )

    stub = _StubService()
    app = create_app()
    app.dependency_overrides[get_auth_service] = lambda: auth_service
    app.dependency_overrides[get_auth_settings] = lambda: settings
    app.dependency_overrides[get_rate_limiter] = lambda: limiter
    app.dependency_overrides[get_annotation_service] = lambda: stub
    app.dependency_overrides[get_comment_service] = lambda: stub
    app.dependency_overrides[get_reader_profile_service] = lambda: stub
    app.dependency_overrides[get_moderation_service] = lambda: stub

    client = TestClient(app, base_url="http://localhost:5173")
    sid = f"sid-{uuid4().hex}"
    csrf = f"csrf-{uuid4().hex}"
    sessions.sessions[sid] = SessionRecord(
        session_id=sid,
        user_id=admin.id,
        csrf_token=csrf,
        created_at=now,
        expires_at=now + timedelta(minutes=30),
        absolute_expires_at=now + timedelta(days=7),
    )
    client.cookies.set("usher_session", sid)
    csrf_headers = {"Origin": "http://localhost:5173", "X-CSRF-Token": csrf}
    return client, limiter, csrf_headers


class TestHttpSecurityHeadersAndRequestId:
    def test_attaches_security_headers_and_sanitizes_request_id(self) -> None:
        client, _limiter, _headers = _make_hardening_harness()

        res = client.get("/auth/me", headers={"X-Request-ID": "trace-abc_123"})
        assert res.status_code == 200
        assert res.headers["x-request-id"] == "trace-abc_123"
        assert res.headers["x-content-type-options"] == "nosniff"
        assert res.headers["x-frame-options"] == "DENY"
        assert res.headers["referrer-policy"] == "strict-origin-when-cross-origin"
        assert "camera=()" in res.headers["permissions-policy"]

        # Unsafe incoming X-Request-ID is replaced cleanly.
        bad = client.get("/auth/me", headers={"X-Request-ID": "bad id / inject"})
        assert bad.status_code == 200
        assert bad.headers["x-request-id"] != "bad id / inject"
        assert len(bad.headers["x-request-id"]) >= 16


class TestRateLimitingAndSpoofingResistance:
    def test_auth_rate_limit_blocks_spoofed_xff_when_proxy_untrusted(self) -> None:
        client, _limiter, _headers = _make_hardening_harness(trust_proxy=False)

        r1 = client.get(
            "/auth/login",
            headers={"X-Forwarded-For": "198.51.100.1"},
            follow_redirects=False,
        )
        r2 = client.get(
            "/auth/login",
            headers={"X-Forwarded-For": "198.51.100.2"},
            follow_redirects=False,
        )
        r3 = client.get(
            "/auth/login",
            headers={"X-Forwarded-For": "198.51.100.3"},
            follow_redirects=False,
        )
        assert r1.status_code == 302
        assert r2.status_code == 302
        assert r3.status_code == 429
        assert r3.json()["error"]["code"] == "rate_limit_exceeded"
        assert r3.headers["retry-after"] == "45"
        assert r3.headers["x-content-type-options"] == "nosniff"

    def test_auth_rate_limit_honors_xff_when_behind_trusted_proxy(self) -> None:
        client, _limiter, _headers = _make_hardening_harness(trust_proxy=True)

        # Two requests per distinct forwarded client IP both succeed.
        for ip in ("198.51.100.10", "198.51.100.20"):
            assert (
                client.get(
                    "/auth/login",
                    headers={"X-Forwarded-For": ip},
                    follow_redirects=False,
                ).status_code
                == 302
            )
            assert (
                client.get(
                    "/auth/login",
                    headers={"X-Forwarded-For": ip},
                    follow_redirects=False,
                ).status_code
                == 302
            )
            blocked = client.get(
                "/auth/login",
                headers={"X-Forwarded-For": ip},
                follow_redirects=False,
            )
            assert blocked.status_code == 429

    def test_enforces_user_scoped_limits_across_annotations_comments_profile_and_admin(
        self,
    ) -> None:
        client, limiter, headers = _make_hardening_harness()

        # Annotations (limit 2 -> 3rd returns 429)
        for expected in (404, 404, 429):
            res = client.post(
                "/api/v1/annotations",
                headers=headers,
                json={
                    "paragraph_id": str(uuid4()),
                    "start_offset": 0,
                    "end_offset": 5,
                    "kind": "highlight",
                },
            )
            assert res.status_code == expected

        # Comments (limit 2 -> 3rd returns 429)
        for expected in (404, 404, 429):
            res = client.post(
                f"/api/v1/annotations/{uuid4()}/comments",
                headers=headers,
                json={"body": "Hello"},
            )
            assert res.status_code == expected

        # Profile PATCH (limit 2 -> 3rd returns 429)
        for expected in (422, 422, 429):
            res = client.patch(
                "/api/v1/users/me",
                headers=headers,
                json={"display_name": "Updated"},
            )
            assert res.status_code == expected

        # Admin moderation PATCH (limit 2 -> 3rd returns 429)
        for expected in (404, 404, 429):
            res = client.patch(
                f"/api/v1/admin/comments/{uuid4()}/moderation",
                headers=headers,
                json={"moderation_status": "hidden"},
            )
            assert res.status_code == expected

        # Redis failure fails closed with 503 service_unavailable.
        limiter.fail = True
        fail_res = client.get("/auth/login", follow_redirects=False)
        assert fail_res.status_code == 503
        assert fail_res.json()["error"]["code"] == "service_unavailable"
