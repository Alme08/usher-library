#!/usr/bin/env bash
# Idempotently provision the production Keycloak realm and confidential OIDC
# client for Usher Library using kcadm.sh inside the running keycloak container.
#
# Reads configuration from `.env` (or ENV_FILE) so no secrets or production
# domains are ever committed to Git. Safe to re-run after domain or secret updates.
#
# Usage:
#   ./scripts/bootstrap-keycloak-prod.sh
#   ENV_FILE=/srv/usher-library/.env ./scripts/bootstrap-keycloak-prod.sh
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
COMPOSE_FILE="${COMPOSE_FILE:-${REPO_ROOT}/compose.prod.yaml}"
ENV_FILE="${ENV_FILE:-${REPO_ROOT}/.env}"

if [ ! -f "${ENV_FILE}" ]; then
    echo "ERROR: environment file not found: ${ENV_FILE}" >&2
    exit 1
fi

# Load variables from ENV_FILE without leaking them to stdout.
set -a
# shellcheck source=/dev/null
source "${ENV_FILE}"
set +a

KEYCLOAK_ADMIN="${KEYCLOAK_ADMIN:-admin}"
KEYCLOAK_REALM="${KEYCLOAK_REALM:-usher-library}"
KEYCLOAK_CLIENT_ID="${KEYCLOAK_CLIENT_ID:-usher-library-backend}"
APP_ORIGIN="${APP_ORIGIN:-}"
KEYCLOAK_ADMIN_PASSWORD="${KEYCLOAK_ADMIN_PASSWORD:-}"
KEYCLOAK_CLIENT_SECRET="${KEYCLOAK_CLIENT_SECRET:-}"

# Fail closed on missing or development placeholder values.
for var_name in APP_ORIGIN KEYCLOAK_ADMIN_PASSWORD KEYCLOAK_CLIENT_SECRET; do
    val="${!var_name}"
    if [ -z "${val}" ]; then
        echo "ERROR: ${var_name} must be set in ${ENV_FILE}" >&2
        exit 1
    fi
    if [ "${val}" = "change_me_in_local_env" ] || [ "${val}" = "admin" ]; then
        echo "ERROR: ${var_name} cannot use a development placeholder in production" >&2
        exit 1
    fi
done

# Strip any trailing slash from APP_ORIGIN and enforce HTTPS.
APP_ORIGIN="${APP_ORIGIN%/}"
case "${APP_ORIGIN}" in
    https://*) ;;
    *)
        echo "ERROR: APP_ORIGIN must use https:// in production (got '${APP_ORIGIN}')" >&2
        exit 1
        ;;
esac

echo "Provisioning Keycloak realm '${KEYCLOAK_REALM}' and client '${KEYCLOAK_CLIENT_ID}' for ${APP_ORIGIN}..."

docker compose -f "${COMPOSE_FILE}" exec -T \
    -e KC_BOOTSTRAP_ADMIN="${KEYCLOAK_ADMIN}" \
    -e KC_BOOTSTRAP_PASSWORD="${KEYCLOAK_ADMIN_PASSWORD}" \
    -e KC_BOOTSTRAP_REALM="${KEYCLOAK_REALM}" \
    -e KC_BOOTSTRAP_CLIENT_ID="${KEYCLOAK_CLIENT_ID}" \
    -e KC_BOOTSTRAP_CLIENT_SECRET="${KEYCLOAK_CLIENT_SECRET}" \
    -e KC_BOOTSTRAP_APP_ORIGIN="${APP_ORIGIN}" \
    keycloak bash -s <<'EOF'
set -euo pipefail

KCADM="/opt/keycloak/bin/kcadm.sh"
KCADM_CFG="/tmp/kcadm-prod.config"
trap 'rm -f "${KCADM_CFG}"' EXIT

"${KCADM}" config credentials \
    --config "${KCADM_CFG}" \
    --server http://localhost:8080 \
    --realm master \
    --user "${KC_BOOTSTRAP_ADMIN}" \
    --password "${KC_BOOTSTRAP_PASSWORD}" >/dev/null

