# Production Deployment Runbook (VPS + Docker Compose + Caddy)

This guide documents how to deploy **Usher Library v1** on a Linux VPS using `compose.prod.yaml`, automatic HTTPS via **Caddy**, **Keycloak** (OIDC), **PostgreSQL**, and **Redis**.

---

## 1. Prerequisites

- A Linux VPS (Debian / Ubuntu recommended, 2 vCPU / 4 GB RAM minimum for Keycloak + PostgreSQL + Redis + FastAPI + Caddy).
- **Docker Engine** 24+ and **Docker Compose v2**.
- Two DNS `A` / `AAAA` records pointing to your server IP:
  - `SITE_ADDRESS` — main reading room (e.g. `usher.example.com`)
  - `KEYCLOAK_SITE_ADDRESS` — Keycloak identity endpoint (e.g. `auth.example.com`)
- Firewall allowing inbound TCP `80`, TCP `443`, and UDP `443` (HTTP/3) only. Keep PostgreSQL (`5432`), Redis (`6379`), FastAPI (`8000`), and Keycloak (`8080`) closed externally.

---

## 2. Configure Production Environment (`.env`)

Clone the repository and create a private `.env` (`chmod 600 .env`) from `.env.example`:

```bash
cp .env.example .env
chmod 600 .env
```

Generate strong random secrets (`openssl rand -base64 32`) and set the required values in `.env`. **Never reuse `change_me_in_local_env`** — the backend startup security guard refuses to boot in HTTPS/production mode if placeholder secrets or insecure cookies are detected.

```env
# PostgreSQL
POSTGRES_HOST=postgres
POSTGRES_PORT=5432
POSTGRES_DB=usher_library
POSTGRES_USER=usher
POSTGRES_PASSWORD=<strong-random-password>
DATABASE_URL=postgresql+asyncpg://usher:<url-encoded-password>@postgres:5432/usher_library

# Redis
REDIS_URL=redis://redis:6379/0

# Public Origins & Caddy
SITE_ADDRESS=usher.example.com
KEYCLOAK_SITE_ADDRESS=auth.example.com
APP_ORIGIN=https://usher.example.com
SESSION_COOKIE_SECURE=true
TRUST_PROXY_HEADERS=true

# Keycloak OIDC
KEYCLOAK_ADMIN=admin
KEYCLOAK_ADMIN_PASSWORD=<strong-random-admin-password>
KEYCLOAK_REALM=usher-library
KEYCLOAK_PUBLIC_URL=https://auth.example.com
KEYCLOAK_CLIENT_ID=usher-library-backend
KEYCLOAK_CLIENT_SECRET=<generated-in-keycloak-below>

# Rate Limiting (configurable defaults)
RATE_LIMIT_ENABLED=true
RATE_LIMIT_WINDOW_SECONDS=60
RATE_LIMIT_AUTH_MAX=20
RATE_LIMIT_ANNOTATIONS_MAX=30
RATE_LIMIT_COMMENTS_MAX=20
RATE_LIMIT_PROFILE_MAX=10
RATE_LIMIT_ADMIN_MAX=60
```

---

## 3. Bring Up the Production Stack

Validate the Compose configuration, build images, and start the stack:

```bash
docker compose -f compose.prod.yaml config -q
docker compose -f compose.prod.yaml up -d --build --wait
```

On startup:
1. PostgreSQL and Redis become healthy on the private `usher_net` network.
2. FastAPI validates production security configuration, runs `alembic upgrade head`, idempotently ingests *The Fall of the House of Usher*, seeds canonical reader styles, and starts uvicorn.
3. Caddy serves the static React bundle (`dist/`), proxies `/api/*` and `/auth/*` to FastAPI, proxies `KEYCLOAK_SITE_ADDRESS` to Keycloak, and automatically obtains Let's Encrypt TLS certificates.

---

## 4. Provision the Production Keycloak Realm

Unlike local development (`compose.yaml`), `compose.prod.yaml` does **not** auto-import the development `realm-export.json` (which contains `localhost` redirects and development secrets).

Ensure `APP_ORIGIN`, `KEYCLOAK_ADMIN`, `KEYCLOAK_ADMIN_PASSWORD`, and a strong random `KEYCLOAK_CLIENT_SECRET` are set in `.env`, then run the idempotent bootstrap script:

```bash
./scripts/bootstrap-keycloak-prod.sh
```

