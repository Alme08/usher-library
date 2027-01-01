"""OIDC HTTP clients (Keycloak and standard OIDC Discovery) and RS256/JWKS verifier.

``KeycloakOidcClient`` separates ``keycloak_public_url`` (browser-facing
authorization/logout endpoints and expected ``iss`` claim) from
``keycloak_internal_url`` (backend-to-Keycloak token exchange and JWKS
retrieval over the internal Docker network).

``GenericOidcClient`` discovers endpoints from
``/.well-known/openid-configuration`` for managed OIDC providers (Zitadel,
Auth0, Clerk, etc.) with fail-closed issuer and HTTPS validation.
"""

from __future__ import annotations

import hmac
import json
import logging
import time
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import urlencode

import httpx
import jwt
from jwt import InvalidTokenError
from jwt.algorithms import RSAAlgorithm

from app.application.auth_service import (
    AuthenticationFailedError,
    AuthInfrastructureError,
    VerifiedOidcTokens,
)
from app.domain.auth import OidcIdentity

logger = logging.getLogger("app.infrastructure.oidc_client")

_ALLOWED_JWT_ALGORITHMS = ["RS256"]


def verify_id_token_with_jwks(
    id_token: str,
    jwks: dict[str, Any],
    *,
    expected_issuer: str,
    expected_client_id: str,
    expected_nonce: str,
) -> OidcIdentity:
    """Verify a Keycloak OIDC ID token using RSA public keys from a JWKS document.

    Enforces RS256 exclusively (blocking HS256 / ``none`` algorithm confusion),
    signature validity, ``iss``, ``aud``, optional ``azp``, ``exp``, ``iat``,
    and constant-time ``nonce`` equality.
    """
    try:
        header = jwt.get_unverified_header(id_token)
    except InvalidTokenError as exc:
        raise AuthenticationFailedError("Malformed ID token header.") from exc

    if header.get("alg") != "RS256":
        raise AuthenticationFailedError("Unsupported ID token signing algorithm.")

    kid = header.get("kid")
    keys = jwks.get("keys")
    if not isinstance(keys, list) or not keys:
        raise AuthenticationFailedError("Identity provider JWKS contains no keys.")

    matched_jwk = None
    for candidate in keys:
        if not isinstance(candidate, dict):
            continue
        if candidate.get("kty") != "RSA":
            continue
        if kid is not None and candidate.get("kid") != kid:
            continue
        matched_jwk = candidate
        break

    if matched_jwk is None:
        raise AuthenticationFailedError("No matching RSA signing key found in JWKS.")

    try:
        public_key = RSAAlgorithm.from_jwk(json.dumps(matched_jwk))
        claims = jwt.decode(
            id_token,
            key=public_key,
            algorithms=_ALLOWED_JWT_ALGORITHMS,
            audience=expected_client_id,
            issuer=expected_issuer,
            options={
                "require": ["sub", "iss", "aud", "exp", "iat", "nonce"],
                "verify_signature": True,
                "verify_exp": True,
                "verify_iat": True,
                "verify_iss": True,
                "verify_aud": True,
            },
        )
    except InvalidTokenError as exc:
        raise AuthenticationFailedError("ID token verification failed.") from exc

    token_nonce = claims.get("nonce")
    if not isinstance(token_nonce, str) or not hmac.compare_digest(token_nonce, expected_nonce):
        raise AuthenticationFailedError("ID token nonce mismatch.")

    azp = claims.get("azp")
    if azp is not None and azp != expected_client_id:
        raise AuthenticationFailedError("ID token authorized party mismatch.")

    subject = claims.get("sub")
    if not isinstance(subject, str) or not subject.strip():
        raise AuthenticationFailedError("ID token missing subject.")

    preferred_username = claims.get("preferred_username")
    display_name = claims.get("name")
    email = claims.get("email")

    return OidcIdentity(
        subject=subject.strip(),
        preferred_username=str(preferred_username) if preferred_username is not None else None,
        display_name=str(display_name) if display_name is not None else None,
        email=str(email) if email is not None else None,
    )


