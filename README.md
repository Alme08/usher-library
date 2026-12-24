# Usher Library

Collaborative literary reading platform centered on *The Fall of the House of Usher* by Edgar Allan Poe.
The book is the protagonist; highlights, handwritten marginalia, contextual comments, and subtle Page Wear live quietly around the text rather than in a social feed.

## Features (v1)

- **Public reading without an account:** Book Mode (two-page desktop spread with responsive reflow) and Scroll Mode (desktop sidenotes and mobile continuous reading) with persistent canonical reading position.
- **Keycloak OIDC authentication & server-side sessions:** Authorization Code + PKCE (`S256`), RS256 JWKS verification, opaque `HttpOnly` / `Secure` / `SameSite=Lax` cookies, CSRF protection (`Origin` + `X-CSRF-Token`), and fail-closed Redis sessions.
- **Reader Identity (`/profile`):** Customizable display name, username, handwriting typeface, historical ink style, and paper texture (all self-hosted offline fonts and WCAG AA palettes).
- **Collaborative annotations & marginalia:** Canonical UTF-16 half-open text ranges (`[start_offset, end_offset)`), line-aligned margin notes on desktop, Genius-style numeric badges and Bottom Sheet on mobile, collective density by distinct readers, derived **Page Wear**, and a clean-edition *Hide marks* toggle.
- **Contextual flat comments:** Single-level editorial discussion attached directly to each annotation (`Annotation → Comment`) with reactive `comment_count`.
- **Administrative moderation (`/admin`):** Role-enforced `ADMIN` desk for hiding/restoring comments, removing annotations, suspending/reactivating accounts (with immediate Redis session revocation), changing roles with anti-lockout guardrails, and inspecting the append-only `audit_events` log.
- **Performance & production hardening:** Fail-open Redis read-through caching for books, styles, public profiles, and chapter annotations; fail-closed atomic Lua Redis rate limiting; HTTP security headers + `X-Request-ID`; and a production Caddy edge topology (`compose.prod.yaml`).

## Repository structure

```text
compose.yaml            Docker Compose for local development (Vite HMR + direct ports)
compose.prod.yaml       Docker Compose for production behind Caddy HTTPS
backend/                Python + FastAPI modular monolith, domain, Alembic migrations, CLI
frontend/               React + TypeScript + Vite SPA (pnpm)
infra/                  Keycloak dev realm export and Caddy production edge assets
content/                Canonical public-domain book source text
scripts/                Local CI mirror (verify.sh) and PostgreSQL backup/restore scripts
docs/                   Product vision, glossary, architecture, ADRs, deployment runbook & specs
```

## Prerequisites

The development environment runs entirely in containers:

- **Docker Engine** (24.x or newer)
- **Docker Compose v2**

## Quick start (local development)

1. Copy the example environment file:
   ```bash
   cp .env.example .env
   ```
2. Start the full development stack:
   ```bash
   docker compose up -d --build --wait
   ```
3. Open the reading room at http://localhost:5173/ (Keycloak admin console at http://localhost:8080/).

To promote your local reader account to `ADMIN` after signing in once:
```bash
docker compose exec backend python -m app.cli promote-admin <your_username>
```

Stop the environment with:
```bash
docker compose down
```
*(Avoid `down -v` if you want to keep your local PostgreSQL annotations and Keycloak users.)*

## Useful commands

```bash
# Backend lint & unit/security tests
docker compose exec backend sh -c "ruff check . && pytest -q"

# Frontend lint, typecheck, unit tests & production build
docker compose exec frontend sh -c "pnpm run lint && pnpm run typecheck && node --test && pnpm run build"

# Manual PostgreSQL backup (dev or prod)
COMPOSE_FILE=compose.yaml ./scripts/backup-db.sh
```

## Local verification (CI mirror)

Run the exact same four-stage verification suite that runs in GitHub Actions:

```bash
./scripts/verify.sh [backend|frontend|database|stack|all]
```

- `backend` — builds the backend image and runs `ruff check . && pytest -q`.
- `frontend` — builds the frontend image, runs `pnpm run lint && pnpm run typecheck && node --test && pnpm run build`, validates `compose.prod.yaml`, and builds/validates the production Caddy edge image (`caddy validate`).
- `database` — spins up disposable PostgreSQL + Redis, verifies `alembic upgrade head → downgrade base → upgrade head`, and runs all real PostgreSQL + Redis integration tests.
- `stack` — runs a full isolated Compose startup walkthrough (`-p usher-verify`) without touching development volumes.
- `all` (default) — runs all four sections in order.

## Production deployment

See [docs/deployment.md](docs/deployment.md) for the complete VPS deployment runbook (`compose.prod.yaml`, Caddy automatic HTTPS, Keycloak production setup, `promote-admin`, and PostgreSQL backup/restore procedures).

## Architecture & specs

- [docs/product/vision.md](docs/product/vision.md) & [docs/product/glossary.md](docs/product/glossary.md)
- [docs/architecture/](docs/architecture/) (`overview.md`, `system.md`, `database.md`, `authentication.md`, `security.md`, `infrastructure.md`)
- [docs/decisions/](docs/decisions/) (`ADR-0001` through `ADR-0011`)
- [docs/specs/](docs/specs/) (`001` through `012`)
