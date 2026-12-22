# Frontend development image for the Usher Library React app.
#
# This is a DEVELOPMENT image (not production). It is intentionally not
# multi-stage and not size-optimized; production hardening (multi-stage
# build, static asset serving) belongs to the production deployment image.
#
# Security posture (docs/architecture/security.md §28):
#   * runs as a non-root user
#   * exposes only the Vite dev server port (5173)
#   * no privileged mode
#   * no Docker socket mounted
#   * no secrets baked in
#
# Vite already binds to 0.0.0.0:5173 via `frontend/vite.config.ts`, so the
# dev server is reachable from the host without extra flags. `pnpm install
# --frozen-lockfile` installs exact versions from `pnpm-lock.yaml` with
# strict dependency isolation and lifecycle scripts blocked by default.
# `curl` is required by the Compose healthcheck to confirm the app is served
# on port 5173 once the dev server is up.

# --- Runtime base -------------------------------------------------------------
FROM node:24-bookworm-slim AS frontend-dev

# Keep Corepack's prepared pnpm binary in a shared read-only location so the
# non-root `node` user can invoke `pnpm` offline without re-downloading it.
ENV COREPACK_HOME=/usr/local/share/corepack \
    COREPACK_ENABLE_STRICT=1 \
    PNPM_CONFIG_UPDATE_NOTIFIER=false

# `curl` is the lightest HTTP probe available in the base image and lets
# the Compose healthcheck confirm that the dev server is serving the app.
RUN apt-get update \
 && apt-get install -y --no-install-recommends curl \
 && rm -rf /var/lib/apt/lists/* \
 && corepack enable \
 && corepack prepare pnpm@10.30.3 --activate \
 && chmod -R a+rX "${COREPACK_HOME}"

WORKDIR /app

# --- Dependencies -------------------------------------------------------------
# Copy manifest + lockfile + pnpm policy first so `pnpm install --frozen-lockfile`
# is cached as long as the dependency graph is unchanged.
COPY package.json pnpm-lock.yaml pnpm-workspace.yaml ./
RUN pnpm install --frozen-lockfile --store-dir=/tmp/pnpm-store \
 && rm -rf /tmp/pnpm-store

# --- Application source -------------------------------------------------------
# `.dockerignore` excludes `node_modules`, `dist`, caches and editor files.
COPY . .

# --- Non-root user ------------------------------------------------------------
# node:24-bookworm-slim already ships a `node` user (uid 1000). Reuse it
# and make sure the working tree is owned by it so `pnpm`/`vite` can write
# to `.vite/` and the HMR cache.
RUN chown -R node:node /app
USER node

# --- Network ------------------------------------------------------------------
EXPOSE 5173

# --- Entrypoint ---------------------------------------------------------------
# Run the Vite dev server. The host/port are already pinned in
# `vite.config.ts`; `pnpm run dev` forwards to `vite` which respects them.
CMD ["pnpm", "run", "dev"]
