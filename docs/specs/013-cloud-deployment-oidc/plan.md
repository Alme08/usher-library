# Plan — Spec 013: Despliegue cloud con OIDC estándar y servicios administrados

Plan de `docs/specs/013-cloud-deployment-oidc/spec.md` (implementada). Sin migraciones Alembic ni nuevas dependencias Python/Node; mantiene `compose.yaml` y Keycloak intactos como modo por defecto y añade compatibilidad OIDC estándar + Postgres TLS + imagen productiva multi-stage para despliegue cloud a \$0.

## Archivos afectados
```text
# ADR y documentación operativa
docs/decisions/ADR-0012-generic-oidc-cloud-deployment.md  # R1, R5: formaliza OIDC Discovery y despliegue cloud same-origin
docs/deployment.md                                        # R5: añade sección de despliegue cloud $0 (Vercel + Render + Postgres/Redis + OIDC)
.env.example                                              # R1–R4: documenta variables OIDC_* opcionales y notas de despliegue cloud

# Backend — dominio puro (TDD)
backend/app/domain/db_url.py                              # R3: parseo/normalización pura de PostgreSQL URLs (sslmode, channel_binding, asyncpg/SQLAlchemy)
backend/app/domain/startup_security.py                    # R2: valida modo OIDC genérico (https issuer, client_id/secret, database_url sin placeholders)

# Backend — configuración, infraestructura y cableado
backend/app/core/config.py                                # R1, R4: campos `oidc_issuer_url`, `oidc_client_id`, `oidc_client_secret`, `oidc_token_auth_method`, `oidc_discovery_ttl_seconds` y alias `PORT` para `backend_port`
backend/app/infrastructure/database.py                    # R3: aplica URL normalizada y `connect_args={"ssl": ...}` en `create_async_db_engine`
backend/alembic/env.py                                    # R3: usa normalización TLS en `run_migrations_online_async`
backend/app/infrastructure/probes.py                      # R3: `check_postgres` conecta vía `settings.database_url` normalizado (con TLS)
backend/app/core/startup.py                               # R2, R3: `_inspect_db_state` usa `settings.database_url` normalizado; pasa inputs OIDC al guardia de arranque
backend/app/application/auth_service.py                   # R1: `OidcClientPort.build_authorization_url` y `build_logout_url` pasan a `async def` (logout opcional `str | None`)
backend/app/infrastructure/oidc_client.py                 # R1, R2: añade `GenericOidcClient` (OIDC Discovery con caché, validación issuer/HTTPS, post/basic auth, logout opcional) junto a `KeycloakOidcClient`
backend/app/api/auth.py                                   # R1: selecciona `GenericOidcClient` cuando `oidc_issuer_url` está definido, si no `KeycloakOidcClient`

# Producción y borde cloud
infra/backend/Dockerfile                                  # R4: imagen multi-stage productiva (sin `[dev]`, non-root, `content/` embebido)
compose.prod.yaml                                         # R4: construye `backend` desde `infra/backend/Dockerfile` (`context: .`)
frontend/vercel.json.example                              # R5: plantilla de rewrites same-origin `/api/*` y `/auth/*`, fallback SPA y cabeceras CSP/HSTS

# Tests y verificación
backend/tests/test_db_url_domain.py                       # R3: TDD normalización de URLs Postgres (Neon/Supabase/local)
backend/tests/test_startup_security.py                    # R2: tests positivos y negativos en modo OIDC genérico y Keycloak
backend/tests/test_oidc_client.py                         # R1, R2: tests de `GenericOidcClient` (discovery, caché, issuer mismatch, downgrade HTTP, post/basic, rotación JWKS, logout opcional)
backend/tests/test_probes.py & integration/test_probes.py # R3: cobertura de `check_postgres` vía `database_url` + SSL
backend/tests/test_{auth,annotations,comments,hardening,moderation,public_cache,reader_profile}_api.py  # R1: adaptar stubs de `_FakeOidcClient` a `async def`
scripts/verify.sh                                         # R4: validar también el build de `infra/backend/Dockerfile` en verificación productiva
```

## Decisiones clave (alternativa descartada entre corchetes)
1. **`OidcClientPort` con `build_authorization_url` y `build_logout_url` asíncronos** [bloqueo síncrono o discovery obligatorio en import/startup]: permite discovery lazy y cacheado con `httpx.AsyncClient` sin bloquear el event loop ni tumbar el arranque de lectura pública si el IdP tarda en responder.
2. **Validación estricta del `issuer` descubierto y uso del `issuer` exacto del documento para verificar JWT** [hacer `.rstrip("/")` a ciegas]: previene sustitución de emisor y a la vez soporta proveedores como Auth0 cuyo `iss` lleva barra final.
3. **Imagen productiva separada en `infra/backend/Dockerfile` con `context: .`** [modificar `backend/Dockerfile` de desarrollo]: mantiene el flujo rápido de desarrollo/CI (`pytest`/`ruff` dentro del contenedor) intacto y espeja la convención existente de `infra/caddy/Dockerfile`, permitiendo embeber `content/` sin bind mounts.
4. **Plantilla `frontend/vercel.json.example` en Git + `vercel.json` configurado al desplegar** [hardcodear una URL falsa de Render en `frontend/vercel.json`]: evita un rewrite roto en el repo mientras da una copia exacta lista para sustituir por la URL real de Render.

## Estrategia de verificación
- Backend offline (TDD dominio + negativos seguridad + OIDC discovery): `cd backend && ruff check . && pytest -q`.
- Frontend: `cd frontend && pnpm run lint && pnpm run typecheck && node --test && pnpm run build`.
- Imagen productiva + Compose prod: `docker build -f infra/backend/Dockerfile .` y `docker compose --env-file .env.example -f compose.prod.yaml config -q`.
- Suite espejo CI completa: `./scripts/verify.sh all`.

## Checklist de bloques
1. [x] **ADR-0012 y dominio puro — TDD (`R2–R3`):** redactar `ADR-0012-generic-oidc-cloud-deployment.md`, escribir tests TDD y construir `domain/db_url.py` y actualizar `domain/startup_security.py`.
2. [x] **Conectividad Postgres TLS unificada y `config.py` (`R1, R3, R4`):** actualizar `config.py` (variables `OIDC_*` + alias `PORT`), `database.py`, `alembic/env.py`, `probes.py` y `startup.py` + tests.
3. [x] **`GenericOidcClient` con OIDC Discovery y cableado auth (`R1–R2`):** actualizar `OidcClientPort` (`async def`), implementar `GenericOidcClient` con tests completos (`test_oidc_client.py`), cablear `api/auth.py` y adaptar stubs de tests API.
4. [x] **Imagen productiva multi-stage, borde Vercel y runbook (`R4–R5`):** crear `infra/backend/Dockerfile`, actualizar `compose.prod.yaml`, crear `frontend/vercel.json.example`, actualizar `.env.example`, `docs/deployment.md` y `scripts/verify.sh`, y ejecutar verificación completa.
