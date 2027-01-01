#!/usr/bin/env bash
# scripts/verify.sh — single-command verification mirroring CI.
#
# Usage: ./scripts/verify.sh [backend|frontend|database|stack|all]
#
# Sections run inside the repository's own containers using only Docker
# and shell tools. The `database` and `stack` sections use isolated
# disposable resources (`usher_verify_net`, `-p usher-verify`, ports
# 18000/15173) and never modify the development stack or its volumes.

set -u

# Resolve the directory holding verify.sh so the script works regardless
# of the caller's CWD. ``BASH_SOURCE[0]`` is the path used at invocation;
# ``cd -P`` follows symlinks (developers sometimes symlink the script).
SCRIPT_DIR="$(cd -P -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd -P -- "${SCRIPT_DIR}/.." && pwd)"

COMPOSE_FILE="${REPO_ROOT}/compose.yaml"
DOCKER_NETWORK="usher_verify_net"
VERIFY_DB="usher-verify-db"
VERIFY_REDIS="usher-verify-redis"
DATABASE_URL_VERIFY="postgresql+asyncpg://usher:verify@${VERIFY_DB}:5432/usher_verify"
REDIS_URL_VERIFY="redis://${VERIFY_REDIS}:6379/0"

# Stack section: dedicated compose project so the recorrido never touches
# the development stack's containers, network or volumes. The ``name:``
# lines in ``compose.yaml`` are stripped from the temporary
# copy so Compose can prefix the network/volumes with ``usher-verify_``.
#
# The temporary compose file lives under ``${REPO_ROOT}/.verify-stack``
# (not under ``/tmp``) and rewrites build contexts and the realm bind
# mount to absolute paths under ``${REPO_ROOT}`` so resolution does not
# depend on the temporary directory's depth.
STACK_PROJECT="usher-verify"
STACK_PORT_HOLDER="usher-verify-port-holder"
VERIFY_TMP_DIR="${REPO_ROOT}/.verify-stack"
VERIFY_COMPOSE_FILE="${VERIFY_TMP_DIR}/docker-compose.yml"
# Backend, frontend, and Keycloak host ports for the verification project.
# Distinct from development defaults (``8000`` / ``5173`` / ``8080``) so the
# verification stack can run alongside the dev stack without port collisions.
STACK_BACKEND_PORT="${STACK_BACKEND_PORT:-18000}"
STACK_FRONTEND_PORT="${STACK_FRONTEND_PORT:-15173}"
STACK_KEYCLOAK_PORT="${STACK_KEYCLOAK_PORT:-18080}"
export BACKEND_PORT="${STACK_BACKEND_PORT}"
export FRONTEND_PORT="${STACK_FRONTEND_PORT}"
export KEYCLOAK_PORT="${STACK_KEYCLOAK_PORT}"

# Track overall success so the caller sees the union of every section.
FAIL_COUNT=0
SKIP_TEARDOWN=0

# ---------------------------------------------------------------------------
# Teardown: only the resources that *this* script owns. Keeps this
# function narrow so Ctrl-C, mid-suite crashes and explicit failures
# never leave orphans AND never touch the development project
# (``usher_net``, ``usher_postgres_data``, ``usher_redis_data``,
# ``usher_keycloak_data`` or the ``usher-*`` containers).
# ---------------------------------------------------------------------------
teardown_disposable() {
    if [ "${SKIP_TEARDOWN}" = "1" ]; then
        return
    fi
    # Disposable database containers that the ``database`` section
    # created on the disposable network. ``--force`` and ``|| true``
    # make the teardown idempotent when nothing was ever started.
    docker rm -f "${VERIFY_DB}" "${VERIFY_REDIS}" >/dev/null 2>&1 || true
    docker network rm "${DOCKER_NETWORK}" >/dev/null 2>&1 || true
    # Stack section placeholder (port-conflict test). Project-scoped
    # container, no ``-p`` flag because it sits outside the compose
    # project.
    docker rm -f "${STACK_PORT_HOLDER}" >/dev/null 2>&1 || true
    # Verification compose project: ``down -v`` removes the project
    # containers, network and volumes (``usher-verify_*``) in one
    # call. Guarded by ``|| true`` because the project may not
    # exist yet (no ``stack`` section ran, or the temporary compose
    # file was never written) and ``docker compose`` returns non
    # zero when the project is unknown.
    if [ -f "${VERIFY_COMPOSE_FILE}" ]; then
        docker compose -p "${STACK_PROJECT}" -f "${VERIFY_COMPOSE_FILE}" \
            down -v >/dev/null 2>&1 || true
    fi
    # The stack project's network and volumes live under the
    # ``usher-verify_*`` prefix (the temporary compose file removed
    # the fixed ``name:`` lines from ``compose.yaml``).
    # Compose ``down -v`` already removes them; the defensive
    # explicit rm only catches what a crash may have left behind.
    docker network rm "${STACK_PROJECT}_usher_net" \
        >/dev/null 2>&1 || true
    docker volume rm "${STACK_PROJECT}_postgres_data" \
        "${STACK_PROJECT}_redis_data" "${STACK_PROJECT}_keycloak_data" \
        >/dev/null 2>&1 || true
    # Remove the temporary compose directory. Keycloak's entrypoint writes
    # the realm bind-mount file as `root`, so we reuse the verification
    # project's own backend image (`usher-verify-backend`) as a one-shot
    # root container to clean it without pulling a foreign image or needing
    # host `sudo`.
    if [ -d "${VERIFY_TMP_DIR}" ]; then
        docker run --rm \
            -v "${VERIFY_TMP_DIR}:/v" \
            --entrypoint sh \
            "${STACK_PROJECT}-backend" \
            -c 'rm -rf /v/*' >/dev/null 2>&1 || true
        # Belt-and-braces: the developer-owned shell can also
        # clean whatever the root container could not.
        chmod -R a+rwX "${VERIFY_TMP_DIR}" 2>/dev/null || true
        rm -rf "${VERIFY_TMP_DIR}" 2>/dev/null || true
    fi
}

