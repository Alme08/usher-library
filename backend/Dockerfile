# Backend development image for the Usher Library API.
#
# This is a DEVELOPMENT image (not production). It is intentionally not
# multi-stage and not size-optimized; production hardening (multi-stage
# build, minimal runtime, dependency pinning) belongs to the production
# deployment image.
#
# Security posture (docs/architecture/security.md §28):
#   * runs as a non-root user
#   * exposes only the API port (BACKEND_PORT, 8000 by default)
#   * no privileged mode
#   * no Docker socket mounted
#   * no secrets baked in (configuration is injected via env at runtime)
#
# The entrypoint runs `python -m app.core.startup`: it waits for
# PostgreSQL and Redis with retries and a fixed total timeout, checks
# the database state with the migration guard, runs pending Alembic
# migrations when safe, and then `exec`s uvicorn against `app.main:app`.

# --- Runtime base -------------------------------------------------------------
FROM python:3.12-slim AS backend-dev

# Avoid pyc files and force unbuffered stdout/stderr so container logs are
# immediate. PIP_NO_CACHE_DIR keeps the image small; PIP_DISABLE_PIP_VERSION_CHECK
# avoids noisy upgrade hints on every install.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# `uvicorn[standard]` pulls in optional C-speed dependencies; build-essential
# is only needed while pip compiles wheels. `curl` is required by the Compose
# healthcheck so no extra tooling is needed inside the container.
RUN apt-get update \
 && apt-get install -y --no-install-recommends build-essential curl \
 && rm -rf /var/lib/apt/lists/*

# --- Application layout ------------------------------------------------------
WORKDIR /app

# Install Python dependencies first so the layer is cached while the
# manifest is unchanged. `[dev]` extras include pytest and ruff so the
# verification suite runs inside the container.
COPY pyproject.toml ./
RUN pip install --upgrade pip \
 && pip install -e ".[dev]"

# Copy the application source. A `.dockerignore` keeps build context lean and
# avoids leaking `.env`, caches and local virtualenvs into the image.
COPY app ./app
COPY tests ./tests
# Alembic config + migration scripts must ship with the image so
# `python -m app.core.startup` can run `alembic upgrade head` against
# `/app/alembic.ini` (`%(here)s` resolves to `/app`).
COPY alembic.ini ./alembic.ini
COPY alembic ./alembic

# --- Non-root user ------------------------------------------------------------
# Create an unprivileged user and hand ownership of the working directory to
# it. Switching to it before `CMD` satisfies the "non-root where practical"
# guideline (security §28) without breaking editable installs.
RUN useradd --create-home --shell /bin/bash --uid 10001 appuser \
 && chown -R appuser:appuser /app
USER appuser

# --- Network ------------------------------------------------------------------
# Default uvicorn port; can be overridden via `BACKEND_PORT`. The Compose
# healthcheck targets the same port inside the container.
EXPOSE 8000

# --- Entrypoint ---------------------------------------------------------------
# `python -m app.core.startup` waits for PostgreSQL and Redis with
# exponential backoff, runs the migration guard and `alembic upgrade head`
# when safe, then `exec`s uvicorn against `app.main:app`. Host and port
# come from `BACKEND_HOST` and `BACKEND_PORT`. `--reload` stays off because
# source is baked into the image and `appuser` is non-root.
CMD ["python", "-m", "app.core.startup"]