class KeycloakOidcClient:
    """Confidential OIDC client talking to Keycloak over internal HTTP."""

    def __init__(
        self,
        *,
        realm: str,
        public_url: str,
        internal_url: str,
        client_id: str,
        client_secret: str,
        timeout_seconds: float = 5.0,
        jwks_ttl_seconds: float = 300.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._realm = realm
        self._public_base = f"{public_url.rstrip('/')}/realms/{realm}"
        self._internal_base = f"{internal_url.rstrip('/')}/realms/{realm}"
        self._client_id = client_id
        self._client_secret = client_secret
        self._timeout_seconds = timeout_seconds
        self._jwks_ttl_seconds = jwks_ttl_seconds
        self._http_client = http_client
        self._owns_http_client = http_client is None
        self._jwks_cache: dict[str, Any] | None = None
        self._jwks_fetched_at: float = 0.0

    def _get_http_client(self) -> httpx.AsyncClient:
        if self._http_client is None:
            self._http_client = httpx.AsyncClient(timeout=self._timeout_seconds)
        return self._http_client

    async def build_authorization_url(
        self,
        *,
        state: str,
        nonce: str,
        code_challenge: str,
        redirect_uri: str,
    ) -> str:
        params = urlencode(
            {
                "response_type": "code",
                "client_id": self._client_id,
                "redirect_uri": redirect_uri,
                "scope": "openid profile email",
                "state": state,
                "nonce": nonce,
                "code_challenge": code_challenge,
                "code_challenge_method": "S256",
            }
        )
        return f"{self._public_base}/protocol/openid-connect/auth?{params}"

    async def build_logout_url(
        self,
        *,
        post_logout_redirect_uri: str,
        id_token_hint: str | None = None,
    ) -> str | None:
        params: dict[str, str] = {
            "client_id": self._client_id,
            "post_logout_redirect_uri": post_logout_redirect_uri,
        }
        if id_token_hint:
            params["id_token_hint"] = id_token_hint
        return f"{self._public_base}/protocol/openid-connect/logout?{urlencode(params)}"

    async def _fetch_jwks(self, *, force_refresh: bool = False) -> dict[str, Any]:
        now = time.monotonic()
        if (
            not force_refresh
            and self._jwks_cache is not None
            and (now - self._jwks_fetched_at) < self._jwks_ttl_seconds
        ):
            return self._jwks_cache

        jwks_url = f"{self._internal_base}/protocol/openid-connect/certs"
        try:
            response = await self._get_http_client().get(jwks_url)
        except httpx.HTTPError as exc:
            raise AuthInfrastructureError(
                f"identity provider JWKS unreachable: {type(exc).__name__}"
            ) from exc

        if response.status_code != 200:
            raise AuthInfrastructureError(
                f"identity provider JWKS returned status {response.status_code}"
            )

        try:
            payload = response.json()
        except ValueError as exc:
            raise AuthInfrastructureError("identity provider returned invalid JWKS JSON") from exc

        if not isinstance(payload, dict) or not isinstance(payload.get("keys"), list):
            raise AuthInfrastructureError("identity provider JWKS payload malformed")

        self._jwks_cache = payload
        self._jwks_fetched_at = now
        return payload

    async def exchange_code_and_verify(
        self,
        *,
        code: str,
        code_verifier: str,
        expected_nonce: str,
        redirect_uri: str,
    ) -> VerifiedOidcTokens:
        token_url = f"{self._internal_base}/protocol/openid-connect/token"
        form_data = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "client_id": self._client_id,
            "client_secret": self._client_secret,
            "code_verifier": code_verifier,
        }

        try:
            response = await self._get_http_client().post(token_url, data=form_data)
        except httpx.HTTPError as exc:
            raise AuthInfrastructureError(
                f"identity provider token endpoint unreachable: {type(exc).__name__}"
            ) from exc

        if response.status_code >= 500:
            raise AuthInfrastructureError(
                f"identity provider token endpoint returned status {response.status_code}"
            )
        if response.status_code != 200:
            raise AuthenticationFailedError("Authorization code exchange rejected.")

        try:
            token_payload = response.json()
        except ValueError as exc:
            raise AuthInfrastructureError("identity provider returned invalid token JSON") from exc

        id_token = token_payload.get("id_token") if isinstance(token_payload, dict) else None
        if not isinstance(id_token, str) or not id_token:
            raise AuthenticationFailedError("Identity provider response missing ID token.")

        jwks = await self._fetch_jwks(force_refresh=False)
        try:
            identity = verify_id_token_with_jwks(
                id_token,
                jwks,
                expected_issuer=self._public_base,
                expected_client_id=self._client_id,
                expected_nonce=expected_nonce,
            )
        except AuthenticationFailedError:
            # Retry once with a fresh JWKS fetch in case Keycloak rotated signing keys.
            refreshed_jwks = await self._fetch_jwks(force_refresh=True)
            identity = verify_id_token_with_jwks(
                id_token,
                refreshed_jwks,
                expected_issuer=self._public_base,
                expected_client_id=self._client_id,
                expected_nonce=expected_nonce,
            )

        return VerifiedOidcTokens(identity=identity, id_token=id_token)

    async def close(self) -> None:
        if self._http_client is not None and self._owns_http_client:
            try:
                await self._http_client.aclose()
            except Exception as exc:  # noqa: BLE001 - best-effort shutdown cleanup
                logger.warning("OIDC HTTP client close failed: %s", exc)
            finally:
                self._http_client = None


