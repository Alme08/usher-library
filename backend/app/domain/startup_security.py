"""Pure production-configuration security guard evaluated before backend startup.

Prevents accidental production deployments that still carry local development
placeholder credentials or insecure session cookie settings when serving over
HTTPS or behind a trusted reverse proxy.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from app.domain.db_url import normalize_postgres_url

_PLACEHOLDER_MARKERS: Final[tuple[str, ...]] = (
    "change_me",
    "changeme",
    "replace_me",
)


class InsecureProductionConfigError(ValueError):
    """Raised when production startup detects placeholder secrets or insecure cookies."""


@dataclass(frozen=True)
class StartupSecurityInputs:
    """Minimal security-relevant settings checked before serving traffic."""

    app_origin: str
    trust_proxy_headers: bool
    session_cookie_secure: bool
    postgres_password: str
    database_url: str
    keycloak_client_secret: str
    oidc_issuer_url: str | None = None
    oidc_client_id: str = ""
    oidc_client_secret: str = ""


def _looks_like_placeholder(value: str) -> bool:
    normalized = value.strip().lower()
    if not normalized:
        return True
    return any(marker in normalized for marker in _PLACEHOLDER_MARKERS)


def is_production_mode(inputs: StartupSecurityInputs) -> bool:
    """Return True when configured for HTTPS or behind a trusted production edge proxy."""
    return inputs.app_origin.strip().lower().startswith("https://") or inputs.trust_proxy_headers


def validate_production_security_config(inputs: StartupSecurityInputs) -> None:
    """Abort startup fail-closed if production mode uses insecure defaults or placeholders."""
    if not is_production_mode(inputs):
        return

    violations: list[str] = []
    if not inputs.session_cookie_secure:
        violations.append("SESSION_COOKIE_SECURE must be true in production")

    if _looks_like_placeholder(inputs.database_url):
        violations.append("DATABASE_URL must not contain a placeholder password")
    else:
        try:
            parsed_db = normalize_postgres_url(inputs.database_url)
        except ValueError as exc:
            violations.append(f"DATABASE_URL is invalid: {exc}")
        else:
            if not parsed_db.has_password:
                violations.append("DATABASE_URL must include a non-empty password in production")

    generic_issuer = (inputs.oidc_issuer_url or "").strip()
    if generic_issuer:
        if not generic_issuer.lower().startswith("https://"):
            violations.append("OIDC_ISSUER_URL must use https:// in production")
        if _looks_like_placeholder(inputs.oidc_client_id):
            violations.append("OIDC_CLIENT_ID must not be empty or a placeholder")
        if _looks_like_placeholder(inputs.oidc_client_secret):
            violations.append("OIDC_CLIENT_SECRET must not be empty or a placeholder")
    else:
        if _looks_like_placeholder(inputs.postgres_password):
            violations.append("POSTGRES_PASSWORD must not be empty or a placeholder")
        if _looks_like_placeholder(inputs.keycloak_client_secret):
            violations.append("KEYCLOAK_CLIENT_SECRET must not be empty or a placeholder")

    if violations:
        raise InsecureProductionConfigError("; ".join(violations))
