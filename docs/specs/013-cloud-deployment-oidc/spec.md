# Spec 013 — Despliegue cloud con OIDC estándar y servicios administrados
Estado: implementada

## Objetivo
Permitir desplegar **Usher Library** en infraestructura cloud gratuita o administrada (frontend estático en borde + backend FastAPI en contenedor + PostgreSQL administrado con TLS + Redis administrado con TLS + proveedor OIDC estándar administrado) **sin requerir un VPS de 4 GB para autoalojar Keycloak**, manteniendo intactos el entorno local de desarrollo (`compose.yaml`), la topología VPS con Caddy (`compose.prod.yaml`) y toda la arquitectura de seguridad (sesiones opacas server-side, PKCE S256, CSRF *same-origin*, RBAC en PostgreSQL y *fail-closed* en producción).

## Requisitos verificables
- **R1 (Proveedor OIDC estándar mediante Discovery sin romper Keycloak):**
  - El backend soporta dos modos excluyentes y explícitos según configuración de entorno:
    - **Modo Keycloak (por defecto):** cuando no se configura un emisor OIDC genérico, conserva exactamente el comportamiento actual contra Keycloak local o VPS.
    - **Modo OIDC estándar (Discovery):** cuando se configura un emisor OIDC genérico (`issuer URL` + `client_id` + `client_secret`), el backend descubre `authorization_endpoint`, `token_endpoint`, `jwks_uri` y el `end_session_endpoint` opcional desde `/.well-known/openid-configuration`, cacheando el documento de discovery y el JWKS con TTL configurable y refresco ante rotación de claves.
  - La verificación criptográfica del `id_token` mantiene exactamente las mismas garantías: exclusivamente `RS256`, firma verificada contra JWKS, `iss` exacto coincidente con el emisor descubierto y validado contra el configurado, `aud` / `azp`, `exp`, `iat` y `nonce` en tiempo constante.
  - El intercambio de código soporta autenticación confidencial `client_secret_post` (por defecto) y `client_secret_basic` (configurable) junto con PKCE `S256`.
  - Si el proveedor no expone `end_session_endpoint`, el cierre de sesión local (`POST /auth/logout`) revoca la sesión en Redis, limpia la cookie y responde `logout_url: null` sin fallar.
- **R2 (Validación de seguridad fail-closed en discovery y arranque productivo):**
  - En modo OIDC estándar sobre HTTPS, el cliente rechaza (*fail-closed*) cualquier documento de discovery cuyo `issuer` no coincida con el configurado (tolerando solo una barra final opcional al comparar con la entrada, pero exigiendo el `issuer` exacto del documento al verificar el JWT) o cuyos endpoints descubiertos degraden a `http://`.
  - El guardia de seguridad de arranque en producción sigue exigiendo `SESSION_COOKIE_SECURE=true` y rechazando credenciales vacías o placeholders en la URL de base de datos y en el secreto OIDC activo (OIDC genérico cuando está habilitado, o Keycloak en modo por defecto), sin exigir variables exclusivas de Docker Compose (`POSTGRES_PASSWORD`, `KEYCLOAK_CLIENT_SECRET`) cuando se opera en modo cloud administrado.
- **R3 (Conectividad PostgreSQL administrada con TLS desde una única fuente de verdad):**
  - El motor async de la aplicación, las migraciones Alembic, el probe de salud (`/health`) y el guardia de migraciones al arranque utilizan la URL de base de datos como única fuente de verdad.
  - Las URLs estándar de proveedores administrados (`postgres://`, `postgresql://`, `postgresql+asyncpg://`) con parámetros `sslmode` (`require`, `verify-ca`, `verify-full`, `prefer`, `disable`) o parámetros libpq no reconocidos por el driver async (`channel_binding`) se normalizan de forma segura traduciendo el modo TLS al driver sin fallar al conectar ni degradar el cifrado solicitado.
- **R4 (Imagen productiva autocontenida del backend y puerto dinámico de plataforma):**
  - Existe una imagen productiva multi-stage del backend sin dependencias de desarrollo (`pytest`, `ruff`, compiladores en runtime), ejecutada como usuario no-root y con el contenido canónico del libro (`content/`) empaquetado de solo lectura para plataformas cloud sin bind mounts.
  - El backend acepta el puerto inyectado por la plataforma (`PORT`) como respaldo cuando no se especifica el puerto explícito de la aplicación.
  - La topología `compose.prod.yaml` reutiliza esa imagen productiva multi-stage en lugar de la imagen de desarrollo.
- **R5 (Borde same-origin para despliegue cloud y runbook operativo):**
  - Se documenta y provee la configuración de borde para servir el SPA estático y proxiar `/api/*` y `/auth/*` al backend manteniendo arquitectura *same-origin* (cookies `SameSite=Lax`, validación `Origin` y cabeceras de seguridad CSP/HSTS equivalentes a Caddy).
  - Se actualiza la documentación de despliegue y se registra la decisión arquitectónica en un ADR.

## Casos límite y reglas de error
- **Discovery inalcanzable, JSON inválido o campos obligatorios ausentes:** el inicio de login o callback falla cerrado (`503` de infraestructura) sin crear sesión.
- **Issuer mismatch o downgrade HTTP en discovery HTTPS:** se rechaza de inmediato como error de infraestructura/configuración (*fail-closed*).
- **Rotación de claves JWKS del IdP:** si falla la verificación del `id_token` con el JWKS en caché, se reintenta una sola vez forzando refresco de JWKS antes de rechazar con `401`.
- **URL de Postgres con `sslmode=require&channel_binding=require`:** se preserva el requisito TLS (`require`) y se omiten parámetros incompatibles con `asyncpg` en lugar de abortar con `TypeError`.
- **Arranque productivo con secreto OIDC genérico placeholder o `OIDC_ISSUER_URL` en `http://`:** aborta el arranque con código distinto de cero antes de servir tráfico.
- **Modo Keycloak local y `scripts/verify.sh`:** sin `OIDC_ISSUER_URL` definido, ninguna ruta de desarrollo ni de CI cambia su comportamiento.

## Fuera de alcance
- Reemplazar o eliminar Keycloak del entorno de desarrollo local (`compose.yaml`) ni de la topología VPS (`compose.prod.yaml`).
- Habilitar CORS cross-origin o cookies `SameSite=None` entre frontend y backend.
- Migraciones de esquema en PostgreSQL (`users.keycloak_subject` ya almacena cualquier `sub` opaco de OIDC).
- Nuevas features de producto (más libros, cambios visuales en el lector o IA).
- Provisión automatizada con Terraform/IaC o pipeline CD automático.

## Criterios de finalización
- [x] `ADR-0012` redactado y alineado con `docs/architecture/authentication.md` e `infrastructure.md`.
- [x] Tests unitarios TDD cubren normalización de URL/TLS de PostgreSQL, guardia de arranque en modo OIDC genérico (incluidos casos negativos) y `GenericOidcClient` (discovery, caché, `client_secret_post`/`basic`, issuer mismatch, downgrade HTTP, logout opcional, rotación JWKS).
- [x] Imagen productiva multi-stage del backend construye limpia con `content/` embebido y `compose.prod.yaml` valida correctamente.
- [x] Configuración de borde cloud (`vercel.json.example`) y runbook en `docs/deployment.md` documentan paso a paso el despliegue a \$0, carga de `seed-demo` y promoción de `ADMIN`.
- [x] `./scripts/verify.sh all` (o backend + frontend + database + stack) termina en verde sin regresiones.
