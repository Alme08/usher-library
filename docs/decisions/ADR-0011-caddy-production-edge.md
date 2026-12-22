# ADR-0011 — Caddy como reverse proxy y borde TLS productivo

- Estado: aceptado (2026-12-22).
- Spec: `docs/specs/012-rate-limiting-caddy-hardening/spec.md`.

## Contexto

`docs/architecture/overview.md` (§16, §20) y `docs/architecture/infrastructure.md` (§6) prevén un reverse proxy **Caddy** como único punto de entrada expuesto a Internet en producción, mientras que el entorno de desarrollo (`compose.yaml`) publica directamente Vite y FastAPI para mantener iteración rápida.

Hasta la Spec 011, el repositorio no incluía la configuración de Caddy, el build estático productivo del frontend ni la composición productiva (`compose.prod.yaml`). Al incorporar un servicio de infraestructura de borde y controles de seguridad HTTP (TLS automático, CSP restrictiva, HSTS y confianza controlada en cabeceras `X-Forwarded-For`), se formaliza la decisión en este ADR.

## Decisión

1. **Separar desarrollo y producción:** `compose.yaml` permanece intacto para desarrollo local con Vite HMR y puertos directos. La topología productiva vive en `compose.prod.yaml` con Caddy (`caddy:2-alpine`) como único servicio con puertos publicados (`80`/`443`).
2. **Servir el frontend como bundle estático desde Caddy:** `frontend/Dockerfile` mantiene `frontend-dev` como stage por defecto y añade un stage multi-stage (`frontend-build`) cuyo `dist/` se empaqueta en la imagen de borde productivo (`infra/caddy/Dockerfile`), eliminando el runtime Node en producción.
3. **Política de cabeceras y enrutado *same-origin* en `infra/caddy/Caddyfile`:**
   - Sirve la SPA estática con fallback a `index.html`.
   - Proxea `/api/*` y `/auth/*` hacia `backend:8000` en la red privada `usher_net`, manteniendo cookies `Secure`, `HttpOnly`, `SameSite=Lax` bajo el mismo origen sin abrir CORS.
   - Permite exponer Keycloak opcionalmente bajo `KEYCLOAK_SITE_ADDRESS` (sin publicar el puerto 8080 directamente).
   - Aplica cabeceras de borde: `Strict-Transport-Security`, `Content-Security-Policy` restrictiva (`default-src 'self'`, fuentes e imágenes locales, `frame-ancestors 'none'`), `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy` y `Permissions-Policy`.
4. **Confianza explícita en cabeceras de proxy:** el backend desactiva por defecto la lectura de `X-Forwarded-For` (`TRUST_PROXY_HEADERS=false`) para impedir spoofing en conexiones directas, y solo la habilita (`TRUST_PROXY_HEADERS=true`) en `compose.prod.yaml` detrás de Caddy.

## Alternativas consideradas

- **Nginx + Certbot:** sólido en escenarios de muy alta concurrencia, pero requiere gestión separada de certificados TLS (Certbot/cron/recargas), mayor configuración manual de cabeceras proxy y más superficie operativa para un monolito modular en Docker Compose.
- **Integrar Caddy también en `compose.yaml` de desarrollo:** añade complejidad de certificados locales y ralentiza el ciclo de desarrollo con Vite HMR sin aporte real frente al proxy integrado de Vite.
- **Servir el frontend en producción con Node/Vite:** innecesario y amplía la superficie de ataque en runtime frente a servir archivos estáticos inmutables desde Caddy.

## Consecuencias

- PostgreSQL, Redis, FastAPI y Keycloak quedan aislados en red privada en producción.
- La validez de `infra/caddy/Caddyfile` y `compose.prod.yaml` se comprueba de forma automatizada dentro de `scripts/verify.sh`.
- En despliegues reales basta definir `SITE_ADDRESS`, `APP_ORIGIN` y las credenciales en el entorno del host para obtener HTTPS automático con Let's Encrypt.
