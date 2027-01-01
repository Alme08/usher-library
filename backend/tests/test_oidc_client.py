"""Offline tests for GenericOidcClient discovery, token exchange, and security guards."""

from __future__ import annotations

import base64
import json
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

from app.api.auth import build_oidc_client
from app.application.auth_service import (
    AuthenticationFailedError,
    AuthInfrastructureError,
)
from app.core.config import Settings
from app.infrastructure.oidc_client import GenericOidcClient, KeycloakOidcClient


def _make_rsa_key(kid: str) -> tuple[object, dict[str, Any]]:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = json.loads(RSAAlgorithm.to_jwk(private_key.public_key()))
    jwk["kid"] = kid
    jwk["use"] = "sig"
    jwk["alg"] = "RS256"
    return private_key, jwk


def _sign_id_token(
    private_key: object,
    *,
    kid: str,
    issuer: str,
    client_id: str,
    nonce: str,
    sub: str = "zitadel-user-42",
) -> str:
    now = datetime.now(UTC)
    payload = {
        "iss": issuer,
        "sub": sub,
        "aud": client_id,
        "azp": client_id,
        "nonce": nonce,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=5)).timestamp()),
        "preferred_username": "madeline",
        "name": "Madeline Usher",
        "email": "madeline@example.test",
    }
    return jwt.encode(payload, private_key, algorithm="RS256", headers={"kid": kid})


def _zitadel_discovery(issuer: str = "https://usher.us1.zitadel.cloud") -> dict[str, Any]:
    base = issuer.rstrip("/")
    return {
        "issuer": issuer,
        "authorization_endpoint": f"{base}/oauth/v2/authorize",
        "token_endpoint": f"{base}/oauth/v2/token",
        "jwks_uri": f"{base}/oauth/v2/keys",
        "end_session_endpoint": f"{base}/oidc/v1/end_session",
    }


@pytest.mark.asyncio
async def test_discovers_endpoints_caches_metadata_and_builds_pkce_urls() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if request.url.path == "/.well-known/openid-configuration":
            return httpx.Response(200, json=_zitadel_discovery())
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        client = GenericOidcClient(
            issuer_url="https://usher.us1.zitadel.cloud",
            client_id="client-123",
            client_secret="super-secret",
            http_client=http_client,
        )
        auth_url = await client.build_authorization_url(
            state="st-1",
            nonce="nc-1",
            code_challenge="ch-1",
            redirect_uri="https://usher.vercel.app/auth/callback",
        )
        logout_url = await client.build_logout_url(
            post_logout_redirect_uri="https://usher.vercel.app/",
            id_token_hint="hint-jwt",
        )

    assert len(calls) == 1
    parsed_auth = urlsplit(auth_url)
    assert parsed_auth.scheme == "https"
    assert parsed_auth.netloc == "usher.us1.zitadel.cloud"
    assert parsed_auth.path == "/oauth/v2/authorize"
    auth_qs = parse_qs(parsed_auth.query)
    assert auth_qs["client_id"] == ["client-123"]
    assert auth_qs["code_challenge"] == ["ch-1"]
    assert auth_qs["code_challenge_method"] == ["S256"]
    assert auth_qs["state"] == ["st-1"]
    assert auth_qs["nonce"] == ["nc-1"]

    assert logout_url is not None
    parsed_logout = urlsplit(logout_url)
    assert parsed_logout.path == "/oidc/v1/end_session"
    logout_qs = parse_qs(parsed_logout.query)
    assert logout_qs["post_logout_redirect_uri"] == ["https://usher.vercel.app/"]
    assert logout_qs["id_token_hint"] == ["hint-jwt"]


@pytest.mark.asyncio
async def test_returns_none_logout_url_when_provider_omits_end_session_endpoint() -> None:
    discovery = _zitadel_discovery()
    del discovery["end_session_endpoint"]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/.well-known/openid-configuration":
            return httpx.Response(200, json=discovery)
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        client = GenericOidcClient(
            issuer_url="https://usher.us1.zitadel.cloud",
            client_id="client-123",
            client_secret="super-secret",
            http_client=http_client,
        )
        logout_url = await client.build_logout_url(
            post_logout_redirect_uri="https://usher.vercel.app/",
        )

    assert logout_url is None


