# Multi-stage production backend image for Usher Library.
#
# Build with the repository root as context:
#   docker build -f infra/backend/Dockerfile -t usher-library-backend-prod .
#
# Ships only runtime Python dependencies (no pytest/ruff/compilers), embeds
# canonical book sources (`content/`) for cloud platforms without bind mounts,
# and runs as a non-root user.

# --- Stage 1: build production wheel environment ------------------------------
FROM python:3.12-slim AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

RUN apt-get update \
 && apt-get install -y --no-install-recommends build-essential \
 && rm -rf /var/lib/apt/lists/*

RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

WORKDIR /build
COPY backend/pyproject.toml ./pyproject.toml
COPY backend/app ./app

RUN pip install --upgrade pip \
 && pip install --no-cache-dir .

# --- Stage 2: minimal non-root runtime ----------------------------------------
FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH" \
    CONTENT_DIR=/app/content

RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates curl \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY --from=builder /opt/venv /opt/venv
COPY backend/app ./app
COPY backend/alembic.ini ./alembic.ini
COPY backend/alembic ./alembic
COPY content ./content

RUN useradd --create-home --shell /bin/bash --uid 10001 appuser \
 && chown -R appuser:appuser /app
USER appuser

EXPOSE 8000

CMD ["python", "-m", "app.core.startup"]
