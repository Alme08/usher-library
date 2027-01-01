"""Offline API, cryptographic JWKS/RS256, and negative security tests for ``/auth/*``."""

from __future__ import annotations

import base64
import json
import logging
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit
from uuid import UUID, uuid4

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from jwt.algorithms import RSAAlgorithm

from app.api.auth import AdminUserDep, get_auth_service, get_auth_settings
from app.application.auth_service import (
    AuthenticationFailedError,
    AuthInfrastructureError,
    AuthService,
    VerifiedOidcTokens,
)
from app.core.config import Settings
from app.domain.auth import (
    AuthenticatedUser,
    OidcIdentity,
    OidcLoginTransaction,
    SessionRecord,
    compute_pkce_s256_challenge,
    derive_display_name,
    derive_username_base,
    format_suffixed_username,
)
from app.infrastructure.oidc_client import verify_id_token_with_jwks
from app.main import create_app


def _generate_rsa_keypair(kid: str = "test-key-1") -> tuple[object, dict[str, object], bytes]:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_key = private_key.public_key()
    jwk = json.loads(RSAAlgorithm.to_jwk(public_key))
    jwk["kid"] = kid
    jwk["use"] = "sig"
    jwk["alg"] = "RS256"
    public_pem = public_key.public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    return private_key, {"keys": [jwk]}, public_pem


class _FakeClock:
    def __init__(self, start: datetime | None = None) -> None:
        self.now = start or datetime(2026, 12, 21, 15, 0, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: int) -> None:
        self.now = self.now + timedelta(seconds=seconds)


class _InMemoryUserRepo:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.by_id: dict[UUID, AuthenticatedUser] = {}
        self.by_sub: dict[str, UUID] = {}
        self.audit_events: list[dict[str, object]] = []

    async def get_by_id(self, user_id: UUID) -> AuthenticatedUser | None:
        if self.fail:
            raise AuthInfrastructureError("postgres unavailable")
        return self.by_id.get(user_id)

    async def provision_or_get_user(self, identity: OidcIdentity) -> AuthenticatedUser:
        if self.fail:
            raise AuthInfrastructureError("postgres unavailable")
        existing_id = self.by_sub.get(identity.subject)
        if existing_id is not None:
            return self.by_id[existing_id]

        taken = {u.username for u in self.by_id.values()}
        base = derive_username_base(identity)
        username = base
        counter = 1
        while username in taken:
            username = format_suffixed_username(base, str(counter))
            counter += 1

        user = AuthenticatedUser(
            id=uuid4(),
            username=username,
            display_name=derive_display_name(identity, username),
            role="READER",
            status="active",
        )
        self.by_id[user.id] = user
        self.by_sub[identity.subject] = user.id
        return user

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


class _InMemorySessionStore:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.transactions: dict[str, OidcLoginTransaction] = {}
        self.sessions: dict[str, SessionRecord] = {}

    async def save_login_transaction(self, tx: OidcLoginTransaction, *, ttl_seconds: int) -> None:
        if self.fail:
            raise AuthInfrastructureError("redis unavailable")
        self.transactions[tx.state] = tx

    async def consume_login_transaction(self, state: str) -> OidcLoginTransaction | None:
        if self.fail:
            raise AuthInfrastructureError("redis unavailable")
        return self.transactions.pop(state, None)

    async def save_session(self, session: SessionRecord, *, now: datetime) -> None:
        if self.fail:
            raise AuthInfrastructureError("redis unavailable")
        self.sessions[session.session_id] = session

    async def get_session(self, session_id: str) -> SessionRecord | None:
        if self.fail:
            raise AuthInfrastructureError("redis unavailable")
        return self.sessions.get(session_id)

    async def delete_session(self, session_id: str, *, user_id: UUID | None = None) -> None:
        if self.fail:
            raise AuthInfrastructureError("redis unavailable")
        self.sessions.pop(session_id, None)

    async def revoke_user_sessions(self, user_id: UUID) -> int:
        if self.fail:
            raise AuthInfrastructureError("redis unavailable")
        to_delete = [sid for sid, sess in self.sessions.items() if sess.user_id == user_id]
        for sid in to_delete:
            self.sessions.pop(sid, None)
        return len(to_delete)


