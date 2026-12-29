# Usher Library

> *Turn reading into a visible conversation between readers across time.*

A collaborative literary reading platform centered on *The Fall of the House of Usher* by Edgar Allan Poe. The book remains the protagonist — highlights, handwritten marginalia, contextual comments, collective density, and subtle **Page Wear** live quietly around the canonical text rather than inside a social feed.

![Usher Library Book Mode spread with multi-reader marginalia and collective highlights](docs/assets/book-mode.png)

## Demo

https://github.com/user-attachments/assets/207f9294-8ee6-469f-8669-6385db7b0008

## Features (v1)

- **Public reading without an account:** Desktop **Book Mode** (two-page spread with exact DOM-measured pagination, justified hyphenated typesetting, and a curved 5-segment 3D page turn) and **Scroll Mode** (desktop sidenotes + mobile continuous reading with Genius-style numeric badges and a Bottom Sheet), preserving canonical reading position across modes.
- **Keycloak OIDC authentication & server-side sessions:** Authorization Code + PKCE (`S256`), RS256 JWKS verification, opaque `HttpOnly` / `Secure` / `SameSite=Lax` cookies, CSRF protection (`Origin` + `X-CSRF-Token`), bespoke literary Keycloak login theme, and fail-closed Redis sessions.
- **Reader Identity (`/profile`) — *Ex Libris* Studio:** Two-column atelier with live engraved *Ex Libris* bookplate and open-page margin preview for customizing display name, handle, self-hosted handwriting typeface, historical ink style, and paper texture (all WCAG AA contrast-verified).
- **Collaborative annotations & marginalia:** Canonical UTF-16 half-open text ranges (`[start_offset, end_offset)`), line-aligned margin notes on desktop, collective highlight density by distinct readers, derived **Page Wear**, and a clean-edition *Hide marks* toggle.
- **Contextual flat comments:** Single-level editorial discussion attached directly to each annotation (`Annotation → Comment`) with reactive `comment_count`.
- **Curatorial Moderation Desk (`/admin`):** Role-enforced `ADMIN` ledger for hiding/restoring comments, removing annotations, suspending/reactivating accounts (with immediate Redis session revocation), changing roles with anti-lockout guardrails, and inspecting the append-only `audit_events` log.
- **Production hardening:** Fail-open Redis read-through caching for books, styles, public profiles, and chapter annotations; fail-closed atomic Lua Redis rate limiting; HTTP security headers + `X-Request-ID`; fail-closed production startup guard; and a single-edge Caddy HTTPS topology (`compose.prod.yaml`).

## Architecture

```mermaid
flowchart LR
    Reader["Reader Browser"] -->|HTTPS 443| Caddy["Caddy Edge Proxy (TLS + Static SPA)"]
    Caddy -->|Static dist/| SPA["React + TypeScript SPA"]
    Caddy -->|/api/* & /auth/*| API["FastAPI Modular Monolith"]
    Caddy -->|auth subdomain| KC["Keycloak 24 (OIDC + Custom Theme)"]
    API -->|Source of truth| PG[("PostgreSQL 16")]
    API -->|Sessions, Rate Limit Lua, Read Cache| Redis[("Redis 7")]
    API -->|JWKS & Token Exchange| KC
```

### Engineering highlights

- **Canonical UTF-16 annotation anchoring:** Every highlight and note stores `(book_version_id, paragraph_id, start_offset, end_offset)` using half-open UTF-16 code units `[start, end)` — never DOM nodes, page numbers, or pixels. Book Mode reflows across any viewport size while highlights remain 1:1 exact.
- **Exact DOM-measured Book Mode pagination + curved 3D leaf:** Instead of error-prone character-count heuristics, desktop Book Mode binary-searches exact UTF-16 word/line breaks against an invisible offscreen sandbox inheriting the live `.book-page-body` cascade, and turns pages via 5 chained `preserve-3d` hinged strips (compositor-only `transform`/`opacity`, zero dependencies, `prefers-reduced-motion` safe).
- **Decoupled domain layer:** Core domain modules (`backend/app/domain/*`) use only the Python standard library so UTF-16 validation, moderation guardrails, rate-limit policy, startup security checks, and demo fixture verification run without FastAPI, SQLAlchemy, or Redis.
- **Defense-in-depth security:** Keycloak authenticates while FastAPI remains the sole authorization authority. Production startup fails closed on placeholder secrets or insecure cookie flags; rate limiting runs atomically in Redis Lua (fail-closed); read caching fails open to PostgreSQL; and `/health` is never routed publicly by Caddy.

## Visual tour

| Library Cover Room (`/`) | Contextual Annotation Drawer |
| :---: | :---: |
| ![Library cover room](docs/assets/library-cover.png) | ![Annotation drawer with contextual comments](docs/assets/annotation-drawer.png) |
| **Ex Libris Studio (`/profile`)** | **Curatorial Moderation Desk (`/admin`)** |
| ![Ex Libris reader identity studio](docs/assets/ex-libris-studio.png) | ![Curatorial moderation desk](docs/assets/moderation-desk.png) |

<details>
<summary>Keycloak OIDC Sign-in (custom literary parchment theme)</summary>

![Custom Keycloak literary sign-in theme](docs/assets/keycloak-login.png)

</details>

## Repository structure

```text
compose.yaml            Docker Compose for local development (Vite HMR + direct ports)
compose.prod.yaml       Docker Compose for production behind Caddy HTTPS
backend/                Python + FastAPI modular monolith, domain, Alembic migrations, CLI
frontend/               React + TypeScript + Vite SPA (pnpm)
infra/                  Keycloak theme & dev realm export, Caddy production edge assets
content/                Canonical public-domain book source text (Project Gutenberg)
scripts/                CI mirror (verify.sh), Keycloak prod bootstrap, DB backup/restore
docs/                   Product vision, glossary, architecture, ADRs, deployment runbook & specs
```

## Prerequisites

The entire development environment runs in containers:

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
3. *(Optional)* Seed curated literary demo annotations and comments from 4 fictional readers:
   ```bash
   docker compose exec backend python -m app.cli seed-demo
   ```
   *(Remove demo data anytime without touching real accounts: `docker compose exec backend python -m app.cli seed-demo --clean`.)*
4. Open the reading room at http://localhost:5173/ (Keycloak admin console at http://localhost:8080/).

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

See [docs/deployment.md](docs/deployment.md) for the complete VPS deployment runbook (`compose.prod.yaml`, Caddy automatic HTTPS, automated Keycloak bootstrap via `scripts/bootstrap-keycloak-prod.sh`, `promote-admin`, optional `seed-demo`, and PostgreSQL backup/restore procedures).

## Architecture & specs

- [docs/product/vision.md](docs/product/vision.md) & [docs/product/glossary.md](docs/product/glossary.md)
- [docs/architecture/](docs/architecture/) (`overview.md`, `system.md`, `database.md`, `authentication.md`, `security.md`, `infrastructure.md`)
- [docs/decisions/](docs/decisions/) (`ADR-0001` through `ADR-0011`)
- [docs/specs/](docs/specs/) (`001` through `012`)