# Always teardown on exit (signal-safe). ERR/EXIT/INT/TERM guarantee
# the cleanup runs after a Ctrl-C, after a failed section and on a
# normal exit.
trap teardown_disposable EXIT INT TERM ERR

# ---------------------------------------------------------------------------
# Disposable helpers (only meaningful for the ``database`` section).
# ---------------------------------------------------------------------------
start_disposable() {
    section "Starting disposable PostgreSQL + Redis on ${DOCKER_NETWORK}"
    docker network create "${DOCKER_NETWORK}" >/dev/null 2>&1 || true
    docker run -d --rm --name "${VERIFY_DB}" \
        --network "${DOCKER_NETWORK}" \
        -e POSTGRES_USER=usher \
        -e POSTGRES_PASSWORD=verify \
        -e POSTGRES_DB=usher_verify \
        postgres:16-alpine >/dev/null
    docker run -d --rm --name "${VERIFY_REDIS}" \
        --network "${DOCKER_NETWORK}" \
        redis:7-alpine >/dev/null

    # Wait for PostgreSQL: pg_isready exits 0 only when the server accepts
    # authenticated connections (60 s ceiling).
    local waited=0
    while ! docker exec "${VERIFY_DB}" \
            pg_isready -U usher -d usher_verify >/dev/null 2>&1; do
        waited=$((waited + 1))
        if [ "${waited}" -ge 60 ]; then
            echo "ERROR: ${VERIFY_DB} did not become ready within 60s" >&2
            return 1
        fi
        sleep 1
    done
    echo "disposable PostgreSQL ready after ${waited}s"
}

# ---------------------------------------------------------------------------
# Section helpers.
# ---------------------------------------------------------------------------
section() {
    # Print a clear section header so the developer can tell apart the
    # backend/frontend/database blocks while watching the output.
    printf '\n=== %s ===\n' "$1"
}

run_section_backend() {
    section "backend: build image and run lint+tests"
    # Rebuild so a stale image cache cannot mask Dockerfile or code issues.
    docker compose -f "${COMPOSE_FILE}" build backend || return 1
    # ``docker compose run --rm --no-deps`` is the canonical way to
    # launch the image without its dependency services (postgres,
    # keycloak...). The plain ``docker run`` form rejects ``--no-deps``.
    docker compose -f "${COMPOSE_FILE}" run --rm --no-deps backend \
        sh -c "ruff check . && pytest -q" || return 1

    # Validate the multi-stage production backend image (`infra/backend/Dockerfile`).
    docker build -f "${REPO_ROOT}/infra/backend/Dockerfile" \
        -t usher-library-backend-prod-verify "${REPO_ROOT}" || return 1
}

run_section_frontend() {
    section "frontend: build image and run lint+typecheck+tests+build"
    docker compose -f "${COMPOSE_FILE}" build frontend || return 1
    # Include `pnpm run build` so production compilation is checked on every run.
    docker compose -f "${COMPOSE_FILE}" run --rm --no-deps frontend \
        sh -c "pnpm run lint && pnpm run typecheck && node --test && pnpm run build" \
        || return 1

    # Validate production Compose topology and multi-stage Caddy edge image
    # (includes `caddy validate` on infra/caddy/Caddyfile).
    docker compose --env-file "${REPO_ROOT}/.env.example" \
        -f "${REPO_ROOT}/compose.prod.yaml" config -q || return 1
    docker build -f "${REPO_ROOT}/infra/caddy/Dockerfile" \
        -t usher-library-caddy-verify "${REPO_ROOT}" || return 1
}