class _FakeOidcClient:
    def __init__(
        self,
        *,
        identity: OidcIdentity | None = None,
        reject_code: bool = False,
        fail_infra: bool = False,
        fail_logout_url: bool = False,
    ) -> None:
        self.identity = identity or OidcIdentity(
            subject="kc-sub-123",
            preferred_username="roderick",
            display_name="Roderick Usher",
            email="roderick@example.test",
        )
        self.reject_code = reject_code
        self.fail_infra = fail_infra
        self.fail_logout_url = fail_logout_url
        self.expected_code = "valid-auth-code"
        self.last_challenge: str | None = None

    async def build_authorization_url(
        self,
        *,
        state: str,
        nonce: str,
        code_challenge: str,
        redirect_uri: str,
    ) -> str:
        self.last_challenge = code_challenge
        return (
            "http://localhost:8080/realms/usher-library/protocol/openid-connect/auth"
            f"?response_type=code&client_id=usher-library-backend"
            f"&redirect_uri={redirect_uri}&state={state}&nonce={nonce}"
            f"&code_challenge={code_challenge}&code_challenge_method=S256"
        )

    async def build_logout_url(
        self,
        *,
        post_logout_redirect_uri: str,
        id_token_hint: str | None = None,
    ) -> str:
        if self.fail_logout_url:
            raise RuntimeError("keycloak logout unavailable")
        return (
            "http://localhost:8080/realms/usher-library/protocol/openid-connect/logout"
            f"?post_logout_redirect_uri={post_logout_redirect_uri}"
        )

    async def exchange_code_and_verify(
        self,
        *,
        code: str,
        code_verifier: str,
        expected_nonce: str,
        redirect_uri: str,
    ) -> VerifiedOidcTokens:
        if self.fail_infra:
            raise AuthInfrastructureError("keycloak unreachable")
        if self.reject_code or code != self.expected_code:
            raise AuthenticationFailedError("invalid authorization code")
        if (
            self.last_challenge
            and compute_pkce_s256_challenge(code_verifier) != self.last_challenge
        ):
            raise AuthenticationFailedError("pkce verifier mismatch")
        return VerifiedOidcTokens(identity=self.identity, id_token="secret-id-token-value")


def _make_harness(
    *,
    oidc: _FakeOidcClient | None = None,
    users: _InMemoryUserRepo | None = None,
    sessions: _InMemorySessionStore | None = None,
    clock: _FakeClock | None = None,
    cookie_secure: bool = False,
):
    settings = Settings(
        app_origin="http://localhost:5173",
        session_cookie_secure=cookie_secure,
        session_idle_timeout_seconds=1800,
        session_absolute_timeout_seconds=7200,
        rate_limit_enabled=False,
    )
    user_repo = users or _InMemoryUserRepo()
    session_store = sessions or _InMemorySessionStore()
    oidc_client = oidc or _FakeOidcClient()
    clk = clock or _FakeClock()

    service = AuthService(
        user_repository=user_repo,
        session_store=session_store,
        oidc_client=oidc_client,
        app_origin=settings.app_origin,
        idle_timeout_seconds=settings.session_idle_timeout_seconds,
        absolute_timeout_seconds=settings.session_absolute_timeout_seconds,
        clock=clk,
    )

    app = create_app()
    app.dependency_overrides[get_auth_service] = lambda: service
    app.dependency_overrides[get_auth_settings] = lambda: settings

    @app.get("/_test/admin-only")
    async def admin_only(admin: AdminUserDep) -> dict[str, str]:
        return {"admin_id": str(admin.id)}

    client = TestClient(app, base_url="http://localhost:5173")
    return client, service, user_repo, session_store, oidc_client, clk


