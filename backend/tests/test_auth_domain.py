"""Offline unit tests for pure authentication, session, CSRF, and authorization rules."""

from __future__ import annotations

import ast
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest

from app.domain.auth import (
    AuthenticatedUser,
    OidcIdentity,
    can_modify_resource,
    compute_pkce_s256_challenge,
    create_session_record,
    derive_display_name,
    derive_username_base,
    format_suffixed_username,
    generate_opaque_token,
    generate_pkce_verifier,
    is_active_user,
    is_admin_user,
    is_allowed_origin,
    is_session_expired,
    refresh_session_expiry,
    remaining_session_ttl_seconds,
    sanitize_return_to,
    verify_csrf_token,
)


class TestPkceAndTokens:
    def test_rfc7636_s256_vector_matches_spec(self) -> None:
        # Official RFC 7636 Appendix B test vector.
        verifier = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
        expected_challenge = "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"
        assert compute_pkce_s256_challenge(verifier) == expected_challenge

    def test_generated_verifier_and_opaque_tokens_are_unique_and_unpadded(self) -> None:
        v1 = generate_pkce_verifier()
        v2 = generate_pkce_verifier()
        assert v1 != v2
        assert 43 <= len(v1) <= 128
        assert "=" not in v1

        t1 = generate_opaque_token()
        t2 = generate_opaque_token()
        assert t1 != t2
        assert len(t1) >= 40


class TestOpenRedirectGuard:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            (None, "/"),
            ("", "/"),
            ("/", "/"),
            ("/books/the-fall-of-the-house-of-usher", "/books/the-fall-of-the-house-of-usher"),
            ("/books/usher?mode=scroll#p-2", "/books/usher?mode=scroll#p-2"),
            ("https://evil.example/phish", "/"),
            ("http://localhost:5173/books/usher", "/"),
            ("//evil.example/phish", "/"),
            ("///evil.example", "/"),
            ("/\\evil.example", "/"),
            ("/books/usher\r\nSet-Cookie: a=b", "/"),
            ("javascript:alert(1)", "/"),
            ("books/usher", "/"),
        ],
    )
    def test_sanitize_return_to(self, raw: str | None, expected: str) -> None:
        assert sanitize_return_to(raw) == expected


class TestUsernameAndDisplayNameDerivation:
    def test_prefers_preferred_username_and_normalizes(self) -> None:
        identity = OidcIdentity(
            subject="sub-1",
            preferred_username="Edgar Allan.Poe!",
            display_name="Edgar Allan Poe",
            email="poe@example.test",
        )
        assert derive_username_base(identity) == "edgar-allan-poe"
        assert derive_display_name(identity, "edgar-allan-poe") == "Edgar Allan Poe"

    def test_falls_back_to_email_local_part_and_reader_default(self) -> None:
        from_email = OidcIdentity(
            subject="sub-2",
            preferred_username=None,
            display_name=None,
            email="Madeline.Usher@example.test",
        )
        assert derive_username_base(from_email) == "madeline-usher"
        assert derive_display_name(from_email, "madeline-usher") == "madeline-usher"

        minimal = OidcIdentity(
            subject="sub-3",
            preferred_username="!",
            display_name="   ",
            email=None,
        )
        assert derive_username_base(minimal) == "reader"
        assert derive_display_name(minimal, "reader") == "reader"

    def test_suffixed_username_respects_length_cap(self) -> None:
        long_base = "a" * 32
        suffixed = format_suffixed_username(long_base, "9f2a")
        assert len(suffixed) <= 32
        assert suffixed.endswith("_9f2a")


