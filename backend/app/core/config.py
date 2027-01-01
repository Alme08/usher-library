"""Application settings loaded from environment variables.

This module is the single place where configuration values enter the
backend. All other modules read settings through `get_settings()` so
they never reach for `os.environ` directly. This keeps secrets out of
source code and makes the configuration surface auditable.

Only non-sensitive, environment-driven configuration lives here. Real
secrets remain in the local `.env` file which is git-ignored.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


def _default_content_dir() -> str:
    """Resolve the default content directory for both container and host layouts."""
    backend_root = Path(__file__).resolve().parents[2]
    container_path = backend_root / "content"
    if container_path.is_dir():
        return str(container_path)
    return str(backend_root.parent / "content")


class Settings(BaseSettings):
    """Typed application settings.

    Defaults are aligned with the development environment documented
    in `.env.example` so the application can be imported even when
    the environment file is missing. Production overrides are expected
    to be supplied through real environment variables.
    """

    # --- PostgreSQL ---
    postgres_host: str = Field(default="postgres")
    postgres_port: int = Field(default=5432)
    postgres_db: str = Field(default="usher_library")
    postgres_user: str = Field(default="usher")
    postgres_password: str = Field(default="change_me_in_local_env")

    # --- Redis ---
    redis_host: str = Field(default="redis")
    redis_port: int = Field(default=6379)
    redis_url: str = Field(default="redis://redis:6379/0")

    # --- Backend (FastAPI) ---
    database_url: str = Field(
        default="postgresql+asyncpg://usher:change_me_in_local_env@postgres:5432/usher_library"
    )
    backend_host: str = Field(default="0.0.0.0")
    backend_port: int = Field(
        default=8000,
        validation_alias=AliasChoices("backend_port", "BACKEND_PORT", "PORT"),
    )

    # --- Health probes ---
    # Short timeout for the connectivity probes. The /health endpoint
    # must respond quickly even when a dependency is hanging.
    probe_timeout_seconds: float = Field(default=1.0, ge=0.0)

    # --- Startup dependency wait ---
    # Total time the backend entrypoint will spend waiting for
    # PostgreSQL and Redis to become reachable before giving up and
    # exiting with a non-zero code. Must be large enough to cover the
    # typical Compose cold start of the database and the cache, while
    # still short enough that a developer notices a misconfiguration
    # within a reasonable wait.
    startup_timeout_seconds: float = Field(default=30.0, gt=0.0)
    startup_initial_delay: float = Field(default=0.5, gt=0.0)
    startup_max_delay: float = Field(default=5.0, gt=0.0)
    startup_backoff_factor: float = Field(default=2.0, gt=1.0)

    # --- Canonical book content & public read cache ---
    content_dir: str = Field(default_factory=_default_content_dir)
    book_cache_ttl_seconds: int = Field(default=300, ge=1)
    styles_cache_ttl_seconds: int = Field(default=300, ge=1)
    public_profile_cache_ttl_seconds: int = Field(default=120, ge=1)
    annotations_cache_ttl_seconds: int = Field(default=60, ge=1)

    # --- Authentication (OIDC) & server-side sessions ---
    app_origin: str = Field(default="http://localhost:5173")
    keycloak_realm: str = Field(default="usher-library")
    keycloak_public_url: str = Field(default="http://localhost:8080")
    keycloak_internal_url: str = Field(default="http://keycloak:8080")
    keycloak_client_id: str = Field(default="usher-library-backend")
    keycloak_client_secret: str = Field(default="change_me_in_local_env")
    # Optional generic OIDC Discovery settings (Zitadel, Auth0, Clerk, etc.).
    # When `oidc_issuer_url` is set, GenericOidcClient is used instead of Keycloak.
    oidc_issuer_url: str | None = Field(default=None)
    oidc_client_id: str = Field(default="")
    oidc_client_secret: str = Field(default="")
    oidc_token_auth_method: Literal["client_secret_post", "client_secret_basic"] = Field(
        default="client_secret_post"
    )
    oidc_discovery_ttl_seconds: float = Field(default=300.0, gt=0.0)
    oidc_end_session_endpoint: str | None = Field(default=None)
    session_cookie_name: str = Field(default="usher_session")
    session_cookie_secure: bool = Field(default=True)
    session_idle_timeout_seconds: int = Field(default=1800, ge=60)
    session_absolute_timeout_seconds: int = Field(default=604800, ge=60)
    oidc_login_state_ttl_seconds: int = Field(default=300, ge=30)
    oidc_timeout_seconds: float = Field(default=5.0, gt=0.0)

    # --- Rate limiting & reverse-proxy hardening ---
    rate_limit_enabled: bool = Field(default=True)
    rate_limit_window_seconds: int = Field(default=60, ge=1)
    rate_limit_auth_max: int = Field(default=20, ge=1)
    rate_limit_annotations_max: int = Field(default=30, ge=1)
    rate_limit_comments_max: int = Field(default=20, ge=1)
    rate_limit_profile_max: int = Field(default=10, ge=1)
    rate_limit_admin_max: int = Field(default=60, ge=1)
    trust_proxy_headers: bool = Field(default=False)

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide `Settings` instance.

    The result is cached so the environment is parsed exactly once per
    process. Tests can call `get_settings.cache_clear()` to force a
    re-read after monkey-patching environment variables.
    """
    return Settings()