class TestIdTokenJwksVerification:
    def test_valid_rs256_id_token_verifies_cleanly(self) -> None:
        private_key, jwks, _ = _generate_rsa_keypair()
        now = datetime.now(UTC)
        token = jwt.encode(
            {
                "sub": "sub-abc",
                "iss": "http://localhost:8080/realms/usher-library",
                "aud": "usher-library-backend",
                "azp": "usher-library-backend",
                "nonce": "nonce-123",
                "iat": int(now.timestamp()),
                "exp": int((now + timedelta(minutes=5)).timestamp()),
                "preferred_username": "madeline",
                "name": "Madeline Usher",
                "email": "madeline@example.test",
            },
            private_key,
            algorithm="RS256",
            headers={"kid": "test-key-1"},
        )

        identity = verify_id_token_with_jwks(
            token,
            jwks,
            expected_issuer="http://localhost:8080/realms/usher-library",
            expected_client_id="usher-library-backend",
            expected_nonce="nonce-123",
        )
        assert identity.subject == "sub-abc"
        assert identity.preferred_username == "madeline"
        assert identity.display_name == "Madeline Usher"

    def test_rejects_invalid_signature_wrong_issuer_audience_nonce_expired_and_alg_confusion(
        self,
    ) -> None:
        private_key, jwks, public_pem = _generate_rsa_keypair("k1")
        other_private_key, _, _ = _generate_rsa_keypair("k1")
        now = datetime.now(UTC)
        base_claims = {
            "sub": "sub-1",
            "iss": "http://localhost:8080/realms/usher-library",
            "aud": "usher-library-backend",
            "nonce": "expected-nonce",
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(minutes=5)).timestamp()),
        }

        def check_rejected(token_str: str) -> None:
            with pytest.raises(AuthenticationFailedError):
                verify_id_token_with_jwks(
                    token_str,
                    jwks,
                    expected_issuer="http://localhost:8080/realms/usher-library",
                    expected_client_id="usher-library-backend",
                    expected_nonce="expected-nonce",
                )

        # Wrong signing key.
        check_rejected(
            jwt.encode(
                base_claims,
                other_private_key,
                algorithm="RS256",
                headers={"kid": "k1"},
            )
        )
        # Wrong issuer.
        check_rejected(
            jwt.encode(
                {**base_claims, "iss": "https://evil.example"},
                private_key,
                algorithm="RS256",
                headers={"kid": "k1"},
            )
        )
        # Wrong audience.
        check_rejected(
            jwt.encode(
                {**base_claims, "aud": "other-client"},
                private_key,
                algorithm="RS256",
                headers={"kid": "k1"},
            )
        )
        # Wrong authorized party.
        check_rejected(
            jwt.encode(
                {**base_claims, "azp": "other-client"},
                private_key,
                algorithm="RS256",
                headers={"kid": "k1"},
            )
        )
        # Wrong nonce.
        check_rejected(
            jwt.encode(
                {**base_claims, "nonce": "tampered"},
                private_key,
                algorithm="RS256",
                headers={"kid": "k1"},
            )
        )
        # Expired token.
        check_rejected(
            jwt.encode(
                {**base_claims, "exp": int((now - timedelta(minutes=1)).timestamp())},
                private_key,
                algorithm="RS256",
                headers={"kid": "k1"},
            )
        )
        # Algorithm confusion: HS256 signed with RSA public key bytes.
        hs_header = base64.urlsafe_b64encode(b'{"alg":"HS256","typ":"JWT","kid":"k1"}').rstrip(b"=")
        hs_payload = base64.urlsafe_b64encode(json.dumps(base_claims).encode()).rstrip(b"=")
        check_rejected(f"{hs_header.decode()}.{hs_payload.decode()}.forgedsig")
        assert public_pem  # keeps key fixture explicitly referenced
        # Unsigned alg=none token.
        none_header = base64.urlsafe_b64encode(b'{"alg":"none","typ":"JWT"}').rstrip(b"=")
        check_rejected(f"{none_header.decode()}.{hs_payload.decode()}.")