# 1. Create or update the Usher Library realm.
if "${KCADM}" get "realms/${KC_BOOTSTRAP_REALM}" --config "${KCADM_CFG}" >/dev/null 2>&1; then
    echo "Realm '${KC_BOOTSTRAP_REALM}' already exists; updating settings..."
    "${KCADM}" update "realms/${KC_BOOTSTRAP_REALM}" \
        --config "${KCADM_CFG}" \
        -s enabled=true \
        -s 'displayName=Usher Library' \
        -s sslRequired=external \
        -s loginTheme=usher-library \
        -s registrationAllowed=true \
        -s verifyEmail=false \
        -s loginWithEmailAllowed=true \
        -s duplicateEmailsAllowed=false \
        -s bruteForceProtected=true \
        -s permanentLockout=false \
        -s defaultSignatureAlgorithm=RS256 \
        -s accessTokenLifespan=1800 \
        -s ssoSessionIdleTimeout=1800 \
        -s ssoSessionMaxLifespan=604800 >/dev/null
else
    echo "Creating realm '${KC_BOOTSTRAP_REALM}'..."
    "${KCADM}" create realms \
        --config "${KCADM_CFG}" \
        -s "realm=${KC_BOOTSTRAP_REALM}" \
        -s enabled=true \
        -s 'displayName=Usher Library' \
        -s sslRequired=external \
        -s loginTheme=usher-library \
        -s registrationAllowed=true \
        -s verifyEmail=false \
        -s loginWithEmailAllowed=true \
        -s duplicateEmailsAllowed=false \
        -s bruteForceProtected=true \
        -s permanentLockout=false \
        -s defaultSignatureAlgorithm=RS256 \
        -s accessTokenLifespan=1800 \
        -s ssoSessionIdleTimeout=1800 \
        -s ssoSessionMaxLifespan=604800 >/dev/null
fi

# 2. Create or update the confidential OIDC backend client (PKCE S256).
EXISTING_CLIENT_UUID="$(
    "${KCADM}" get clients \
        --config "${KCADM_CFG}" \
        -r "${KC_BOOTSTRAP_REALM}" \
        -q "clientId=${KC_BOOTSTRAP_CLIENT_ID}" \
        --fields id \
        --format csv \
        --noquotes | head -n 1 | tr -d '\r'
)"

REDIRECT_URIS="[\"${KC_BOOTSTRAP_APP_ORIGIN}/auth/callback\"]"
WEB_ORIGINS="[\"${KC_BOOTSTRAP_APP_ORIGIN}\"]"
POST_LOGOUT_URI="${KC_BOOTSTRAP_APP_ORIGIN}/"

if [ -n "${EXISTING_CLIENT_UUID}" ]; then
    echo "Client '${KC_BOOTSTRAP_CLIENT_ID}' already exists (${EXISTING_CLIENT_UUID}); updating..."
    "${KCADM}" update "clients/${EXISTING_CLIENT_UUID}" \
        --config "${KCADM_CFG}" \
        -r "${KC_BOOTSTRAP_REALM}" \
        -s enabled=true \
        -s protocol=openid-connect \
        -s publicClient=false \
        -s consentRequired=false \
        -s standardFlowEnabled=true \
        -s implicitFlowEnabled=false \
        -s directAccessGrantsEnabled=false \
        -s serviceAccountsEnabled=false \
        -s frontchannelLogout=true \
        -s "secret=${KC_BOOTSTRAP_CLIENT_SECRET}" \
        -s "redirectUris=${REDIRECT_URIS}" \
        -s "webOrigins=${WEB_ORIGINS}" \
        -s 'attributes."pkce.code.challenge.method"=S256' \
        -s "attributes.\"post.logout.redirect.uris\"=${POST_LOGOUT_URI}" \
        -s 'attributes."use.jwks.url"=true' >/dev/null
else
    echo "Creating client '${KC_BOOTSTRAP_CLIENT_ID}'..."
    "${KCADM}" create clients \
        --config "${KCADM_CFG}" \
        -r "${KC_BOOTSTRAP_REALM}" \
        -s "clientId=${KC_BOOTSTRAP_CLIENT_ID}" \
        -s enabled=true \
        -s protocol=openid-connect \
        -s publicClient=false \
        -s consentRequired=false \
        -s standardFlowEnabled=true \
        -s implicitFlowEnabled=false \
        -s directAccessGrantsEnabled=false \
        -s serviceAccountsEnabled=false \
        -s frontchannelLogout=true \
        -s "secret=${KC_BOOTSTRAP_CLIENT_SECRET}" \
        -s "redirectUris=${REDIRECT_URIS}" \
        -s "webOrigins=${WEB_ORIGINS}" \
        -s 'attributes."pkce.code.challenge.method"=S256' \
        -s "attributes.\"post.logout.redirect.uris\"=${POST_LOGOUT_URI}" \
        -s 'attributes."use.jwks.url"=true' >/dev/null
fi

echo "Keycloak production bootstrap complete."
EOF
