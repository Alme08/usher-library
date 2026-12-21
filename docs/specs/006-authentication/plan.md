# Plan — Spec 006: Autenticación OIDC (Keycloak), sesiones server-side y autorización base

Plan de `docs/specs/006-authentication/spec.md` (implementada). Sin migraciones Alembic nuevas; añade `PyJWT[crypto]` y promueve `httpx` a runtime en `backend/pyproject.toml` (documentado en `ADR-0010`).

## Archivos afectados
```text
docs/decisions/ADR-0010-oidc-jwt-dependencies.md   # R12: ADR de PyJWT[crypto] + httpx en runtime
backend/pyproject.toml                             # R2, R12: mover `httpx` a runtime y añadir `PyJWT[crypto]`

backend/app/domain/auth.py                         # R1–R4, R7–R8: modelos puros (`AuthenticatedUser`, `OidcIdentity`), PKCE S256, `sanitize_return_to`, `derive_username_base`, reglas de expiración y permisos (`can_access_admin`, `require_active`)
backend/app/application/auth_service.py            # R1–R9: casos de uso `start_login`, `complete_callback`, `resolve_session_user`, `logout`, `revoke_user_sessions` sobre puertos
backend/app/infrastructure/oidc_client.py          # R1–R2, R9: cliente async Keycloak (token exchange + caché JWKS + validación RS256 con PyJWT)
backend/app/infrastructure/session_store.py        # R1, R4, R6, R9: almacén Redis fail-closed (`GETDEL` para `state`, sesiones con TTL deslizante/absoluto e índice por usuario)
backend/app/infrastructure/user_repository.py      # R3, R5, R9: lookup/aprovisionamiento concurrente de `users` (colisiones de `username`, siempre `READER`/`active`) + escritura en `audit_events`
backend/app/api/auth.py                            # R1–R8: router `/auth` (`GET /login`, `GET /callback`, `GET /me`, `POST /logout`), cookies `HttpOnly`/`Secure`/`SameSite=Lax`, CSRF (`Origin` + `X-CSRF-Token`) y dependencias `get_current_user` / `require_admin`
backend/app/api/errors.py & main.py & config.py    # R4–R9: errores `unauthenticated`/`account_suspended`/`csrf_failed`/`authentication_failed`, montaje de `auth_router` y configuración OIDC/sesión

compose.yaml & .env.example & infra/keycloak/realm-export.json  # R10: puerto `8080` Keycloak, `KEYCLOAK_*` y `APP_ORIGIN` en backend, `redirectUris` `:5173`, `registrationAllowed: true` en dev
frontend/vite.config.ts                            # R10: proxear `/auth` además de `/api` hacia `API_PROXY_TARGET`
frontend/src/lib/api/auth.ts & auth.test.ts        # R5–R6, R11: cliente `/auth/me` y `POST /auth/logout` con `X-CSRF-Token` y tests `node --test`
frontend/src/features/auth/useAuth.ts & AuthControls.tsx        # R11: estado de sesión en memoria (sin `localStorage`) y controles discretos *Sign in* / usuario / *Sign out*
frontend/src/features/reader/{LibraryView,BookSpread,ScrollReader,ReaderView}.tsx & App.tsx & styles/reader.css  # R11: integrar `AuthControls`

backend/tests/test_auth_domain.py                  # R1–R4, R7–R8: TDD dominio puro (PKCE, `return_to`, usernames, sesiones, roles)
backend/tests/test_auth_api.py                     # R1–R9: tests API + batería negativa de seguridad (state/nonce/PKCE/iss/aud/firma, fixation, suspended, CSRF, fail-closed)
backend/tests/integration/test_auth_persistence.py # R3–R6, R9: integración real PostgreSQL + Redis (users, colisiones, sesiones, revocación, audit_events)
scripts/verify.sh                                  # R10: comprobar `GET /auth/me` -> 401 y proxy `/auth/me` en `stack`
```

## Decisiones clave (alternativa descartada entre corchetes)
1. **`PyJWT[crypto]` + `httpx` con validación RS256 contra JWKS** [`authlib`]: menor superficie de dependencia, control explícito de `iss`/`aud`/`nonce`/`exp` y fácil testabilidad offline con pares RSA efímeros.
2. **Separar `KEYCLOAK_PUBLIC_URL` (navegador e `iss`) y `KEYCLOAK_INTERNAL_URL` (token/JWKS en red Docker)** [URL única]: evita el clásico fallo *split-horizon* donde `keycloak:8080` no coincide con `http://localhost:8080` en el navegador.
3. **CSRF por doble defensa: `Origin`/`Referer` + `X-CSRF-Token` ligado a la sesión Redis (devuelto solo en `/auth/me`)** [solo `SameSite`]: cumple `authentication.md` §20 y queda listo como dependencia reutilizable para Specs 007–011.
4. **`GETDEL` atómico en Redis para `state` OIDC** [`GET` + `DEL`]: impide carreras/replays en `/auth/callback`.
5. **Cookie `Secure=True` por defecto** [`Secure=False` en dev]: `http://localhost` es contexto seguro en navegadores modernos; configurable por env (`SESSION_COOKIE_SECURE`) solo si hace falta en red local sin TLS.
6. **Auto-registro habilitado en `realm-export.json` de desarrollo sin contraseñas en Git** [usuario con password fija]: cero credenciales en control de versiones (`AGENTS.md`).

## Estrategia de verificación
- Backend offline (TDD dominio + negativos seguridad): `cd backend && ruff check . && pytest -q`.
- Frontend: `cd frontend && npm run lint && npm run typecheck && node --test && npm run build`.
- Suite espejo CI: `./scripts/verify.sh all` (incluye integración real PostgreSQL + Redis y verificación de importación limpia del `realm-export.json` en Keycloak 24).
- Recorrido manual E2E en `http://localhost:5173/`: *Sign in* → registro en Keycloak (`localhost:8080`) → vuelta autenticada → `/auth/me` → *Sign out*.

## Checklist de bloques
1. [x] **Dependencias, ADR-0010 y Keycloak dev (`R10, R12`):** crear `ADR-0010`, actualizar `pyproject.toml`, `compose.yaml`, `.env.example`, `realm-export.json` y proxy `/auth` en `vite.config.ts`.
2. [x] **Dominio puro de auth — TDD (`R1–R4, R7–R8`):** escribir `test_auth_domain.py` e implementar `app/domain/auth.py` (PKCE, `return_to`, derivación de `username`, políticas de sesión/rol/CSRF).
3. [x] **Infraestructura PostgreSQL, Redis y OIDC (`R1–R6, R9`):** implementar `user_repository.py`, `session_store.py`, `oidc_client.py` y `application/auth_service.py`.
4. [x] **API `/auth/*`, dependencias de autorización y batería de seguridad (`R1–R9`):** implementar `api/auth.py`, ampliar `errors.py`/`config.py`/`main.py` y pasar todos los tests negativos en `test_auth_api.py`.
5. [x] **Controles discretos en frontend (`R11`):** implementar `lib/api/auth.ts` + tests, `useAuth.ts`, `AuthControls.tsx` e integrarlo en `LibraryView`, `BookSpread` y `ScrollReader` sin alterar la lectura anónima.
6. [x] **Integración real y verificación completa (`R1–R12`):** añadir `tests/integration/test_auth_persistence.py`, ampliar `scripts/verify.sh`, pasar `./scripts/verify.sh all` y revisar `git diff` contra la spec.