run_section_database() {
    section "database: disposable stack + migration cycle + integration tests"
    start_disposable || return 1
    docker compose -f "${COMPOSE_FILE}" build backend || return 1

    # First upgrade: empty DB -> head, then run integration tests against the schema.
    docker run --rm --network "${DOCKER_NETWORK}" \
        -v "${REPO_ROOT}/content:/app/content:ro" \
        -e DATABASE_URL="${DATABASE_URL_VERIFY}" \
        -e REDIS_URL="${REDIS_URL_VERIFY}" \
        -e CONTENT_DIR=/app/content \
        -e USHER_RUN_INTEGRATION=1 \
        usher-library-backend \
        sh -c "alembic upgrade head && pytest -m integration -q" || return 1

    # Round trip: downgrade to base, upgrade back to head, and re-run
    # integration tests to confirm no constraint or index is lost.
    docker run --rm --network "${DOCKER_NETWORK}" \
        -v "${REPO_ROOT}/content:/app/content:ro" \
        -e DATABASE_URL="${DATABASE_URL_VERIFY}" \
        -e REDIS_URL="${REDIS_URL_VERIFY}" \
        -e CONTENT_DIR=/app/content \
        -e USHER_RUN_INTEGRATION=1 \
        usher-library-backend \
        sh -c "alembic downgrade base && alembic upgrade head && pytest -m integration -q" \
        || return 1
}

# ---------------------------------------------------------------------------
# Stack section helpers.
# ---------------------------------------------------------------------------
#
# Runs the full startup walkthrough under an isolated Compose project
# (`-p usher-verify`) with dedicated ports (`18000`/`15173`) so its
# destructive `down -v` never touches the running development stack.
#
# Isolation mechanism:
#
# 1. The development compose file (``compose.yaml``) pins
#    the project, network and volume names with explicit ``name:``
#    declarations. With those pinned, two compose projects using the
#    same file would still collide on the global ``usher_net``,
#    ``usher_postgres_data``, etc.
# 2. The section builds a temporary copy at
#    ``${REPO_ROOT}/.verify-stack/docker-compose.yml`` that drops every
#    ``name:`` line. Compose then prefixes the network and the
#    volumes with the project name (``usher-verify_usher_net``,
#    ``usher-verify_postgres_data``, …). The verification project is
#    fully independent of the development project.
# 3. Host port mapping is overridden via ``BACKEND_PORT=18000`` and
#    ``FRONTEND_PORT=15173`` (exported at the top of the script) so
#    the verification backend does not collide with the dev backend on
#    ``8000`` either.
#
# Teardown discipline: ``stack_teardown`` (and the script-level
# ``teardown_disposable`` trap) only touch resources that belong to
# the verification project. The development project's ``usher_net``,
# ``usher_postgres_data``, ``usher_redis_data``,
# ``usher_keycloak_data`` and ``usher-*`` containers are never
# removed by this script.

BACKEND_PORT="${STACK_BACKEND_PORT}"

# ``STACK_PROJECT``, ``STACK_PORT_HOLDER``, ``VERIFY_TMP_DIR`` and
# ``VERIFY_COMPOSE_FILE`` are declared at the top of the script
# alongside the disposable-section names. They are the single
# source of truth for the stack section — the only place the
# verification project name, placeholder container, temporary
# directory and prepared compose file are defined.