This configures the `usher-library` realm (`sslRequired=external`, `loginTheme=usher-library`, open reader registration without mandatory SMTP verification, brute-force protection, `RS256`) and the confidential `usher-library-backend` OIDC client (`PKCE S256`, exact `https://<SITE_ADDRESS>/auth/callback` redirect URI, and `https://<SITE_ADDRESS>/` post-logout URI).

Recreate the backend container so it picks up the provisioned realm and client secret:

```bash
docker compose -f compose.prod.yaml up -d backend
```

*(Recommended: enable MFA/OTP for your administrator account inside the Keycloak admin console at `https://<KEYCLOAK_SITE_ADDRESS>`.)*

---

## 5. Promote the First Application Administrator (`ADMIN`) & Optional Demo Seed

Sign in once through `https://<SITE_ADDRESS>` so your reader account is provisioned in PostgreSQL, then promote it via the operational CLI:

```bash
docker compose -f compose.prod.yaml exec backend python -m app.cli promote-admin <your_username>
```

Refresh the browser — a quiet **Moderation desk** option will appear in your reader account menu pointing to `/admin`, and the action is recorded in `audit_events` (`source: "cli"`).

### Optional: Seed Curated Literary Demo Marginalia

To populate *The Fall of the House of Usher* with 4 synthetic literary readers, 17 curated annotations (including overlapping passages that demonstrate collective density and Page Wear), and 9 contextual comments:

```bash
docker compose -f compose.prod.yaml exec backend python -m app.cli seed-demo
```

The command is fully idempotent and uses synthetic `demo:*` Keycloak subjects that cannot be logged into. To remove only demo records later without touching real reader accounts:

```bash
docker compose -f compose.prod.yaml exec backend python -m app.cli seed-demo --clean
```

---

## 6. PostgreSQL Backups & Restore Drills

PostgreSQL is the sole source of truth (Redis holds only derived cache, sessions, and rate-limit windows).

### Create a backup
```bash
./scripts/backup-db.sh
# Stores a 0600 gzip-verified dump under ./backups/usher-library-<UTC-timestamp>.sql.gz
```

Schedule nightly backups via `cron` (example at 03:30 UTC, keeping 14 days):
```cron
30 3 * * * cd /srv/usher-library && ./scripts/backup-db.sh /var/backups/usher-library && find /var/backups/usher-library -name '*.sql.gz' -mtime +14 -delete
```

### Restore a backup
```bash
./scripts/restore-db.sh /var/backups/usher-library/usher-library-<timestamp>.sql.gz
docker compose -f compose.prod.yaml restart backend
```

---

## 7. Safe Upgrades

```bash
# 1. Always take a fresh backup before upgrading
./scripts/backup-db.sh

# 2. Pull the verified release commit/tag
git pull --ff-only

# 3. Rebuild and restart cleanly (startup runs pending Alembic migrations automatically)
docker compose -f compose.prod.yaml up -d --build --wait
```

Verify internal health without exposing `/health` publicly:
```bash
docker compose -f compose.prod.yaml exec backend curl -fsS http://localhost:8000/health
```

---

## 8. Zero-Cost Managed Cloud Deployment (Vercel + Render + Neon + Upstash + Zitadel)

If you do not want to operate a 4 GB VPS for self-hosted Keycloak, Usher Library can run on managed free tiers while preserving its exact **same-origin security architecture** (`HttpOnly; Secure; SameSite=Lax` cookies, CSRF `Origin` + `X-CSRF-Token`, PKCE `S256`, RS256 JWKS verification, and PostgreSQL-authoritative RBAC):

```text
Browser
  ↓ HTTPS (same-origin)
Vercel Edge (static React bundle + CSP/HSTS)
  ├── /          → frontend/dist/index.html
  ├── /api/*     → rewrite → Render FastAPI
  └── /auth/*    → rewrite → Render FastAPI
                      ├── Neon PostgreSQL (TLS: sslmode=require)
                      ├── Upstash Redis   (TLS: rediss://)
                      └── Zitadel OIDC    (Discovery + PKCE S256)
```

### 8.1 Provision Managed Services

1. **Neon (PostgreSQL):**
   - Create a project and database (e.g. `neondb`).
   - Copy the **direct** connection string (`postgresql://...?sslmode=require&channel_binding=require`). The backend automatically normalizes `postgresql://`, strips `channel_binding`, and enforces `ssl="require"` across SQLAlchemy, Alembic, `/health`, and startup probes.
2. **Upstash (Redis):**
   - Create a free Redis database in a region close to your Render service (e.g. US East).
   - Copy the TLS Redis URL starting with `rediss://default:<password>@<host>:6379`.