class TestSessionPolicies:
    def test_idle_and_absolute_expiration_and_sliding_cap(self) -> None:
        start = datetime(2026, 12, 21, 12, 0, 0, tzinfo=UTC)
        user_id = uuid4()
        session = create_session_record(
            user_id,
            start,
            idle_timeout_seconds=1800,
            absolute_timeout_seconds=3600,
        )

        assert session.user_id == user_id
        assert str(user_id) not in session.session_id
        assert len(session.session_id) >= 40
        assert len(session.csrf_token) >= 40
        assert not is_session_expired(session, start + timedelta(minutes=29))
        assert is_session_expired(session, start + timedelta(minutes=30))
        assert remaining_session_ttl_seconds(session, start) == 1800

        # Sliding refresh at +25 min extends idle expiry to +55 min (< 60 min absolute cap).
        refreshed = refresh_session_expiry(
            session,
            start + timedelta(minutes=25),
            idle_timeout_seconds=1800,
        )
        assert refreshed.expires_at == start + timedelta(minutes=55)

        # Sliding refresh at +50 min is clamped to the 60 min absolute ceiling.
        clamped = refresh_session_expiry(
            refreshed,
            start + timedelta(minutes=50),
            idle_timeout_seconds=1800,
        )
        assert clamped.expires_at == start + timedelta(minutes=60)
        assert is_session_expired(clamped, start + timedelta(minutes=60))
        assert remaining_session_ttl_seconds(clamped, start + timedelta(minutes=65)) == 0


class TestCsrfAndOriginPolicies:
    def test_origin_and_referer_allowlist_checks(self) -> None:
        allowed = ("http://localhost:5173", "https://usher.example")

        assert is_allowed_origin(
            origin="http://localhost:5173",
            referer=None,
            allowed_origins=allowed,
        )
        assert is_allowed_origin(
            origin=None,
            referer="https://usher.example/books/the-fall-of-the-house-of-usher",
            allowed_origins=allowed,
        )
        assert not is_allowed_origin(
            origin="https://evil.example",
            referer="http://localhost:5173/",
            allowed_origins=allowed,
        )
        assert not is_allowed_origin(
            origin="http://localhost:5174",
            referer=None,
            allowed_origins=allowed,
        )
        assert not is_allowed_origin(
            origin=None,
            referer=None,
            allowed_origins=allowed,
        )

    def test_csrf_token_constant_time_check(self) -> None:
        token = generate_opaque_token()
        assert verify_csrf_token(token, token)
        assert not verify_csrf_token(token, token + "x")
        assert not verify_csrf_token(token, None)
        assert not verify_csrf_token(token, "")


class TestAuthorizationRules:
    def test_active_reader_admin_and_suspended_boundaries(self) -> None:
        owner_id = uuid4()
        other_id = uuid4()

        reader = AuthenticatedUser(
            id=owner_id,
            username="reader1",
            display_name="Reader One",
            role="READER",
            status="active",
        )
        admin = AuthenticatedUser(
            id=other_id,
            username="admin1",
            display_name="Admin One",
            role="ADMIN",
            status="active",
        )
        suspended_admin = AuthenticatedUser(
            id=other_id,
            username="admin2",
            display_name="Suspended Admin",
            role="ADMIN",
            status="suspended",
        )

        assert is_active_user(reader)
        assert not is_admin_user(reader)
        assert can_modify_resource(reader, owner_id)
        assert not can_modify_resource(reader, other_id)

        assert is_active_user(admin)
        assert is_admin_user(admin)
        assert can_modify_resource(admin, owner_id)

        assert not is_active_user(suspended_admin)
        assert not is_admin_user(suspended_admin)
        assert not can_modify_resource(suspended_admin, other_id)


class TestDomainIsolation:
    def test_auth_domain_module_has_no_framework_or_infra_imports(self) -> None:
        domain_file = Path(__file__).resolve().parents[1] / "app" / "domain" / "auth.py"
        tree = ast.parse(domain_file.read_text("utf-8"))
        forbidden = {
            "fastapi",
            "starlette",
            "pydantic",
            "sqlalchemy",
            "asyncpg",
            "redis",
            "httpx",
            "jwt",
            "cryptography",
        }
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported.add(alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
        assert imported.isdisjoint(forbidden)