stack_prepare_compose() {
    # Build the temporary compose file used by every ``stack_compose``
    # invocation. The file lives at
    # ``${REPO_ROOT}/.verify-stack/docker-compose.yml`` and is a copy
    # of ``compose.yaml`` with five mutations:
    #
    #   1. Every ``name:`` line (top-level project, network and
    #      volumes) is dropped, so Compose auto-names the network and
    #      the volumes as ``<project>_<key>``. That is what isolates
    #      the verification project from the development project.
    #   2. Every ``container_name:`` line is dropped so the
    #      verification containers do not collide with the
    #      development stack's pinned ``usher-redis`` /
    #      ``usher-postgres`` names.
    #   3. Host port mappings for the backend and frontend are
    #      remapped to the dedicated verification ports (18000 and
    #      15173) so the verification backend does not collide with
    #      the dev backend on 8000.
    #   4. The relative build contexts (``./backend``, ``./frontend``)
    #      and the bind mount for the Keycloak realm export
    #      (``./infra/keycloak/realm-export.json``) are rewritten to
    #      absolute paths under ``${REPO_ROOT}`` so the temporary copy
    #      resolves identically regardless of directory depth.
    #   5. The verification Keycloak gets a project-scoped JGroups
    #      cluster name so the dev and the verification stacks do
    #      not try to form a single Infinispan cluster when both
    #      are running on the same host.
    if [ -d "${VERIFY_TMP_DIR}" ]; then
        find "${VERIFY_TMP_DIR}" -depth -type f -delete 2>/dev/null || true
        find "${VERIFY_TMP_DIR}" -depth -type d -empty -delete 2>/dev/null || true
    fi
    mkdir -p "${VERIFY_TMP_DIR}"
    # Materialise the temporary compose with sed/awk to avoid host runtime
    # dependencies. Substitutions rely on the stable indentation of
    # `compose.yaml`; JGROUPS_CLUSTER_NAME and KC_CACHE are anchored under
    # KEYCLOAK_REALM to keep the environment mapping valid.
    sed \
        -e '/^name: usher-library[[:space:]]*$/d' \
        -e '/^    name: usher_/d' \
        -e '/^    container_name:[[:space:]]/d' \
        -e 's|"${BACKEND_PORT:-8000}:${BACKEND_PORT:-8000}"|"${BACKEND_PORT:-18000}:${BACKEND_PORT:-18000}"|' \
        -e 's|"${FRONTEND_PORT:-5173}:5173"|"${FRONTEND_PORT:-15173}:5173"|' \
        -e 's|"${KEYCLOAK_PORT:-8080}:8080"|"${KEYCLOAK_PORT:-18080}:8080"|' \
        -e "s|APP_ORIGIN:.*|APP_ORIGIN: http://localhost:${STACK_FRONTEND_PORT}|" \
        -e "s|KEYCLOAK_PUBLIC_URL:.*|KEYCLOAK_PUBLIC_URL: http://localhost:${STACK_KEYCLOAK_PORT}|" \
        -e "s|context: \\./backend|context: ${REPO_ROOT}/backend|" \
        -e "s|context: \\./frontend|context: ${REPO_ROOT}/frontend|" \
        -e "s|\\./infra/keycloak/realm-export\\.json|${REPO_ROOT}/infra/keycloak/realm-export.json|" \
        -e "s|\\./infra/keycloak/themes/usher-library|${REPO_ROOT}/infra/keycloak/themes/usher-library|" \
        -e "s|\\./content:/app/content:ro|${REPO_ROOT}/content:/app/content:ro|" \
        "${COMPOSE_FILE}" > "${VERIFY_COMPOSE_FILE}"
    # Append the verification-only env vars to the keycloak
    # ``environment:`` block. Inserting after the
    # ``KEYCLOAK_REALM:`` line keeps the YAML valid (it stays
    # inside the indented environment mapping).
    awk -v project="${STACK_PROJECT}" '
        /^      KEYCLOAK_REALM:[[:space:]]/ {
            print
            print "      JGROUPS_CLUSTER_NAME: " project
            print "      KC_CACHE: local"
            next
        }
        { print }
    ' "${VERIFY_COMPOSE_FILE}" > "${VERIFY_COMPOSE_FILE}.tmp" \
        && mv "${VERIFY_COMPOSE_FILE}.tmp" "${VERIFY_COMPOSE_FILE}"
}

stack_compose() {
    # Thin wrapper: pinned project + dedicated compose file. Every
    # call lands in the ``usher-verify`` namespace so the development
    # ``usher-library`` project is untouched.
    docker compose -p "${STACK_PROJECT}" -f "${VERIFY_COMPOSE_FILE}" "$@"
}

stack_teardown() {
    # Idempotent cleanup: bring the verification project down with
    # ``-v`` so the recorrido reproducibility check starts from a
    # clean slate. ``|| true`` keeps the function safe when the
    # stack was never started or was already torn down by a previous
    # run. The development project (``usher-library``) is never
    # touched by this function.
    stack_compose down -v >/dev/null 2>&1 || true
    docker rm -f "${STACK_PORT_HOLDER}" >/dev/null 2>&1 || true
}

