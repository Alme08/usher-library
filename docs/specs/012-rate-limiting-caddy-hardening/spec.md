# Spec 012 — Rate limiting en Redis, Caddy y hardening HTTP
Estado: implementada

## Objetivo
Cerrar el alcance inicial de producción y seguridad de Usher Library protegiendo los endpoints sensibles contra abuso mediante **rate limiting en Redis (*fail-closed*)**, añadiendo **cabeceras de seguridad HTTP y correlación de peticiones (`X-Request-ID` + logs estructurados)**, e incorporando la **topología productiva detrás de Caddy** (`compose.prod.yaml`, `Caddyfile` validado, build estático multi-stage del frontend y `ADR-0011`) sin alterar el entorno ágil de desarrollo local (`compose.yaml`).

## Requisitos verificables
- **R1 (Rate limiting configurable respaldado por Redis — *fail-closed*):**
  - El backend aplica límites de tasa con ventana fija/deslizante atómica en Redis sobre los endpoints sensibles a abuso, con umbrales configurables por entorno (no hardcodeados en la lógica de dominio):
    - Autenticación (`GET /auth/login`, `GET /auth/callback`): **20 req / 60s** por IP de cliente.
    - Creación de anotaciones (`POST /api/v1/annotations`): **30 req / 60s** por `user_id` autenticado.
    - Creación de comentarios (`POST /api/v1/annotations/{id}/comments`): **20 req / 60s** por `user_id` autenticado.
    - Mutación de perfil (`PATCH /api/v1/users/me`): **10 req / 60s** por `user_id` autenticado.
    - Mutaciones administrativas (`PATCH`/`DELETE` en `/api/v1/admin/*`): **60 req / 60s** por `user_id` autenticado.
  - Al exceder el límite se responde `429 Too Many Requests` con el sobre estándar (`{"error": {"code": "rate_limit_exceeded", "message": ...}}`) y cabecera `Retry-After` (segundos enteros ≥ 1).
  - Si Redis falla o excede timeout al evaluar el límite, el control **falla cerrado (`503 service_unavailable`)**, sin afectar las lecturas públicas (libros, capítulos, estilos, anotaciones, comentarios) que permanecen sin rate limit bloqueante y *fail-open*.
- **R2 (Resolución segura de IP de cliente detrás de proxy):**
  - Por defecto (`trust_proxy_headers=false`, entorno local), la IP de cliente proviene exclusivamente del peer TCP (`request.client.host`), impidiendo que un cliente directo falsifique `X-Forwarded-For` para evadir el límite de autenticación.
  - Detrás de Caddy en producción (`trust_proxy_headers=true`), el backend resuelve la IP real del cliente desde la cabecera reenviada por el proxy confiable.
- **R3 (Cabeceras de seguridad HTTP y observabilidad con `X-Request-ID`):**
  - Toda respuesta HTTP de FastAPI incluye un `X-Request-ID` (propagando uno válido si viene del proxy/cliente o generando uno nuevo, rechazando caracteres de control/inyección de cabeceras) y cabeceras base de seguridad: `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: strict-origin-when-cross-origin` y `Permissions-Policy` restrictiva.
  - El middleware registra una línea de log estructurada por petición con `request_id`, `method`, `path`, `status` y `duration_ms`, sin registrar jamás cookies, tokens, contraseñas, secretos ni cuerpos de petición.
- **R4 (Topología productiva con Caddy y build estático multi-stage del frontend):**
  - Se documenta la decisión en `docs/decisions/ADR-0011-caddy-production-edge.md`.
  - `frontend/Dockerfile` añade un stage productivo multi-stage que compila el bundle estático (`pnpm run build` → `dist/`) sin herramientas de desarrollo ni `devServer`, manteniendo intacto el stage `frontend-dev` usado por `compose.yaml`.
  - Se incorpora `infra/caddy/Caddyfile` y `compose.prod.yaml` (manteniendo `compose.yaml` de desarrollo intacto):
    - Caddy es el único servicio con puertos publicados (`80`/`443`), configurable mediante `SITE_ADDRESS` (TLS automático en dominios públicos) y opcionalmente `KEYCLOAK_SITE_ADDRESS`.
    - Sirve el bundle estático del frontend con fallback SPA a `index.html`, hace reverse proxy de `/api/*` y `/auth/*` hacia `backend:8000`, y aplica cabeceras de borde completas: `Strict-Transport-Security`, `Content-Security-Policy` restrictiva (`default-src 'self'`, fuentes e imágenes locales, sin CDNs externos, `frame-ancestors 'none'`), `X-Content-Type-Options: nosniff`, `Referrer-Policy`, `Permissions-Policy` y `X-Frame-Options: DENY`.
    - PostgreSQL, Redis, Backend y Keycloak permanecen en red privada sin puertos publicados en el host; las variables productivas se documentan con placeholders en `.env.example` (nunca secretos reales en Git).
- **R5 (Validación automatizada de hardening y configuración Caddy):**
  - El entorno de verificación (`scripts/verify.sh`) valida también la sintaxis del `Caddyfile` (y la integridad del stage productivo del frontend / `compose.prod.yaml`), además de la suite de tests de rate limiting, cabeceras y `X-Request-ID`.

## Casos límite y reglas de error
- **Exceso de peticiones:** al superar `limit` en la ventana → `429` (`rate_limit_exceeded`) con cabecera `Retry-After` ≥ 1.
- **Fallo de Redis en rate limit:** timeout o desconexión → `503` (`service_unavailable`, *fail-closed*).
- **Spoofing de `X-Forwarded-For`:** con `trust_proxy_headers=false`, enviar `X-Forwarded-For` distintos desde la misma conexión no evita alcanzar el `429`.
- **Inyección en `X-Request-ID`:** una cabecera entrante con saltos de línea, espacios, caracteres no permitidos o > 128 caracteres se descarta y se reemplaza por un identificador nuevo generado en servidor.
- **Errores no controlados / 4xx / 5xx:** siguen incluyendo `X-Request-ID` y cabeceras base de seguridad sin filtrar stack traces ni secretos.

## Fuera de alcance
- Despliegue automatizado (CD) a un proveedor cloud específico, registro de imágenes o aprovisionamiento de servidor real.
- CAPTCHA, WAF externo o bloqueo permanente de IPs.
- Nuevo job de escaneo de terceros (`Trivy` / `pip-audit`) en `.github/workflows/ci.yml`.
- Migraciones Alembic o nuevas dependencias Python/Node.

## Criterios de finalización
- [x] `docs/decisions/ADR-0011-caddy-production-edge.md` redactado y coherente con `docs/architecture/infrastructure.md` y `security.md`.
- [x] Tests unitarios offline (TDD en dominio puro) cubren políticas de rate limit, extracción segura de IP de cliente y sanitización de `X-Request-ID`.
- [x] Tests de API y negativos de seguridad cubren `429` + `Retry-After` en auth, anotaciones, comentarios, perfil y admin, rechazo de spoofing de `X-Forwarded-For`, *fail-closed* (`503`) si Redis cae, cabeceras de seguridad HTTP y propagación/sanitización de `X-Request-ID`.
- [x] Tests de integración contra Redis real validan contador atómico con TTL, disparo exacto de `429` + `Retry-After` y limpieza de claves.
- [x] Validación de `infra/caddy/Caddyfile` (`caddy validate`), `docker compose -f compose.prod.yaml config`, build del stage productivo del frontend y `./scripts/verify.sh all` en verde (4/4 secciones).
