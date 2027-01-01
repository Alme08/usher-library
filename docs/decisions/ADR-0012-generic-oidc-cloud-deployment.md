# ADR-0012 — OIDC estándar por Discovery y despliegue cloud same-origin

- Estado: aceptado (2027-01-01).
- Spec: `docs/specs/013-cloud-deployment-oidc/spec.md`.

## Contexto

`ADR-0003` eligió **Keycloak 24** como proveedor de identidad OIDC para desarrollo local (`compose.yaml`) y despliegues en VPS (`compose.prod.yaml`). Aunque el dominio (`backend/app/domain/auth.py`) y la capa de aplicación (`backend/app/application/auth_service.py`) ya son agnósticos al proveedor y solo consumen claims OIDC estándar (`sub`, `preferred_username`, `name`, `email`) manteniendo roles y estado en PostgreSQL, el cliente de infraestructura (`KeycloakOidcClient`) construía rutas específicas de realm de Keycloak (`/realms/{realm}/protocol/openid-connect/...`).

Autoalojar Keycloak 24 exige ~4 GB de RAM en un VPS dedicado, lo que impide publicar una instancia productiva o de demostración en infraestructura administrada de costo cero (Vercel + Render + PostgreSQL administrado + Upstash Redis + IdP OIDC administrado como Zitadel o Auth0).

## Decisión

1. **Mantener Keycloak como modo por defecto y añadir un adaptador OIDC estándar por Discovery:**
   - Cuando `OIDC_ISSUER_URL` no está definido, el backend sigue usando `KeycloakOidcClient` sin cambios en desarrollo local (`compose.yaml`), VPS (`compose.prod.yaml`) ni en `scripts/verify.sh`.
   - Cuando `OIDC_ISSUER_URL` está definido, el backend instancia `GenericOidcClient`, que obtiene `authorization_endpoint`, `token_endpoint`, `jwks_uri` y el opcional `end_session_endpoint` desde `/.well-known/openid-configuration`, con caché en memoria y validación *fail-closed* de `issuer` y HTTPS.
   - El cliente soporta PKCE `S256`, verificación estricta `RS256` contra JWKS (con reintento único por rotación de claves) y autenticación de cliente `client_secret_post` o `client_secret_basic`.
   - Si el proveedor no expone `end_session_endpoint`, `POST /auth/logout` revoca la sesión local y limpia la cookie devolviendo `logout_url: null`.
2. **Conservar arquitectura *same-origin* sin CORS en despliegues cloud:**
   - El borde estático (Vercel o equivalente) sirve el bundle del frontend y proxea `/api/*` y `/auth/*` hacia el backend FastAPI en el mismo origen público, preservando cookies `Secure`, `HttpOnly`, `SameSite=Lax`, la validación de `Origin` y cabeceras CSP/HSTS equivalentes a `infra/caddy/Caddyfile`.
3. **Unificar la conexión PostgreSQL con soporte TLS administrado:**
   - Todas las rutas de conexión a PostgreSQL (SQLAlchemy, Alembic, `/health` y guardia de migraciones) consumen `DATABASE_URL` normalizado mediante una función pura de dominio que traduce `sslmode` y descarta parámetros libpq incompatibles con `asyncpg` (como `channel_binding`).
4. **Imagen productiva multi-stage del backend (`infra/backend/Dockerfile`):**
   - Se introduce una imagen multi-stage con `context: .`, sin extras `[dev]`, usuario no-root y `content/` embebido de solo lectura, utilizada tanto por despliegues cloud (Render) como por `compose.prod.yaml`.

## Alternativas consideradas

- **Reemplazar Keycloak por completo:** rompería la reproducibilidad offline de `compose.yaml`, el tema literario propio de Keycloak y la verificación aislada en CI (`scripts/verify.sh stack`).
- **Desplegar frontend y backend en orígenes cruzados con CORS y `SameSite=None`:** ampliaría la superficie CSRF, sufriría bloqueos de cookies de terceros en Safari/Chrome y contradiría `docs/architecture/authentication.md` §21.
- **Desplegar solo en modo lectura sin autenticación:** degradaría la demostración interactiva de anotaciones, comentarios, *Ex Libris Studio* y moderación.

## Consecuencias

- La misma base de código se despliega tanto en VPS con Caddy + Keycloak como en nube administrada \$0 con Zitadel/Auth0 + Neon/Supabase + Upstash + Render + Vercel.
- No se requieren cambios en el esquema de base de datos (`users.keycloak_subject` almacena cualquier `sub` OIDC opaco) ni nuevas dependencias externas.
- Las pruebas de seguridad cubren explícitamente casos negativos de discovery (issuer distinto, downgrade HTTP, secrets placeholder y TLS en `DATABASE_URL`).
