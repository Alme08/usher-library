# Usher Library
[![CI](https://github.com/Alme08/usher-library/actions/workflows/ci.yml/badge.svg)](https://github.com/Alme08/usher-library/actions/workflows/ci.yml)
[![Live Demo](https://img.shields.io/badge/demo-live%20on%20Vercel-000000?logo=vercel)](https://usher-library.vercel.app)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

> *Turn reading into a visible conversation between readers across time.*

A collaborative literary reading platform centered on *The Fall of the House of Usher* by Edgar Allan Poe. The book remains the protagonist — highlights, handwritten marginalia, contextual comments, collective density, and subtle **Page Wear** live quietly around the canonical text rather than inside a social feed.

> **Live Demo:** [https://usher-library.vercel.app](https://usher-library.vercel.app)  
> Deployed on zero-cost managed cloud (Vercel same-origin edge, Render FastAPI, Neon PostgreSQL, Upstash Redis, and **Zitadel** via standard OIDC Discovery — no Keycloak in cloud production). Pre-seeded with curated marginalia so you can explore without signing in; free-tier cold starts may take ~30–45 s after inactivity.

![Usher Library Book Mode spread with multi-reader marginalia and collective highlights](docs/assets/book-mode.png)

## Demo

https://github.com/user-attachments/assets/207f9294-8ee6-469f-8669-6385db7b0008

## Features (v1)

- **Public reading without an account:** Desktop **Book Mode** (two-page spread with exact DOM-measured pagination, justified hyphenated typesetting, and a curved 5-segment 3D page turn) and **Scroll Mode** (desktop sidenotes + mobile continuous reading with Genius-style numeric badges and a Bottom Sheet), preserving canonical reading position across modes.
- **IdP-agnostic OIDC authentication & server-side sessions:** Authorization Code + PKCE (`S256`), RS256 JWKS verification, opaque `HttpOnly` / `Secure` / `SameSite=Lax` cookies, CSRF protection (`Origin` + `X-CSRF-Token`), and fail-closed Redis sessions. Runs against any standard OIDC Discovery provider in cloud production (**Zitadel** on the live deployment) or **Keycloak 24** with a bespoke literary login theme in self-hosted local/VPS setups.
- **Reader Identity (`/profile`) — *Ex Libris* Studio:** Two-column atelier with live engraved *Ex Libris* bookplate and open-page margin preview for customizing display name, handle, self-hosted handwriting typeface, historical ink style, and paper texture (all WCAG AA contrast-verified).
- **Collaborative annotations & marginalia:** Canonical UTF-16 half-open text ranges (`[start_offset, end_offset)`), line-aligned margin notes on desktop, collective highlight density by distinct readers, derived **Page Wear**, and a clean-edition *Hide marks* toggle.
- **Contextual flat comments:** Single-level editorial discussion attached directly to each annotation (`Annotation → Comment`) with reactive `comment_count`.
- **Curatorial Moderation Desk (`/admin`):** Role-enforced `ADMIN` ledger for hiding/restoring comments, removing annotations, suspending/reactivating accounts (with immediate Redis session revocation), changing roles with anti-lockout guardrails, and inspecting the append-only `audit_events` log.
- **Production hardening:** Fail-open Redis read-through caching for books, styles, public profiles, and chapter annotations; fail-closed atomic Lua Redis rate limiting; HTTP security headers + `X-Request-ID`; fail-closed production startup guard; multi-stage non-root backend image (`infra/backend/Dockerfile`); and same-origin edge routing on both managed cloud (Vercel) and self-hosted VPS (`compose.prod.yaml` + Caddy).

## Architecture

### Live cloud topology (no Keycloak in production)

```mermaid
flowchart LR
    Reader["Reader Browser"] -->|HTTPS same-origin| Edge["Vercel Edge (Static SPA + /api & /auth Proxy + CSP/HSTS)"]
    Edge -->|/api/* & /auth/*| API["FastAPI Modular Monolith (Render Docker)"]
    API -->|Source of truth via TLS| PG[("Neon PostgreSQL")]
    API -->|Sessions, Rate Limit Lua, Read Cache via TLS| Redis[("Upstash Redis")]
    API -->|OIDC Discovery, PKCE & JWKS| OIDC["Zitadel (Managed OIDC IdP)"]
```

*(A self-hosted VPS topology with Caddy automatic HTTPS and Keycloak 24 is also included in `compose.prod.yaml` and used for offline-reproducible local development in `compose.yaml`.)*

### Engineering highlights

- **Canonical UTF-16 annotation anchoring:** Every highlight and note stores `(book_version_id, paragraph_id, start_offset, end_offset)` using half-open UTF-16 code units `[start, end)` — never DOM nodes, page numbers, or pixels. Book Mode reflows across any viewport size while highlights remain 1:1 exact.
- **Exact DOM-measured Book Mode pagination + curved 3D leaf:** Instead of error-prone character-count heuristics, desktop Book Mode binary-searches exact UTF-16 word/line breaks against an invisible offscreen sandbox inheriting the live `.book-page-body` cascade, and turns pages via 5 chained `preserve-3d` hinged strips (compositor-only `transform`/`opacity`, zero dependencies, `prefers-reduced-motion` safe).
- **Decoupled domain layer:** Core domain modules (`backend/app/domain/*`) use only the Python standard library so UTF-16 validation, moderation guardrails, rate-limit policy, startup security checks, and demo fixture verification run without FastAPI, SQLAlchemy, or Redis.
- **Defense-in-depth security:** The OIDC identity provider (Zitadel in cloud production, Keycloak locally/VPS) authenticates identity while FastAPI + PostgreSQL remain the sole authorization authority. Production startup fails closed on placeholder secrets, non-HTTPS issuers, or insecure cookie flags; rate limiting runs atomically in Redis Lua (fail-closed); read caching fails open to PostgreSQL; and browser traffic stays strictly same-origin without CORS.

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
infra/                  Production backend Dockerfile, Caddy edge assets, local Keycloak realm & theme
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

See [docs/deployment.md](docs/deployment.md) for both deployment paths:
- **Zero-cost managed cloud (live demo):** Vercel same-origin edge + Render Docker (`infra/backend/Dockerfile`) + Neon PostgreSQL (TLS) + Upstash Redis (TLS) + Zitadel OIDC Discovery.
- **Self-hosted VPS:** `compose.prod.yaml` with Caddy automatic HTTPS, Keycloak bootstrap (`scripts/bootstrap-keycloak-prod.sh`), and PostgreSQL backup/restore drills.

## Architecture & specs

- [docs/product/vision.md](docs/product/vision.md) & [docs/product/glossary.md](docs/product/glossary.md)
- [docs/architecture/](docs/architecture/) (`overview.md`, `system.md`, `database.md`, `authentication.md`, `security.md`, `infrastructure.md`)
- [docs/decisions/](docs/decisions/) (`ADR-0001` through `ADR-0012`)
- [docs/specs/](docs/specs/) (`001` through `013`)
