# Multi-stage production edge image: compiles the React/Vite static bundle with
# pnpm and serves it from Caddy alongside reverse-proxy rules for FastAPI.
#
# No Node.js runtime or development tools exist in the final image.

# --- Stage 1: Static frontend build -------------------------------------------
FROM node:24-bookworm-slim AS frontend-build

ENV COREPACK_HOME=/usr/local/share/corepack \
    COREPACK_ENABLE_STRICT=1 \
    PNPM_CONFIG_UPDATE_NOTIFIER=false

RUN corepack enable \
 && corepack prepare pnpm@10.30.3 --activate

WORKDIR /app
COPY frontend/package.json frontend/pnpm-lock.yaml frontend/pnpm-workspace.yaml ./
RUN pnpm install --frozen-lockfile --store-dir=/tmp/pnpm-store \
 && rm -rf /tmp/pnpm-store

COPY frontend/ ./
RUN pnpm run build

# --- Stage 2: Minimal Caddy edge runtime --------------------------------------
FROM caddy:2.8-alpine AS edge-prod

COPY infra/caddy/Caddyfile /etc/caddy/Caddyfile
COPY --from=frontend-build /app/dist /srv/www

# Fail the image build immediately if the Caddyfile has any syntax error.
RUN caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile

EXPOSE 80 443