stack_wait_or_dump() {
    # `up -d --wait` exits non-zero when any service fails to reach healthy.
    # On failure, list every non-healthy service and dump its recent logs.
    local up_output
    up_output="$(stack_compose up -d --wait 2>&1)" || {
        echo "${up_output}" | tail -n 20 >&2
        section "stack: services failed to reach healthy"
        # Use `--all` so exited containers are not omitted, and cross-check
        # against `ps --services` to catch cascade-skipped services.
        local ps_rows services_list unhealthy=""
        ps_rows="$(stack_compose ps --all --format $'{{.Service}}\\t{{.State}}\\t{{.Health}}' 2>/dev/null || true)"
        services_list="$(stack_compose ps --services 2>/dev/null || true)"
        # Parse rows of "service<TAB>state<TAB>health": only
        # ``State=running`` AND ``Health=healthy`` is acceptable.
        # ``Health`` is the empty string for services that have
        # no healthcheck (Compose leaves it blank); in that case
        # the State alone is the contract (a healthy state, no
        # healthcheck).
        while IFS=$'\t' read -r svc state health; do
            [ -z "${svc}" ] && continue
            if [ "${state}" != "running" ] || [ "${health}" != "healthy" ]; then
                unhealthy="${unhealthy:+${unhealthy}${IFS}}${svc}"
            fi
        done <<EOF
${ps_rows}
EOF
        # Any declared service missing from ps_rows is, by
        # definition, not running and must be surfaced. ``xargs``
        # turns the newline-separated list into positional
        # arguments; ``-n1`` reads them one at a time so a service
        # name that contains spaces would still be handled (the
        # development compose does not use any, but defensive
        # parsing is cheap).
        if [ -n "${services_list}" ]; then
            while IFS= read -r svc; do
                [ -z "${svc}" ] && continue
                case "${ps_rows}" in
                    *"${svc}"*) ;;
                    *) unhealthy="${unhealthy:+${unhealthy}${IFS}}${svc}" ;;
                esac
            done <<EOF
${services_list}
EOF
        fi
        if [ -z "${unhealthy}" ]; then
            echo "ERROR: stack up exited non-zero but every service reports healthy; inspect the output above" >&2
            return 1
        fi
        echo "Non-healthy services:" >&2
        for svc in ${unhealthy}; do
            echo "  - ${svc}" >&2
            echo "--- logs: ${svc} ---" >&2
            stack_compose logs --no-color --tail=80 "${svc}" >&2 || true
        done
        return 1
    }
}