3. **Zitadel (OIDC Identity Provider):**
   - Create an instance (e.g. `https://<your-instance>.us1.zitadel.cloud`) and a Project (e.g. `Usher Library`).
   - Add a **Web** application with authentication method **Basic** (`client_secret_basic`, recommended default in Zitadel) or **Post** (`client_secret_post`).
   - Save the **Client ID** and **Client Secret**.
   - Configure **Redirect URIs** (exact match):
     - `https://<your-vercel-app>.vercel.app/auth/callback`
   - Configure **Post Logout URIs**:
     - `https://<your-vercel-app>.vercel.app/`
   - Ensure **PKCE** is enabled and open user self-registration is allowed in Zitadel's Login Behavior settings if you want visitors to sign up freely.

### 8.2 Deploy the Backend on Render (Docker)

Create a new **Web Service** on Render connected to this repository:
- **Runtime:** Docker
- **Root Directory:** `.` (repository root — required so `infra/backend/Dockerfile` embeds `content/`)
- **Dockerfile Path:** `infra/backend/Dockerfile`
- **Health Check Path:** `/health`
- **Environment Variables:**

```env
DATABASE_URL=postgresql://<neon-user>:<neon-pass>@<neon-host>/neondb?sslmode=require&channel_binding=require
REDIS_URL=rediss://default:<upstash-pass>@<upstash-host>:6379
APP_ORIGIN=https://<your-vercel-app>.vercel.app
SESSION_COOKIE_SECURE=true
TRUST_PROXY_HEADERS=true
PROBE_TIMEOUT_SECONDS=4.0
STARTUP_TIMEOUT_SECONDS=45.0

OIDC_ISSUER_URL=https://<your-instance>.us1.zitadel.cloud
OIDC_CLIENT_ID=<zitadel-client-id>
OIDC_CLIENT_SECRET=<zitadel-client-secret>
OIDC_TOKEN_AUTH_METHOD=client_secret_basic

RATE_LIMIT_ENABLED=true
```

Render injects `PORT` automatically; `backend/app/core/config.py` reads `PORT` when `BACKEND_PORT` is unset. On first boot, `python -m app.core.startup` validates production security settings, applies Alembic migrations on Neon, ingests *The Fall of the House of Usher*, and seeds reader styles automatically.

### 8.3 Deploy the Frontend Edge on Vercel (Same-Origin Proxy)

1. Copy [frontend/vercel.json.example](../frontend/vercel.json.example) to `frontend/vercel.json` and replace `REPLACE_WITH_YOUR_RENDER_SERVICE.onrender.com` with your live Render hostname.
2. Import the repository in Vercel with:
   - **Root Directory:** `frontend`
   - **Framework Preset:** Vite
   - **Build Command:** `pnpm run build`
   - **Output Directory:** `dist`
3. After Vercel publishes `https://<your-vercel-app>.vercel.app`, confirm `APP_ORIGIN` on Render and the Redirect/Post-Logout URIs in Zitadel match that exact HTTPS origin (no trailing slash on `APP_ORIGIN`).

### 8.4 Seed Curated Demo Marginalia & Promote Your Admin Account

Run the operational CLIs once from your local machine against Neon and Upstash (using a temporary shell export — never commit real URLs):

```bash
cd backend
DATABASE_URL="postgresql://<neon-url>" \
REDIS_URL="rediss://<upstash-url>" \
python -m app.cli seed-demo
```

Sign in once through `https://<your-vercel-app>.vercel.app` so your reader profile is provisioned, then promote your username to `ADMIN`:

```bash
cd backend
DATABASE_URL="postgresql://<neon-url>" \
REDIS_URL="rediss://<upstash-url>" \
python -m app.cli promote-admin <your_username>
```

### 8.5 Free-Tier Operational Notes

- **Render cold starts:** Render's free tier spins down after ~15 minutes of inactivity; the very first request after sleep takes ~30–50 seconds to wake up.
- **Do not schedule 24/7 `/health` pings against Neon:** Neon's free tier meters active compute-hours per month and auto-suspends after 5 minutes of inactivity. Pinging `/health` every 14 minutes keeps Neon awake 24/7 and can exhaust its monthly free compute allowance.
- **Upstash command budget:** Set `PROBE_TIMEOUT_SECONDS=4.0` to tolerate WAN TLS latency without spurious 503s on fail-closed sessions or rate limiting.