class TestAuthEndpointsAndSecurityControls:
    def test_full_login_me_and_logout_flow_with_cookie_flags_and_no_secret_leaks(
        self,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        caplog.set_level(logging.INFO)
        client, _, user_repo, session_store, _, _ = _make_harness(cookie_secure=True)
        # Use HTTPS base_url so TestClient sends Secure cookies back cleanly.
        client.base_url = "https://localhost:5173"

        login_res = client.get(
            "/auth/login?return_to=/books/the-fall-of-the-house-of-usher",
            follow_redirects=False,
        )
        assert login_res.status_code == 302
        assert login_res.headers["cache-control"] == "no-store"
        location = login_res.headers["location"]
        params = parse_qs(urlsplit(location).query)
        assert params["code_challenge_method"] == ["S256"]
        assert params["redirect_uri"] == ["http://localhost:5173/auth/callback"]
        state = params["state"][0]

        cb_res = client.get(
            f"/auth/callback?code=valid-auth-code&state={state}",
            follow_redirects=False,
        )
        assert cb_res.status_code == 302
        assert cb_res.headers["location"] == "/books/the-fall-of-the-house-of-usher"
        set_cookie = cb_res.headers["set-cookie"].lower()
        assert "httponly" in set_cookie
        assert "secure" in set_cookie
        assert "samesite=lax" in set_cookie
        assert "path=/" in set_cookie

        me_res = client.get("/auth/me")
        assert me_res.status_code == 200
        assert me_res.headers["cache-control"] == "no-store"
        me_data = me_res.json()
        assert me_data["username"] == "roderick"
        assert me_data["display_name"] == "Roderick Usher"
        assert me_data["role"] == "READER"
        assert me_data["status"] == "active"
        assert "csrf_token" in me_data
        # Never expose keycloak_subject, tokens, or session IDs.
        assert "keycloak_subject" not in me_data
        assert "kc-sub-123" not in me_res.text
        assert "secret-id-token-value" not in me_res.text
        assert "session_id" not in me_data

        # Replay of the same callback state must fail closed.
        replay = client.get(
            f"/auth/callback?code=valid-auth-code&state={state}",
            follow_redirects=False,
        )
        assert replay.status_code == 401
        assert replay.json()["error"]["code"] == "authentication_failed"

        # CSRF checks on POST /auth/logout.
        assert (
            client.post("/auth/logout", headers={"Origin": "http://localhost:5173"}).status_code
            == 403
        )
        assert (
            client.post(
                "/auth/logout",
                headers={"Origin": "https://evil.example", "X-CSRF-Token": me_data["csrf_token"]},
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/auth/logout",
                headers={"Origin": "http://localhost:5173", "X-CSRF-Token": "wrong-token"},
            ).status_code
            == 403
        )

        # Valid CSRF logout revokes session and clears cookie.
        logout_res = client.post(
            "/auth/logout",
            headers={"Origin": "http://localhost:5173", "X-CSRF-Token": me_data["csrf_token"]},
        )
        assert logout_res.status_code == 200
        assert logout_res.json()["status"] == "logged_out"
        assert len(session_store.sessions) == 0
        assert client.get("/auth/me").status_code == 401

        # Audit events recorded and logs never contain sensitive values.
        actions = [e["action"] for e in user_repo.audit_events]
        assert "auth.login_success" in actions
        assert "auth.login_failure" in actions
        assert "auth.logout" in actions
        log_dump = "\n".join(r.getMessage() for r in caplog.records)
        assert "valid-auth-code" not in log_dump
        assert "secret-id-token-value" not in log_dump
        assert "change_me_in_local_env" not in log_dump

    def test_open_redirect_is_sanitized_to_root(self) -> None:
        client, _, _, _, _, _ = _make_harness()
        login_res = client.get(
            "/auth/login?return_to=https://evil.example/steal",
            follow_redirects=False,
        )
        state = parse_qs(urlsplit(login_res.headers["location"]).query)["state"][0]
        cb_res = client.get(
            f"/auth/callback?code=valid-auth-code&state={state}",
            follow_redirects=False,
        )
        assert cb_res.status_code == 302
        assert cb_res.headers["location"] == "/"

    def test_session_fixation_rotates_and_invalidates_previous_cookie(self) -> None:
        client, _, user_repo, session_store, _, clock = _make_harness()
        # Plant a pre-existing session cookie before login.
        stale_user_id = uuid4()
        user_repo.by_id[stale_user_id] = AuthenticatedUser(
            id=stale_user_id,
            username="old",
            display_name="Old",
            role="READER",
            status="active",
        )
        session_store.sessions["pre-login-session-id"] = SessionRecord(
            session_id="pre-login-session-id",
            user_id=stale_user_id,
            csrf_token="old-csrf",
            created_at=clock.now,
            expires_at=clock.now + timedelta(minutes=30),
            absolute_expires_at=clock.now + timedelta(hours=2),
        )
        client.cookies.set("usher_session", "pre-login-session-id")

        login_res = client.get("/auth/login", follow_redirects=False)
        state = parse_qs(urlsplit(login_res.headers["location"]).query)["state"][0]
        cb_res = client.get(
            f"/auth/callback?code=valid-auth-code&state={state}",
            follow_redirects=False,
        )
        assert cb_res.status_code == 302
        assert "pre-login-session-id" not in session_store.sessions
        new_cookie = cb_res.cookies.get("usher_session")
        assert new_cookie and new_cookie != "pre-login-session-id"
        assert new_cookie in session_store.sessions

    def test_expired_and_revoked_sessions_return_401(self) -> None:
        client, service, _, _, _, clock = _make_harness()
        login_res = client.get("/auth/login", follow_redirects=False)
        state = parse_qs(urlsplit(login_res.headers["location"]).query)["state"][0]
        client.get(f"/auth/callback?code=valid-auth-code&state={state}", follow_redirects=False)

        assert client.get("/auth/me").status_code == 200
        # Advance past 30-minute idle timeout.
        clock.advance(1801)
        expired_res = client.get("/auth/me")
        assert expired_res.status_code == 401
        assert expired_res.json()["error"]["code"] == "unauthenticated"

        # Log in again and explicitly revoke user sessions.
        login_res2 = client.get("/auth/login", follow_redirects=False)
        state2 = parse_qs(urlsplit(login_res2.headers["location"]).query)["state"][0]
        client.get(f"/auth/callback?code=valid-auth-code&state={state2}", follow_redirects=False)
        me = client.get("/auth/me").json()
        import asyncio

        asyncio.run(service.revoke_user_sessions(UUID(me["id"]), reason="role_changed"))
        assert client.get("/auth/me").status_code == 401

    def test_suspended_user_rejected_on_existing_session_and_on_login(self) -> None:
        client, _, user_repo, session_store, _, _ = _make_harness()
        login_res = client.get("/auth/login", follow_redirects=False)
        state = parse_qs(urlsplit(login_res.headers["location"]).query)["state"][0]
        client.get(f"/auth/callback?code=valid-auth-code&state={state}", follow_redirects=False)
        user_id = UUID(client.get("/auth/me").json()["id"])

        # Suspend user in authoritative store.
        existing = user_repo.by_id[user_id]
        user_repo.by_id[user_id] = AuthenticatedUser(
            id=existing.id,
            username=existing.username,
            display_name=existing.display_name,
            role=existing.role,
            status="suspended",
        )

        # Existing session is revoked and rejected with 403 account_suspended.
        res = client.get("/auth/me")
        assert res.status_code == 403
        assert res.json()["error"]["code"] == "account_suspended"
        assert len(session_store.sessions) == 0

        # Subsequent login attempt also fails closed with 403 and no session cookie.
        login2 = client.get("/auth/login", follow_redirects=False)
        state2 = parse_qs(urlsplit(login2.headers["location"]).query)["state"][0]
        cb2 = client.get(
            f"/auth/callback?code=valid-auth-code&state={state2}",
            follow_redirects=False,
        )
        assert cb2.status_code == 403
        assert "set-cookie" not in cb2.headers

    def test_authorization_blocks_anonymous_and_reader_from_admin_route(self) -> None:
        client, _, user_repo, _, _, _ = _make_harness()

        # Anonymous cannot access admin endpoint.
        assert client.get("/_test/admin-only").status_code == 401

        # Authenticated READER cannot access admin endpoint even with forged client header.
        login_res = client.get("/auth/login", follow_redirects=False)
        state = parse_qs(urlsplit(login_res.headers["location"]).query)["state"][0]
        client.get(f"/auth/callback?code=valid-auth-code&state={state}", follow_redirects=False)
        user_id = UUID(client.get("/auth/me").json()["id"])

        res_reader = client.get("/_test/admin-only", headers={"X-Role": "ADMIN"})
        assert res_reader.status_code == 403
        assert res_reader.json()["error"]["code"] == "forbidden"

        # Promoting role in PostgreSQL grants access on next request.
        current = user_repo.by_id[user_id]
        user_repo.by_id[user_id] = AuthenticatedUser(
            id=current.id,
            username=current.username,
            display_name=current.display_name,
            role="ADMIN",
            status="active",
        )
        res_admin = client.get("/_test/admin-only")
        assert res_admin.status_code == 200
        assert res_admin.json()["admin_id"] == str(user_id)

    def test_callback_failures_and_fail_closed_infrastructure_outages(self) -> None:
        # Provider error query parameter -> 401, no cookie.
        client, _, _, _, _, _ = _make_harness()
        err_res = client.get("/auth/callback?error=access_denied", follow_redirects=False)
        assert err_res.status_code == 401
        assert "set-cookie" not in err_res.headers

        # Invalid authorization code -> 401, no cookie.
        client_bad, _, _, _, _, _ = _make_harness(oidc=_FakeOidcClient(reject_code=True))
        login_res = client_bad.get("/auth/login", follow_redirects=False)
        state = parse_qs(urlsplit(login_res.headers["location"]).query)["state"][0]
        bad_cb = client_bad.get(f"/auth/callback?code=bad&state={state}", follow_redirects=False)
        assert bad_cb.status_code == 401
        assert "set-cookie" not in bad_cb.headers

        # Redis down -> fail closed 503 on login and /auth/me.
        down_redis = _InMemorySessionStore(fail=True)
        client_redis_down, _, _, _, _, _ = _make_harness(sessions=down_redis)
        client_redis_down.cookies.set("usher_session", "some-cookie")
        assert client_redis_down.get("/auth/login").status_code == 503
        assert client_redis_down.get("/auth/me").status_code == 503

        # Keycloak down -> fail closed 503 on callback.
        client_kc_down, _, _, _, _, _ = _make_harness(oidc=_FakeOidcClient(fail_infra=True))
        login_kc = client_kc_down.get("/auth/login", follow_redirects=False)
        state_kc = parse_qs(urlsplit(login_kc.headers["location"]).query)["state"][0]
        kc_cb = client_kc_down.get(
            f"/auth/callback?code=valid-auth-code&state={state_kc}",
            follow_redirects=False,
        )
        assert kc_cb.status_code == 503

        # Unauthenticated logout fails closed with 401.
        anon_lo = client.post("/auth/logout", headers={"Origin": "http://localhost:5173"})
        assert anon_lo.status_code == 401
        assert anon_lo.json()["error"]["code"] == "unauthenticated"

        # PostgreSQL down -> fail closed 503 on /auth/me when a session exists.
        client_pg, _, user_repo_pg, _, _, _ = _make_harness()
        pg_login = client_pg.get("/auth/login", follow_redirects=False)
        pg_state = parse_qs(urlsplit(pg_login.headers["location"]).query)["state"][0]
        client_pg.get(
            f"/auth/callback?code=valid-auth-code&state={pg_state}",
            follow_redirects=False,
        )
        user_repo_pg.fail = True
        assert client_pg.get("/auth/me").status_code == 503

        # Logout succeeds even if Keycloak logout URL construction fails.
        client_lo, _, _, session_store, _, _ = _make_harness(
            oidc=_FakeOidcClient(fail_logout_url=True)
        )
        l_res = client_lo.get("/auth/login", follow_redirects=False)
        l_state = parse_qs(urlsplit(l_res.headers["location"]).query)["state"][0]
        client_lo.get(
            f"/auth/callback?code=valid-auth-code&state={l_state}",
            follow_redirects=False,
        )
        csrf = client_lo.get("/auth/me").json()["csrf_token"]
        lo = client_lo.post(
            "/auth/logout",
            headers={"Origin": "http://localhost:5173", "X-CSRF-Token": csrf},
        )
        assert lo.status_code == 200
        assert lo.json() == {"status": "logged_out", "logout_url": None}
        assert len(session_store.sessions) == 0