stack_check_health() {
    # Verify `GET /health` returns 200 with postgres and redis probes ok
    # on the verification backend port (default 18000).
    local body
    body="$(curl -fsS "http://localhost:${BACKEND_PORT}/health")" || {
        echo "ERROR: GET /health did not respond with 200 on port ${BACKEND_PORT}" >&2
        return 1
    }
    local status
    status="$(printf '%s' "${body}" | sed -n 's/.*"status":[[:space:]]*"\([^"]*\)".*/\1/p' | head -n 1)"
    if [ "${status}" != "ok" ]; then
        echo "ERROR: GET /health returned status=${status}; body=${body}" >&2
        return 1
    fi
    # Parse each probe's `ok` flag with sed to avoid host JSON parser deps.
    local probe_pg probe_redis
    probe_pg="$(printf '%s' "${body}" \
        | sed -n 's/.*"name":[[:space:]]*"postgres"[^}]*"ok":[[:space:]]*\(true\|false\).*/\1/p' \
        | head -n 1)"
    probe_redis="$(printf '%s' "${body}" \
        | sed -n 's/.*"name":[[:space:]]*"redis"[^}]*"ok":[[:space:]]*\(true\|false\).*/\1/p' \
        | head -n 1)"
    if [ "${probe_pg}" != "true" ] || [ "${probe_redis}" != "true" ]; then
        echo "ERROR: health probes not ok (postgres=${probe_pg}, redis=${probe_redis}); body=${body}" >&2
        return 1
    fi
    echo "GET /health: status=ok, probes ok (postgres, redis)"
}

stack_check_book_api() {
    # Verify automatic book ingestion and the public reading API on the
    # verification backend port (default 18000).
    local url="http://localhost:${BACKEND_PORT}/api/v1/books/the-fall-of-the-house-of-usher/chapters/1"
    local headers_file="${VERIFY_TMP_DIR}/book-headers.txt"
    local body
    body="$(curl -fsS -D "${headers_file}" "${url}")" || {
        echo "ERROR: GET ${url} did not respond with 200" >&2
        return 1
    }
    if ! printf '%s' "${body}" | grep -q "The Fall of the House of Usher"; then
        echo "ERROR: GET ${url} did not include expected book title" >&2
        return 1
    fi
    if ! printf '%s' "${body}" | grep -q "During the whole of a dull, dark, and soundless day"; then
        echo "ERROR: GET ${url} did not include expected opening narrative text" >&2
        return 1
    fi
    if ! grep -qi "^etag:" "${headers_file}"; then
        echo "ERROR: GET ${url} did not return an ETag header" >&2
        return 1
    fi
    echo "GET /api/v1/books/.../chapters/1: status=200, canonical text and ETag verified"
}

stack_check_frontend_proxy() {
    # Verify frontend serves the SPA on deep links and proxies `/api/v1/books`
    # to the backend container over the isolated Compose network.
    local spa_url="http://localhost:${FRONTEND_PORT}/books/the-fall-of-the-house-of-usher"
    local proxy_url="http://localhost:${FRONTEND_PORT}/api/v1/books"
    local spa_body proxy_body

    spa_body="$(curl -fsS "${spa_url}")" || {
        echo "ERROR: GET ${spa_url} did not respond with 200" >&2
        return 1
    }
    if ! printf '%s' "${spa_body}" | grep -q "Usher Library"; then
        echo "ERROR: GET ${spa_url} did not serve the Usher Library SPA shell" >&2
        return 1
    fi

    proxy_body="$(curl -fsS "${proxy_url}")" || {
        echo "ERROR: GET ${proxy_url} did not proxy cleanly to backend" >&2
        return 1
    }
    if ! printf '%s' "${proxy_body}" | grep -q "the-fall-of-the-house-of-usher"; then
        echo "ERROR: GET ${proxy_url} did not return the published Usher book" >&2
        return 1
    fi
    echo "GET frontend SPA + /api/v1/books proxy: status=200 verified"
}

stack_check_realm_import() {
    # Confirm Keycloak imported 'usher-library' without deserialization
    # errors (e.g. unrecognized fields from newer Keycloak versions).
    local logs
    logs="$(stack_compose logs --no-color --tail=200 keycloak 2>&1)" || {
        echo "ERROR: could not read keycloak logs" >&2
        return 1
    }
    if ! printf '%s\n' "${logs}" | grep -q "Realm 'usher-library' imported"; then
        echo "ERROR: Keycloak did not import the realm 'usher-library'" >&2
        printf '%s\n' "${logs}" | tail -n 40 >&2
        return 1
    fi
    if printf '%s\n' "${logs}" | grep -qiE \
        "UnrecognizedPropertyException|InvalidFormatException|failed to import"; then
        echo "ERROR: Keycloak reported an import error in its logs" >&2
        printf '%s\n' "${logs}" | tail -n 40 >&2
        return 1
    fi
    echo "Keycloak realm 'usher-library' imported cleanly"
}

stack_check_auth() {
    # Verify OIDC auth surface on backend, Vite `/auth` proxy, and Keycloak discovery.
    local me_code me_proxy_code login_headers discovery_body

    me_code="$(curl -sS -o "${VERIFY_TMP_DIR}/auth-me.json" -w '%{http_code}' \
        "http://localhost:${BACKEND_PORT}/auth/me")" || {
        echo "ERROR: GET /auth/me failed on backend port ${BACKEND_PORT}" >&2
        return 1
    }
    if [ "${me_code}" != "401" ] || ! grep -q '"unauthenticated"' "${VERIFY_TMP_DIR}/auth-me.json"; then
        echo "ERROR: GET /auth/me expected 401 unauthenticated, got ${me_code}" >&2
        return 1
    fi

    me_proxy_code="$(curl -sS -o "${VERIFY_TMP_DIR}/auth-me-proxy.json" -w '%{http_code}' \
        "http://localhost:${FRONTEND_PORT}/auth/me")" || {
        echo "ERROR: GET /auth/me failed via frontend proxy port ${FRONTEND_PORT}" >&2
        return 1
    }
    if [ "${me_proxy_code}" != "401" ] || ! grep -q '"unauthenticated"' "${VERIFY_TMP_DIR}/auth-me-proxy.json"; then
        echo "ERROR: proxied GET /auth/me expected 401 unauthenticated, got ${me_proxy_code}" >&2
        return 1
    fi

    login_headers="${VERIFY_TMP_DIR}/auth-login-headers.txt"
    local login_code
    login_code="$(curl -sS -D "${login_headers}" -o /dev/null -w '%{http_code}' \
        "http://localhost:${FRONTEND_PORT}/auth/login")" || {
        echo "ERROR: GET /auth/login failed via frontend proxy port ${FRONTEND_PORT}" >&2
        return 1
    }
    if [ "${login_code}" != "302" ]; then
        echo "ERROR: GET /auth/login expected 302 redirect, got ${login_code}" >&2
        return 1
    fi
    if ! grep -qi "^location: http://localhost:${KEYCLOAK_PORT}/realms/usher-library/protocol/openid-connect/auth" "${login_headers}"; then
        echo "ERROR: GET /auth/login did not redirect to Keycloak realm auth endpoint" >&2
        cat "${login_headers}" >&2
        return 1
    fi
    if ! grep -qi "code_challenge_method=S256" "${login_headers}"; then
        echo "ERROR: GET /auth/login redirect is missing PKCE S256 challenge" >&2
        cat "${login_headers}" >&2
        return 1
    fi

    discovery_body="$(curl -fsS \
        "http://localhost:${KEYCLOAK_PORT}/realms/usher-library/.well-known/openid-configuration")" || {
        echo "ERROR: Keycloak OIDC discovery endpoint unreachable on port ${KEYCLOAK_PORT}" >&2
        return 1
    }
    if ! printf '%s' "${discovery_body}" | grep -q '"jwks_uri"'; then
        echo "ERROR: Keycloak OIDC discovery payload missing jwks_uri" >&2
        return 1
    fi
    if ! printf '%s' "${discovery_body}" | grep -q '"profile"' \
        || ! printf '%s' "${discovery_body}" | grep -q '"email"'; then
        echo "ERROR: Keycloak OIDC discovery missing standard profile/email scopes" >&2
        return 1
    fi
    echo "Auth endpoints (/auth/me=401, /auth/login=302 PKCE S256, Keycloak discovery) verified"
}

