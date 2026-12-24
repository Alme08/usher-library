#!/usr/bin/env bash
# Restore a compressed PostgreSQL backup produced by `scripts/backup-db.sh`.
#
# Usage:
#   ./scripts/restore-db.sh backups/usher-library-20261223T120000Z.sql.gz
#   COMPOSE_FILE=compose.yaml ./scripts/restore-db.sh backups/file.sql.gz --yes
set -euo pipefail

if [ "$#" -lt 1 ]; then
    echo "Usage: $0 <backup.sql.gz> [--yes]" >&2
    exit 1
fi

BACKUP_FILE="$1"
AUTO_CONFIRM="${2:-}"

if [ ! -f "${BACKUP_FILE}" ]; then
    echo "ERROR: backup file not found: ${BACKUP_FILE}" >&2
    exit 1
fi

gzip -t "${BACKUP_FILE}"

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
COMPOSE_FILE="${COMPOSE_FILE:-${REPO_ROOT}/compose.prod.yaml}"
if [ ! -f "${COMPOSE_FILE}" ]; then
    COMPOSE_FILE="${REPO_ROOT}/compose.yaml"
fi

if [ "${AUTO_CONFIRM}" != "--yes" ]; then
    echo "WARNING: This will overwrite PostgreSQL data in $(basename "${COMPOSE_FILE}") with ${BACKUP_FILE}."
    read -r -p "Type RESTORE to continue: " REPLY
    if [ "${REPLY}" != "RESTORE" ]; then
        echo "Aborted."
        exit 1
    fi
fi

echo "Restoring ${BACKUP_FILE} into PostgreSQL ($(basename "${COMPOSE_FILE}"))..."
gunzip -c "${BACKUP_FILE}" | docker compose -f "${COMPOSE_FILE}" exec -T postgres sh -c \
    'psql -v ON_ERROR_STOP=1 -U "${POSTGRES_USER:-usher}" -d "${POSTGRES_DB:-usher_library}"'

echo "Restore completed. Run Alembic check or restart backend if needed."
