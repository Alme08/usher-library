#!/usr/bin/env bash
# Create a compressed, integrity-verified PostgreSQL backup from the running
# Docker Compose stack without exposing database ports to the host.
#
# Usage:
#   ./scripts/backup-db.sh                         # uses compose.prod.yaml if present, else compose.yaml
#   COMPOSE_FILE=compose.yaml ./scripts/backup-db.sh /path/to/backups
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
COMPOSE_FILE="${COMPOSE_FILE:-${REPO_ROOT}/compose.prod.yaml}"
if [ ! -f "${COMPOSE_FILE}" ]; then
    COMPOSE_FILE="${REPO_ROOT}/compose.yaml"
fi

BACKUP_DIR="${1:-${REPO_ROOT}/backups}"
TIMESTAMP="$(date -u +%Y%m%dT%H%M%SZ)"
OUT_FILE="${BACKUP_DIR}/usher-library-${TIMESTAMP}.sql.gz"
TMP_FILE="${OUT_FILE}.tmp"

umask 077
mkdir -p "${BACKUP_DIR}"
trap 'rm -f "${TMP_FILE}"' EXIT

echo "Creating PostgreSQL backup using $(basename "${COMPOSE_FILE}") -> ${OUT_FILE}"
docker compose -f "${COMPOSE_FILE}" exec -T postgres sh -c \
    'pg_dump -U "${POSTGRES_USER:-usher}" -d "${POSTGRES_DB:-usher_library}" --no-owner --no-privileges --clean --if-exists' \
    | gzip -9 > "${TMP_FILE}"

# Verify gzip stream integrity and non-empty dump before committing the file.
gzip -t "${TMP_FILE}"
if [ ! -s "${TMP_FILE}" ]; then
    echo "ERROR: backup archive is empty" >&2
    exit 1
fi

mv "${TMP_FILE}" "${OUT_FILE}"
chmod 600 "${OUT_FILE}"
trap - EXIT

echo "Backup completed successfully: ${OUT_FILE} ($(du -h "${OUT_FILE}" | cut -f1))"