@pytest.mark.asyncio
@pytest.mark.parametrize("auth_method", ["client_secret_post", "client_secret_basic"])
async def test_exchanges_code_verifies_rs256_and_handles_trailing_slash_issuer(
    auth_method: str,
) -> None:
    private_key, jwk = _make_rsa_key("kid-v1")
    # Providers like Auth0 emit a trailing slash in `iss` even when configured without one.
    discovered_issuer = "https://usher.us1.zitadel.cloud/"
    id_token = _sign_id_token(
        private_key,
        kid="kid-v1",
        issuer=discovered_issuer,
        client_id="client-123",
        nonce="nonce-abc",
    )
    observed_token_request: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/.well-known/openid-configuration":
            return httpx.Response(200, json=_zitadel_discovery(discovered_issuer))
        if request.url.path == "/oauth/v2/token":
            observed_token_request["auth"] = request.headers.get("authorization")
            observed_token_request["body"] = parse_qs(request.content.decode("utf-8"))
            return httpx.Response(200, json={"id_token": id_token, "access_token": "opaque"})
        if request.url.path == "/oauth/v2/keys":
            return httpx.Response(200, json={"keys": [jwk]})
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        client = GenericOidcClient(
            issuer_url="https://usher.us1.zitadel.cloud",
            client_id="client-123",
            client_secret="super-secret",
            token_auth_method=auth_method,  # type: ignore[arg-type]
            http_client=http_client,
        )
        verified = await client.exchange_code_and_verify(
            code="auth-code-99",
            code_verifier="pkce-verifier-99",
            expected_nonce="nonce-abc",
            redirect_uri="https://usher.vercel.app/auth/callback",
        )

    assert verified.identity.subject == "zitadel-user-42"
    assert verified.identity.preferred_username == "madeline"
    assert verified.identity.display_name == "Madeline Usher"
    assert verified.id_token == id_token

    if auth_method == "client_secret_basic":
        expected_b64 = base64.b64encode(b"client-123:super-secret").decode("ascii")
        assert observed_token_request["auth"] == f"Basic {expected_b64}"
        assert "client_secret" not in observed_token_request["body"]
    else:
        assert observed_token_request["auth"] is None
        assert observed_token_request["body"]["client_id"] == ["client-123"]
        assert observed_token_request["body"]["client_secret"] == ["super-secret"]


@pytest.mark.asyncio
async def test_refreshes_jwks_once_on_signing_key_rotation() -> None:
    old_key, old_jwk = _make_rsa_key("kid-old")
    new_key, new_jwk = _make_rsa_key("kid-new")
    _ = old_key
    jwks_fetches = 0

    id_token = _sign_id_token(
        new_key,
        kid="kid-new",
        issuer="https://usher.us1.zitadel.cloud",
        client_id="client-123",
        nonce="nonce-rot",
    )

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal jwks_fetches
        if request.url.path == "/.well-known/openid-configuration":
            return httpx.Response(200, json=_zitadel_discovery())
        if request.url.path == "/oauth/v2/token":
            return httpx.Response(200, json={"id_token": id_token})
        if request.url.path == "/oauth/v2/keys":
            jwks_fetches += 1
            return httpx.Response(200, json={"keys": [old_jwk if jwks_fetches == 1 else new_jwk]})
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        client = GenericOidcClient(
            issuer_url="https://usher.us1.zitadel.cloud",
            client_id="client-123",
            client_secret="super-secret",
            http_client=http_client,
        )
        verified = await client.exchange_code_and_verify(
            code="code-rot",
            code_verifier="verifier-rot",
            expected_nonce="nonce-rot",
            redirect_uri="https://usher.vercel.app/auth/callback",
        )

    assert jwks_fetches == 2
    assert verified.identity.subject == "zitadel-user-42"


@pytest.mark.asyncio
async def test_rejects_discovery_issuer_mismatch_fail_closed() -> None:
    bad_discovery = _zitadel_discovery("https://evil.example.com")

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=bad_discovery)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        client = GenericOidcClient(
            issuer_url="https://usher.us1.zitadel.cloud",
            client_id="client-123",
            client_secret="super-secret",
            http_client=http_client,
        )
        with pytest.raises(AuthInfrastructureError, match="issuer mismatch"):
            await client.build_authorization_url(
                state="s",
                nonce="n",
                code_challenge="c",
                redirect_uri="https://usher.vercel.app/auth/callback",
            )


@pytest.mark.asyncio
async def test_rejects_http_downgrade_in_https_discovery_fail_closed() -> None:
    downgraded = _zitadel_discovery()
    downgraded["token_endpoint"] = "http://usher.us1.zitadel.cloud/oauth/v2/token"

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=downgraded)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        client = GenericOidcClient(
            issuer_url="https://usher.us1.zitadel.cloud",
            client_id="client-123",
            client_secret="super-secret",
            http_client=http_client,
        )
        with pytest.raises(AuthInfrastructureError, match="non-HTTPS"):
            await client.build_authorization_url(
                state="s",
                nonce="n",
                code_challenge="c",
                redirect_uri="https://usher.vercel.app/auth/callback",
            )


@pytest.mark.asyncio
async def test_rejects_invalid_token_exchange_response() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/.well-known/openid-configuration":
            return httpx.Response(200, json=_zitadel_discovery())
        if request.url.path == "/oauth/v2/token":
            return httpx.Response(400, json={"error": "invalid_grant"})
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        client = GenericOidcClient(
            issuer_url="https://usher.us1.zitadel.cloud",
            client_id="client-123",
            client_secret="super-secret",
            http_client=http_client,
        )
        with pytest.raises(AuthenticationFailedError):
            await client.exchange_code_and_verify(
                code="bad-code",
                code_verifier="bad-verifier",
                expected_nonce="nonce",
                redirect_uri="https://usher.vercel.app/auth/callback",
            )


def test_settings_and_factory_select_oidc_client_and_respect_port_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("BACKEND_PORT", raising=False)
    monkeypatch.setenv("PORT", "10000")
    cloud_settings = Settings(
        oidc_issuer_url="https://usher.us1.zitadel.cloud",
        oidc_client_id="client-123",
        oidc_client_secret="secret-123",
        oidc_token_auth_method="client_secret_basic",
    )
    assert cloud_settings.backend_port == 10000
    assert isinstance(build_oidc_client(cloud_settings), GenericOidcClient)

    local_settings = Settings(oidc_issuer_url=None)
    assert isinstance(build_oidc_client(local_settings), KeycloakOidcClient)