stack_check_styles() {
    # Verify automatic style seeding and `/api/v1/styles` directly and via Vite proxy.
    local url="http://localhost:${BACKEND_PORT}/api/v1/styles"
    local proxy_url="http://localhost:${FRONTEND_PORT}/api/v1/styles"
    local headers_file="${VERIFY_TMP_DIR}/styles-headers.txt"
    local body proxy_body

    body="$(curl -fsS -D "${headers_file}" "${url}")" || {
        echo "ERROR: GET ${url} did not respond with 200" >&2
        return 1
    }
    if ! printf '%s' "${body}" | grep -q '"editorial-italic"' \
        || ! printf '%s' "${body}" | grep -q '"iron-gall"' \
        || ! printf '%s' "${body}" | grep -q '"warm-rag"'; then
        echo "ERROR: GET ${url} did not include expected seeded styles" >&2
        return 1
    fi
    if ! grep -qi "^etag:" "${headers_file}"; then
        echo "ERROR: GET ${url} did not return an ETag header" >&2
        return 1
    fi

    proxy_body="$(curl -fsS "${proxy_url}")" || {
        echo "ERROR: GET ${proxy_url} did not proxy cleanly to backend" >&2
        return 1
    }
    if ! printf '%s' "${proxy_body}" | grep -q '"aged-parchment"'; then
        echo "ERROR: GET ${proxy_url} did not return seeded paper textures" >&2
        return 1
    fi
    echo "GET /api/v1/styles (direct + proxy): status=200, seeded styles and ETag verified"
}

stack_check_annotations() {
    # Verify public chapter annotations endpoint directly and via Vite proxy.
    local path="/api/v1/books/the-fall-of-the-house-of-usher/chapters/1/annotations"
    local direct_body proxy_body

    direct_body="$(curl -fsS "http://localhost:${BACKEND_PORT}${path}")" || {
        echo "ERROR: GET ${path} did not respond with 200 on backend" >&2
        return 1
    }
    if ! printf '%s' "${direct_body}" | grep -q '"annotations"'; then
        echo "ERROR: GET ${path} did not return annotations envelope" >&2
        return 1
    fi

    proxy_body="$(curl -fsS "http://localhost:${FRONTEND_PORT}${path}")" || {
        echo "ERROR: GET ${path} did not proxy cleanly through frontend" >&2
        return 1
    }
    if ! printf '%s' "${proxy_body}" | grep -q '"annotations"'; then
        echo "ERROR: proxied GET ${path} did not return annotations envelope" >&2
        return 1
    fi
    echo "GET ${path} (direct + proxy): status=200 verified"
}

stack_check_port_conflict() {
    # Occupy the verification backend port (18000) using the verification
    # backend image so no extra image is pulled; Compose must fail and
    # identify the conflicting port or service.
    section "stack: port conflict test"
    stack_teardown
    # Start the backend build so the image is present; ``build`` is
    # fast on a warm cache.
    stack_compose build backend >/dev/null

    # Occupy the host port with a long-running container based on
    # the **same image the verification project uses** — the image
    # tag is ``${STACK_PROJECT}-backend`` (the project-scoped tag
    # ``stack_compose build backend`` produces under
    # ``-p ${STACK_PROJECT}``). Referencing the dev-project tag
    # ``usher-library-backend`` here would fail on a clean runner
    # that only ran this section (no build of the dev project
    # happened), so the test would erroneously observe the port as
    # free. ``--network host`` is not portable; bind-publishing the
    # same host port keeps the test realistic.
    docker run -d --rm --name "${STACK_PORT_HOLDER}" \
        -p "${BACKEND_PORT}:8000" \
        --entrypoint sh \
        "${STACK_PROJECT}-backend" \
        -c 'sleep 600' >/dev/null

    local up_log
    up_log="$(stack_compose up -d --wait 2>&1)" || {
        local rc=$?
        echo "${up_log}" | tail -n 20 >&2
        # Check that the failure names the port or the backend service.
        if printf '%s\n' "${up_log}" | grep -qiE \
            "${BACKEND_PORT}|backend|address already in use"; then
            echo "port conflict correctly named (port=${BACKEND_PORT}, service=backend)" >&2
            stack_teardown
            return 0
        fi
        echo "ERROR: port conflict did not name the port or backend service" >&2
        stack_teardown
        return 1
    }
    # ``up`` succeeded despite the conflict — that means our
    # placeholder did not bind to it (likely because the host port is
    # not yet claimed by anyone). Fail the section so the negative
    # contract is preserved.
    echo "ERROR: stack up unexpectedly succeeded despite the port collision" >&2
    stack_teardown
    return 1
}