@dataclass(frozen=True)
class _OidcDiscoveryMetadata:
    """Validated subset of ``/.well-known/openid-configuration``."""

    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    jwks_uri: str
    end_session_endpoint: str | None


class GenericOidcClient:
    """Standard confidential OIDC client configured via OpenID Connect Discovery."""

    def __init__(
        self,
        *,
        issuer_url: str,
        client_id: str,
        client_secret: str,
        token_auth_method: Literal["client_secret_post", "client_secret_basic"] = (
            "client_secret_post"
        ),
        end_session_endpoint_override: str | None = None,
        timeout_seconds: float = 5.0,
        discovery_ttl_seconds: float = 300.0,
        jwks_ttl_seconds: float = 300.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._configured_issuer = issuer_url.strip()
        self._client_id = client_id
        self._client_secret = client_secret
        self._token_auth_method = token_auth_method
        self._end_session_endpoint_override = (
            end_session_endpoint_override.strip()
            if end_session_endpoint_override and end_session_endpoint_override.strip()
            else None
        )
        self._timeout_seconds = timeout_seconds
        self._discovery_ttl_seconds = discovery_ttl_seconds
        self._jwks_ttl_seconds = jwks_ttl_seconds
        self._http_client = http_client
        self._owns_http_client = http_client is None
        self._discovery_cache: _OidcDiscoveryMetadata | None = None
        self._discovery_fetched_at: float = 0.0
        self._jwks_cache: dict[str, Any] | None = None
        self._jwks_fetched_at: float = 0.0

    def _get_http_client(self) -> httpx.AsyncClient:
        if self._http_client is None:
            self._http_client = httpx.AsyncClient(timeout=self._timeout_seconds)
        return self._http_client

    def _require_https_if_configured(self, label: str, url: str) -> None:
        if self._configured_issuer.lower().startswith("https://") and not url.lower().startswith(
            "https://"
        ):
            raise AuthInfrastructureError(
                f"OIDC discovery returned non-HTTPS {label}"
            )

    async def _fetch_discovery(self, *, force_refresh: bool = False) -> _OidcDiscoveryMetadata:
        now = time.monotonic()
        if (
            not force_refresh
            and self._discovery_cache is not None
            and (now - self._discovery_fetched_at) < self._discovery_ttl_seconds
        ):
            return self._discovery_cache

        discovery_url = (
            f"{self._configured_issuer.rstrip('/')}/.well-known/openid-configuration"
        )
        try:
            response = await self._get_http_client().get(discovery_url)
        except httpx.HTTPError as exc:
            raise AuthInfrastructureError(
                f"OIDC discovery document unreachable: {type(exc).__name__}"
            ) from exc

        if response.status_code != 200:
            raise AuthInfrastructureError(
                f"OIDC discovery document returned status {response.status_code}"
            )

        try:
            payload = response.json()
        except ValueError as exc:
            raise AuthInfrastructureError("OIDC discovery returned invalid JSON") from exc

        if not isinstance(payload, dict):
            raise AuthInfrastructureError("OIDC discovery payload malformed")

        required_fields = (
            "issuer",
            "authorization_endpoint",
            "token_endpoint",
            "jwks_uri",
        )
        extracted: dict[str, str] = {}
        for field in required_fields:
            raw = payload.get(field)
            if not isinstance(raw, str) or not raw.strip():
                raise AuthInfrastructureError(f"OIDC discovery missing required field '{field}'")
            extracted[field] = raw.strip()

        if extracted["issuer"].rstrip("/") != self._configured_issuer.rstrip("/"):
            raise AuthInfrastructureError("OIDC discovery issuer mismatch")

        end_session_raw = payload.get("end_session_endpoint")
        end_session_endpoint = (
            end_session_raw.strip()
            if isinstance(end_session_raw, str) and end_session_raw.strip()
            else None
        )
        if self._end_session_endpoint_override is not None:
            end_session_endpoint = self._end_session_endpoint_override

        self._require_https_if_configured(
            "authorization_endpoint", extracted["authorization_endpoint"]
        )
        self._require_https_if_configured("token_endpoint", extracted["token_endpoint"])
        self._require_https_if_configured("jwks_uri", extracted["jwks_uri"])
        if end_session_endpoint is not None:
            self._require_https_if_configured("end_session_endpoint", end_session_endpoint)

        metadata = _OidcDiscoveryMetadata(
            issuer=extracted["issuer"],
            authorization_endpoint=extracted["authorization_endpoint"],
            token_endpoint=extracted["token_endpoint"],
            jwks_uri=extracted["jwks_uri"],
            end_session_endpoint=end_session_endpoint,
        )
        self._discovery_cache = metadata
        self._discovery_fetched_at = now
        return metadata

    async def build_authorization_url(
        self,
        *,
        state: str,
        nonce: str,
        code_challenge: str,
        redirect_uri: str,
    ) -> str:
        metadata = await self._fetch_discovery()
        params = urlencode(
            {
                "response_type": "code",
                "client_id": self._client_id,
                "redirect_uri": redirect_uri,
                "scope": "openid profile email",
                "state": state,
                "nonce": nonce,
                "code_challenge": code_challenge,
                "code_challenge_method": "S256",
            }
        )
        separator = "&" if "?" in metadata.authorization_endpoint else "?"
        return f"{metadata.authorization_endpoint}{separator}{params}"

    async def build_logout_url(
        self,
        *,
        post_logout_redirect_uri: str,
        id_token_hint: str | None = None,
    ) -> str | None:
        metadata = await self._fetch_discovery()
        if not metadata.end_session_endpoint:
            return None
        params: dict[str, str] = {
            "client_id": self._client_id,
            "post_logout_redirect_uri": post_logout_redirect_uri,
        }
        if id_token_hint:
            params["id_token_hint"] = id_token_hint
        separator = "&" if "?" in metadata.end_session_endpoint else "?"
        return f"{metadata.end_session_endpoint}{separator}{urlencode(params)}"

    async def _fetch_jwks(
        self,
        jwks_uri: str,
        *,
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        now = time.monotonic()
        if (
            not force_refresh
            and self._jwks_cache is not None
            and (now - self._jwks_fetched_at) < self._jwks_ttl_seconds
        ):
            return self._jwks_cache

        try:
            response = await self._get_http_client().get(jwks_uri)
        except httpx.HTTPError as exc:
            raise AuthInfrastructureError(
                f"identity provider JWKS unreachable: {type(exc).__name__}"
            ) from exc

        if response.status_code != 200:
            raise AuthInfrastructureError(
                f"identity provider JWKS returned status {response.status_code}"
            )

        try:
            payload = response.json()
        except ValueError as exc:
            raise AuthInfrastructureError("identity provider returned invalid JWKS JSON") from exc

        if not isinstance(payload, dict) or not isinstance(payload.get("keys"), list):
            raise AuthInfrastructureError("identity provider JWKS payload malformed")

        self._jwks_cache = payload
        self._jwks_fetched_at = now
        return payload

    async def exchange_code_and_verify(
        self,
        *,
        code: str,
        code_verifier: str,
        expected_nonce: str,
        redirect_uri: str,
    ) -> VerifiedOidcTokens:
        metadata = await self._fetch_discovery()
        form_data: dict[str, str] = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "code_verifier": code_verifier,
        }
        request_auth: httpx.BasicAuth | None = None
        if self._token_auth_method == "client_secret_basic":
            request_auth = httpx.BasicAuth(self._client_id, self._client_secret)
        else:
            form_data["client_id"] = self._client_id
            form_data["client_secret"] = self._client_secret

        try:
            response = await self._get_http_client().post(
                metadata.token_endpoint,
                data=form_data,
                auth=request_auth,
            )
        except httpx.HTTPError as exc:
            raise AuthInfrastructureError(
                f"identity provider token endpoint unreachable: {type(exc).__name__}"
            ) from exc

        if response.status_code >= 500:
            raise AuthInfrastructureError(
                f"identity provider token endpoint returned status {response.status_code}"
            )
        if response.status_code != 200:
            raise AuthenticationFailedError("Authorization code exchange rejected.")

        try:
            token_payload = response.json()
        except ValueError as exc:
            raise AuthInfrastructureError("identity provider returned invalid token JSON") from exc

        id_token = token_payload.get("id_token") if isinstance(token_payload, dict) else None
        if not isinstance(id_token, str) or not id_token:
            raise AuthenticationFailedError("Identity provider response missing ID token.")

        jwks = await self._fetch_jwks(metadata.jwks_uri, force_refresh=False)
        try:
            identity = verify_id_token_with_jwks(
                id_token,
                jwks,
                expected_issuer=metadata.issuer,
                expected_client_id=self._client_id,
                expected_nonce=expected_nonce,
            )
        except AuthenticationFailedError:
            # Retry once with fresh JWKS in case the identity provider rotated keys.
            refreshed_jwks = await self._fetch_jwks(metadata.jwks_uri, force_refresh=True)
            identity = verify_id_token_with_jwks(
                id_token,
                refreshed_jwks,
                expected_issuer=metadata.issuer,
                expected_client_id=self._client_id,
                expected_nonce=expected_nonce,
            )

        return VerifiedOidcTokens(identity=identity, id_token=id_token)

    async def close(self) -> None:
        if self._http_client is not None and self._owns_http_client:
            try:
                await self._http_client.aclose()
            except Exception as exc:  # noqa: BLE001 - best-effort shutdown cleanup
                logger.warning("OIDC HTTP client close failed: %s", exc)
            finally:
                self._http_client = None
