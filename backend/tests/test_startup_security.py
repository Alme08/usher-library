"""Unit tests for the fail-closed production startup security guard."""

from __future__ import annotations

import pytest

from app.domain.startup_security import (
    InsecureProductionConfigError,
    StartupSecurityInputs,
    validate_production_security_config,
)


def test_allows_local_http_development_defaults() -> None:
    validate_production_security_config(
        StartupSecurityInputs(
            app_origin="http://localhost:5173",
            trust_proxy_headers=False,
            session_cookie_secure=False,
            postgres_password="change_me_in_local_env",
            database_url="postgresql+asyncpg://usher:change_me_in_local_env@postgres:5432/usher_library",
            keycloak_client_secret="change_me_in_local_env",
        )
    )


def test_accepts_valid_https_production_configuration() -> None:
    validate_production_security_config(
        StartupSecurityInputs(
            app_origin="https://usher.example.com",
            trust_proxy_headers=True,
            session_cookie_secure=True,
            postgres_password="real-random-pg-secret-9481",
            database_url="postgresql+asyncpg://usher:real-random-pg-secret-9481@postgres:5432/usher_library",
            keycloak_client_secret="real-random-oidc-secret-7712",
        )
    )


def test_accepts_valid_generic_oidc_cloud_production_configuration() -> None:
    validate_production_security_config(
        StartupSecurityInputs(
            app_origin="https://usher-library.vercel.app",
            trust_proxy_headers=True,
            session_cookie_secure=True,
            postgres_password="change_me_in_local_env",
            database_url="postgresql://neondb_owner:real-neon-secret@ep-cool.neon.tech/neondb?sslmode=require",
            keycloak_client_secret="change_me_in_local_env",
            oidc_issuer_url="https://usher-abc123.us1.zitadel.cloud",
            oidc_client_id="304819283712@usher_library",
            oidc_client_secret="real-zitadel-client-secret-9981",
        )
    )


def test_allows_http_generic_oidc_issuer_in_local_development() -> None:
    validate_production_security_config(
        StartupSecurityInputs(
            app_origin="http://localhost:5173",
            trust_proxy_headers=False,
            session_cookie_secure=False,
            postgres_password="change_me_in_local_env",
            database_url="postgresql+asyncpg://usher:change_me_in_local_env@postgres:5432/usher_library",
            keycloak_client_secret="change_me_in_local_env",
            oidc_issuer_url="http://localhost:8080/realms/usher-library",
            oidc_client_id="usher-library-backend",
            oidc_client_secret="change_me_in_local_env",
        )
    )


@pytest.mark.parametrize(
    "overrides",
    [
        {"session_cookie_secure": False},
        {"oidc_issuer_url": "http://usher.zitadel.cloud"},
        {"oidc_client_id": ""},
        {"oidc_client_id": "change_me_in_local_env"},
        {"oidc_client_secret": ""},
        {"oidc_client_secret": "change_me_in_local_env"},
        {"database_url": "postgresql://user:change_me_in_local_env@ep.neon.tech/neondb"},
        {"database_url": "postgresql://user@ep.neon.tech/neondb?sslmode=require"},
    ],
)
def test_rejects_insecure_generic_oidc_cloud_production_config(
    overrides: dict[str, object],
) -> None:
    base: dict[str, object] = {
        "app_origin": "https://usher-library.vercel.app",
        "trust_proxy_headers": True,
        "session_cookie_secure": True,
        "postgres_password": "change_me_in_local_env",
        "database_url": "postgresql://neondb_owner:real-neon-secret@ep.neon.tech/neondb?sslmode=require",
        "keycloak_client_secret": "change_me_in_local_env",
        "oidc_issuer_url": "https://usher-abc123.us1.zitadel.cloud",
        "oidc_client_id": "304819283712@usher_library",
        "oidc_client_secret": "real-zitadel-client-secret-9981",
    }
    base.update(overrides)
    with pytest.raises(InsecureProductionConfigError):
        validate_production_security_config(StartupSecurityInputs(**base))  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "overrides",
    [
        {"session_cookie_secure": False},
        {"postgres_password": "change_me_in_local_env"},
        {"postgres_password": "   "},
        {"database_url": "postgresql+asyncpg://usher:change_me_in_local_env@postgres:5432/db"},
        {"keycloak_client_secret": "change_me_in_local_env"},
        {
            "app_origin": "http://internal",
            "trust_proxy_headers": True,
            "keycloak_client_secret": "changeme",
        },
    ],
)
def test_rejects_placeholder_secrets_or_insecure_cookies_in_production(
    overrides: dict[str, object],
) -> None:
    base: dict[str, object] = {
        "app_origin": "https://usher.example.com",
        "trust_proxy_headers": True,
        "session_cookie_secure": True,
        "postgres_password": "real-pg-password",
        "database_url": "postgresql+asyncpg://usher:real-pg-password@postgres:5432/usher_library",
        "keycloak_client_secret": "real-kc-secret",
    }
    base.update(overrides)
    with pytest.raises(InsecureProductionConfigError):
        validate_production_security_config(StartupSecurityInputs(**base))  # type: ignore[arg-type]
