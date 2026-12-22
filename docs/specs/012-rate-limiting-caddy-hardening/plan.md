# Plan — Spec 012: Rate limiting en Redis, Caddy y hardening HTTP

Plan de `docs/specs/012-rate-limiting-caddy-hardening/spec.md` (implementada). Sin migraciones Alembic ni nuevas dependencias Python/Node; introduce Caddy únicamente en la topología productiva (`compose.prod.yaml` + `ADR-0011`) preservando `compose.yaml` de desarrollo intacto.

## Archivos afectados
```text
# ADR y documentación de configuración
docs/decisions/ADR-0011-caddy-production-edge.md      # R4: ADR que formaliza Caddy como borde productivo, TLS, CSP y separación dev/prod
.env.example                                          # R1, R4: variables configurables de rate limit, `TRUST_PROXY_HEADERS` y `SITE_ADDRESS` (solo placeholders)

# Backend — dominio, adaptador Redis, middleware HTTP y cableado de endpoints
backend/app/core/config.py                            # R1–R2: configuración de rate limits (`rate_limit_enabled`, ventanas/umbrales por grupo, `trust_proxy_headers`)
backend/app/domain/rate_limit.py                      # R1–R3: lógica pura de políticas de límite, extracción segura de IP de cliente y sanitización de `X-Request-ID`
backend/app/infrastructure/rate_limiter.py            # R1: adaptador `RedisRateLimiter` atómico (Lua `INCR` + `PEXPIRE` en Redis) *fail-closed* con cierre ordenado
backend/app/api/rate_limit.py                         # R1–R2: dependencias FastAPI reutilizables (`require_auth_rate_limit`, `require_user_rate_limit(scope)`)
backend/app/api/middleware.py                         # R3: middleware ASGI/HTTP de `X-Request-ID`, cabeceras base de seguridad y log estructurado sin secretos
backend/app/api/{auth,annotations,comments,users,admin}.py # R1: aplicar rate limits en login/callback, POST annotations, POST comments, PATCH users/me y mutaciones admin
backend/app/api/errors.py & main.py                   # R1, R3: handler `RateLimitExceededError` (429 + `Retry-After`) y `RateLimitInfrastructureError` (503), montaje de middleware y cierre de `rate_limiter` en `_lifespan`

# Producción — Caddy y frontend multi-stage
.dockerignore                                         # R4: excluir secretos y artefactos locales del contexto de build productivo
infra/caddy/Dockerfile                                # R4: build multi-stage (compila `frontend/` con pnpm y empaqueta `dist/` en `caddy:2.8-alpine` validando `Caddyfile`)
infra/caddy/Caddyfile                                 # R4: reverse proxy `/api/*` y `/auth/*`, SPA estática, CSP restrictiva, HSTS, cabeceras de seguridad y bloque Keycloak
compose.prod.yaml                                     # R4: topología productiva sin puertos públicos en Postgres/Redis/Backend/Keycloak, Caddy en 80/443, `TRUST_PROXY_HEADERS=true`

# Tests y verificación
backend/tests/test_rate_limit_domain.py               # R1–R3: TDD dominio puro (políticas, extracción de IP, anti-spoofing, sanitización de `X-Request-ID`)
backend/tests/test_hardening_api.py                   # R1–R3: tests API + negativos seguridad (429 + Retry-After por scope, spoofing XFF, fail-closed 503, cabeceras HTTP, X-Request-ID)
backend/tests/integration/test_rate_limiter.py        # R1: integración real contra Redis (conteo atómico, TTL, 429 exacto y Retry-After)
scripts/verify.sh                                     # R5: validar `infra/caddy/Caddyfile`, `compose.prod.yaml config` y build del stage productivo del frontend
```

## Decisiones clave (alternativa descartada entre corchetes)
1. **Script Lua atómico (`INCR` + `PEXPIRE` si count == 1 + `PTTL`) en Redis** [dos comandos separados `INCR` + `EXPIRE`]: evita ventanas huérfanas sin expiración si un proceso cae entre ambos comandos y devuelve el `Retry-After` exacto en un solo round-trip.
2. **Rate limiter *fail-closed* (`503`) solo en auth y mutaciones** [*fail-open* global o limitar también lecturas públicas]: alinea seguridad con `security.md` §2.7 y con las sesiones Redis sin degradar la lectura pública del libro.
3. **`compose.prod.yaml` separado + `frontend-dev` como primer stage por defecto en `frontend/Dockerfile`** [meter Caddy en `compose.yaml`]: mantiene HMR rápido en desarrollo local y hace que `compose.yaml` y `scripts/verify.sh` sigan usando `frontend-dev` sin fricción, mientras producción compila `target: frontend-prod` (o copia `dist/` en Caddy).
4. **Caddy sirviendo `dist/` directamente en imagen `caddy:2-alpine` construida con multi-stage (`infra/caddy/Dockerfile` o volumen compartido desde `frontend-prod`)** [mantener un contenedor Node corriendo en producción]: elimina el runtime Node en producción dejando únicamente Caddy sirviendo archivos estáticos + proxy a FastAPI.

## Estrategia de verificación
- Backend offline (TDD dominio + negativos API/hardening): `cd backend && ruff check . && pytest -q`.
- Frontend: `cd frontend && pnpm run lint && pnpm run typecheck && node --test && pnpm run build`.
- Validación productiva: `docker compose -f compose.prod.yaml config -q`, `caddy validate` sobre `infra/caddy/Caddyfile` y build de la imagen productiva Caddy+frontend.
- Suite espejo CI: `./scripts/verify.sh all` (incluyendo `test_rate_limiter.py` contra Redis real).

## Checklist de bloques
1. [x] **ADR-0011 y dominio puro de rate limiting / IP / `X-Request-ID` — TDD (`R1–R4`):** redactar `ADR-0011-caddy-production-edge.md`, escribir `test_rate_limit_domain.py` e implementar `domain/rate_limit.py`.
2. [x] **Rate limiter en Redis, middleware de cabeceras/observabilidad y cableado API (`R1–R3`):** implementar `config.py`, `rate_limiter.py`, `api/rate_limit.py`, `api/middleware.py`, proteger endpoints, añadir handlers en `errors.py`/`main.py` y pasar `test_hardening_api.py`.
3. [x] **Topología productiva con Caddy y multi-stage frontend (`R4`):** crear `infra/caddy/Caddyfile`, `infra/caddy/Dockerfile` (o stage productivo en `frontend/Dockerfile`), `compose.prod.yaml` y actualizar `.env.example`.
4. [x] **Integración Redis real, validación Caddy en `verify.sh` y verificación completa (`R1–R5`):** añadir `tests/integration/test_rate_limiter.py`, ampliar `scripts/verify.sh`, pasar `./scripts/verify.sh all` y reconstruir el stack de desarrollo.