run_section_stack() {
    section "stack: full isolated startup check in project ${STACK_PROJECT}"

    # Prepare the dedicated compose file (strips ``name:`` lines,
    # remaps ports) and bring any leftover verification resources down.
    stack_prepare_compose
    stack_teardown

    # Rebuild before up so a stale image cache cannot mask changes.
    stack_compose build || return 1

    # First startup: every service must reach healthy.
    if ! stack_wait_or_dump; then
        stack_teardown
        return 1
    fi
    if ! stack_check_health; then
        stack_teardown
        return 1
    fi
    if ! stack_check_book_api; then
        stack_teardown
        return 1
    fi
    if ! stack_check_frontend_proxy; then
        stack_teardown
        return 1
    fi
    if ! stack_check_realm_import; then
        stack_teardown
        return 1
    fi
    if ! stack_check_auth; then
        stack_teardown
        return 1
    fi
    if ! stack_check_styles; then
        stack_teardown
        return 1
    fi
    if ! stack_check_annotations; then
        stack_teardown
        return 1
    fi

    # Tear down between the first start and the clean-slate restart check.
    stack_teardown

    # Clean restart: a second `up -d --wait` after `down -v` must reach healthy.
    if ! stack_wait_or_dump; then
        stack_teardown
        return 1
    fi
    if ! stack_check_health; then
        stack_teardown
        return 1
    fi
    if ! stack_check_book_api; then
        stack_teardown
        return 1
    fi
    if ! stack_check_frontend_proxy; then
        stack_teardown
        return 1
    fi
    if ! stack_check_auth; then
        stack_teardown
        return 1
    fi
    if ! stack_check_styles; then
        stack_teardown
        return 1
    fi
    if ! stack_check_annotations; then
        stack_teardown
        return 1
    fi

    # Tear down before the port-conflict test so the host port is free.
    stack_teardown

    # Port-conflict test: must exit 0 (verifying the conflict is reported).
    if ! stack_check_port_conflict; then
        stack_teardown
        return 1
    fi

    # Final defensive teardown so the host is left clean.
    stack_teardown
}

# ---------------------------------------------------------------------------
# Section dispatch.
# ---------------------------------------------------------------------------
section_backend() {
    if ! run_section_backend; then
        FAIL_COUNT=$((FAIL_COUNT + 1))
        echo "FAIL: backend section failed" >&2
    fi
}

section_frontend() {
    if ! run_section_frontend; then
        FAIL_COUNT=$((FAIL_COUNT + 1))
        echo "FAIL: frontend section failed" >&2
    fi
}

section_database() {
    if ! run_section_database; then
        FAIL_COUNT=$((FAIL_COUNT + 1))
        echo "FAIL: database section failed" >&2
    fi
}

section_all() {
    section_backend
    section_frontend
    section_database
    section_stack
}

# Runs the full isolated stack startup check without touching dev resources.
section_stack() {
    if ! run_section_stack; then
        FAIL_COUNT=$((FAIL_COUNT + 1))
        echo "FAIL: stack section failed" >&2
        # Final defensive teardown; ``stack_teardown`` is idempotent.
        stack_teardown
    fi
}

usage() {
    cat <<EOF
Usage: $0 [SECTION]

Sections:
  backend   lint + tests in the backend container
  frontend  lint + typecheck + tests + build in the frontend container
  database  disposable stack + migration cycle + integration tests
  stack     isolated full startup check and port-conflict test
  all       run backend, frontend, database, stack in order (default)
EOF
}

main() {
    local target="${1:-all}"
    case "${target}" in
        backend)  section_backend ;;
        frontend) section_frontend ;;
        database) section_database ;;
        stack)    section_stack ;;
        all)      section_all ;;
        -h|--help|help) usage; exit 0 ;;
        *)
            usage >&2
            echo "ERROR: unknown section '${target}'" >&2
            exit 2
            ;;
    esac

    if [ "${FAIL_COUNT}" -gt 0 ]; then
        echo
        echo "verify.sh: ${FAIL_COUNT} section(s) failed" >&2
        exit 1
    fi
    echo
    echo "verify.sh: all sections passed"
}

main "$@"