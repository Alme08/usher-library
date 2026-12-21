# Spec 006 — Autenticación OIDC (Keycloak), sesiones server-side y autorización base
Estado: implementada

## Objetivo
Integrar el flujo de autenticación delegada en Keycloak mediante OpenID Connect mediado por el backend, crear sesiones *server-side* en Redis con cookies opacas (`HttpOnly`, `Secure`, `SameSite=Lax`), aprovisionar `Application User` en PostgreSQL y establecer los límites de autorización (`READER`/`ADMIN`, estado `active`/`suspended`) y protección CSRF que usarán todas las specs protegidas posteriores (perfiles, anotaciones, comentarios y moderación).

La lectura pública del libro permanece completamente abierta sin autenticación. En el frontend se añaden únicamente controles discretos de acceso (*Sign in*, lector activo y *Sign out*).

## Requisitos verificables
- **R1 (Inicio de login OIDC `GET /auth/login`):** Endpoint público que genera `state`, `nonce` y par PKCE (`S256`) criptográficamente aleatorios, almacena la transacción temporal en Redis con TTL corto y un solo uso, valida un parámetro opcional `return_to` estrictamente relativo (prohibiendo *open redirects*) y redirige (`302`) al endpoint de autorización de Keycloak con `redirect_uri` exacta.
- **R2 (Callback OIDC `GET /auth/callback` y validación estricta):**
  - Consume de forma atómica y de un solo uso el `state` almacenado en Redis (rechaza `state` ausente, inválido, expirado o reutilizado).
  - Intercambia el `code` contra Keycloak por canal interno (`backend → keycloak`) usando `client_secret` confidencial y `code_verifier` PKCE.
  - Verifica criptográficamente el ID token con la clave pública JWKS de Keycloak (`RS256`), comprobando firma, `iss`, `aud`/`azp`, `exp`, `iat` y coincidencia exacta de `nonce`.
  - Rechaza cualquier fallo en modo *fail-closed* sin crear sesión ni filtrar tokens, códigos o secretos.
- **R3 (Aprovisionamiento seguro de `Application User`):**
  - Resuelve al usuario en PostgreSQL mediante `users.keycloak_subject` (= OIDC `sub`).
  - Si no existe, lo crea de forma segura frente a concurrencia y colisiones de `username`, asignando siempre `role = 'READER'` y `status = 'active'` (nunca `ADMIN` automáticamente).
  - Si el usuario existe en estado `suspended`, rechaza el login (*fail-closed*) sin emitir cookie de sesión.
- **R4 (Sesiones *server-side* en Redis, rotación y revocación):**
  - Al autenticarse, rota/invalida cualquier sesión previa enviada por el navegador (prevención de *session fixation*) y emite un identificador de sesión opaco, aleatorio y no correlacionado con `users.id`.
  - La sesión guarda `session_id`, `user_id`, `csrf_token`, `created_at`, `expires_at` y vencimiento absoluto, con valores configurables por defecto de **30 min inactivo / 7 días absoluto**.
  - Mantiene índice por usuario en Redis para revocar todas las sesiones activas de un usuario ante suspensión, cambio de rol o incidente.
  - Emite cookie `HttpOnly`, `Secure`, `SameSite=Lax`, `Path=/`.
- **R5 (Consulta de identidad `GET /auth/me`):**
  - Con sesión válida y usuario `active`, responde `200` (con `Cache-Control: no-store`) devolviendo únicamente `{id, username, display_name, role, status, csrf_token}`.
  - Nunca expone `keycloak_subject`, tokens OIDC, `session_id` ni metadatos privados del proveedor.
  - Sin cookie o con sesión inválida/expirada/revocada responde `401` (`unauthenticated`); si el usuario pasó a `suspended`, revoca la sesión y responde `403` (`account_suspended`).
- **R6 (Cierre de sesión `POST /auth/logout`):**
  - Exige protección CSRF válida (R8), elimina la sesión en Redis, limpia la cookie en el navegador y devuelve la URL opcional de cierre SSO de Keycloak si está disponible.
  - El cierre de sesión en la aplicación debe completarse aunque el proveedor Keycloak no responda.
- **R7 (Abstracción de autorización reutilizable en backend):**
  - El backend expone dependencias reutilizables para resolver `AuthenticatedUser(id, username, display_name, role, status)` en rutas protegidas, exigir usuario activo (`READER` o `ADMIN`) y exigir rol `ADMIN` (`403 forbidden` para `READER`, `401` para anónimo).
  - La autorización y el rol se resuelven siempre desde PostgreSQL en el servidor, ignorando cualquier rol o identidad enviados por el cliente.
- **R8 (Protección CSRF en métodos mutadores autenticados):**
  - Toda petición mutadora (`POST`/`PUT`/`PATCH`/`DELETE`) protegida por cookie de sesión exige validación de `Origin` (o `Referer` si `Origin` no está presente) contra el origen configurado de la aplicación **y** cabecera `X-CSRF-Token` coincidente en tiempo constante con el `csrf_token` de la sesión activa.
  - Cualquier fallo CSRF responde `403` (`csrf_failed`) sin modificar estado.
- **R9 (Degradación *fail-closed* de infraestructura y auditoría):**
  - Si Keycloak no está disponible, `GET /auth/login` / `GET /auth/callback` fallan de forma controlada (`503 service_unavailable`) sin fabricar identidad.
  - Si Redis o PostgreSQL no están disponibles, los endpoints autenticados fallan cerrados (`503 service_unavailable`) mientras la lectura pública del libro continúa operativa.
  - Los eventos `auth.login_success`, `auth.login_failure`, `auth.logout` y `auth.session_revoked` se registran de forma estructurada (y *append-only* en `audit_events` cuando PostgreSQL está disponible) sin escribir jamás contraseñas, códigos, tokens, cookies ni secretos.
- **R10 (Entorno local reproducible con Keycloak):**
  - Keycloak queda accesible en el entorno de desarrollo para el flujo del navegador, con `redirect_uri` exactas para el frontend proxeado (`/auth/callback`) y auto-registro habilitado en el realm de desarrollo (sin contraseñas fijas en Git).
  - El servidor de desarrollo frontend proxea `/auth` hacia el backend igual que `/api` para mantener el modelo *same-origin*.
- **R11 (Controles discretos de sesión en frontend):**
  - En la portada (`/`) y en las barras superiores del lector (*Book Mode* y *Scroll Mode*) se muestra un control sobrio *Sign in* cuando el lector es anónimo, o el `display_name` del lector junto a *Sign out* cuando tiene sesión activa.
  - La lectura pública funciona exactamente igual para lectores anónimos y nunca guarda tokens ni sesiones en `localStorage` ni `sessionStorage`.
  - Al pulsar *Sign in* desde `/books/{slug}`, tras completar el login vuelve al mismo libro.
- **R12 (ADR de dependencia y límites):** Se documenta en un ADR la incorporación de `PyJWT[crypto]` y la promoción de `httpx` a dependencia de runtime del backend para validación OIDC/JWKS.

## Casos límite y reglas de error
- **Callback manipulado o repetido:** `state` desconocido/reutilizado, `nonce` distinto, `code` inválido, firma JWT inválida, `iss` o `aud` incorrectos o token expirado → `401` (`authentication_failed`), sin emitir cookie ni crear usuario.
- **Intento de *open redirect* en `return_to`:** valores como `https://evil.test`, `//evil.test`, `/\evil.test` o caracteres de control se descartan y redirigen a `/`.
- **Colisión de `username` al aprovisionar:** si dos cuentas de Keycloak producen el mismo `username` base, el segundo usuario recibe automáticamente un sufijo único sin fallar el login.
- **Usuario suspendido con sesión previa:** al suspenderse en PostgreSQL, la siguiente petición con su cookie revoca la sesión en Redis y responde `403` (`account_suspended`).
- **Prevención de *session fixation*:** si el navegador trae una cookie de sesión previa al completar `/auth/callback`, la sesión anterior queda invalidada en Redis y se entrega un nuevo `session_id`.
- **Petición mutadora sin CSRF o con `Origin` externo:** `POST /auth/logout` sin `X-CSRF-Token`, con token erróneo o con `Origin: https://evil.test` responde `403` (`csrf_failed`) y mantiene intacta la sesión.
- **Caída de Redis en `/auth/me`:** responde `503` (`service_unavailable`, *fail-closed*), nunca `200` ni usuario por defecto; `/api/v1/books*` sigue devolviendo `200`.

## Fuera de alcance
- Página de perfil del lector, edición de `username`/`display_name` y seed/selección de `handwriting_fonts`, `ink_styles`, `paper_textures` (Spec 007).
- Anotaciones, comentarios, respuestas y moderación administrativa (Specs 008–011).
- Endpoints de gestión de contraseñas, recuperación de cuenta o MFA propios (son responsabilidad de Keycloak).
- Rate limiting global en Redis y cabeceras HTTPS/HSTS de Caddy en producción (Spec 012).
- Cambios en el esquema de base de datos (nuevas migraciones Alembic).

## Criterios de finalización
- [x] Tests unitarios offline (escritos primero en dominio de auth) cubren PKCE (`S256`), sanitización de `return_to` (anti *open redirect*), derivación de `username`, política de sesiones (idle/absoluto/rotación), validación CSRF y autorización `READER`/`ADMIN`/`suspended`.
- [x] Tests de API y seguridad negativos validan todos los escenarios de `authentication.md` §29 y `security.md` §31: `state`/`nonce`/`PKCE`/`code`/`iss`/`aud`/firma inválidos, sesión expirada/revocada, *session fixation*, usuario suspendido, CSRF inválido, `Origin` externo, *fail-closed* con Redis/Keycloak/PostgreSQL caídos, y ausencia de tokens/`keycloak_subject` en `/auth/me` y logs.
- [x] Tests de integración contra PostgreSQL y Redis reales validan aprovisionamiento idempotente de usuarios, resolución de colisiones de `username`, registro en `audit_events`, ciclo de sesión en Redis y revocación masiva por usuario.
- [x] Tests de frontend con `node --test` cubren el cliente `/auth/me` y `POST /auth/logout` (envío de `X-CSRF-Token`, degradación anónima en `401`, sin uso de `localStorage`).
- [x] Flujo real verificado en `docker compose up -d --wait`: `Sign in` desde `http://localhost:5173/` → registro/login en Keycloak (`localhost:8080`) → vuelta autenticada con cookie `HttpOnly` → `/auth/me` devuelve usuario `READER` → `Sign out` revoca sesión.
- [x] `ADR-0010` documentado y `./scripts/verify.sh all` en verde (4/4 secciones).
