# AGENTS.md — Usher Library
Plataforma de lectura colaborativa centrada inicialmente en *The Fall of the House of Usher* de Edgar Allan Poe.
El libro es el centro de la experiencia; las interacciones sociales viven alrededor del texto, no como un feed independiente.

## Stack y estructura
Monolito modular: React + TypeScript + Vite (`frontend/`), Python + FastAPI (`backend/`), PostgreSQL, Redis, Keycloak (OIDC), Caddy, Docker, GitHub Actions.

```text
compose.yaml       orquestación Docker Compose de desarrollo
frontend/          aplicación React + TypeScript
backend/           API FastAPI, dominio y migraciones Alembic
infra/             activos de contenedores (Keycloak)
scripts/           verificación local (verify.sh)
content/           contenido fuente del libro
docs/
├── product/       visión y glosario
├── architecture/  arquitectura (leer solo el doc relevante a la tarea)
├── decisions/     ADRs
└── specs/         especificaciones SDD
```

## Principios e invariantes
- **Producto**: la lectura es prioritaria. No añadas feeds, likes, followers, recomendaciones, mensajería ni funciones no pedidas. Usa la terminología de `docs/product/glossary.md`.
- **Idioma**: código, identificadores, commits y textos visibles de la interfaz en inglés; specs y docs de trabajo (`AGENTS.md`, `docs/learnings.md`) en español.
- **Datos**: PostgreSQL es la única fuente de verdad; Redis solo guarda estado derivado o temporal. El contenido publicado del libro es inmutable. Cambios de esquema requieren migraciones Alembic.
- **Anotaciones**: apuntan siempre a `(BookVersion, Paragraph, start_offset, end_offset)` con offsets UTF-16 half-open `[start_offset, end_offset)`. Nunca almacenes posiciones DOM, página o píxeles como ubicación canónica.
- **Dominio desacoplado**: la lógica de dominio no depende de FastAPI, React, PostgreSQL, Redis ni Keycloak; debe ser testeable sin framework.
- **Seguridad y auth**: Keycloak autentica; el backend es la única autoridad de autorización (nunca confíes en roles, ownership ni ubicaciones enviadas por el frontend). Sesiones server-side con cookies `Secure` y `HttpOnly`; nunca tokens de larga duración en `localStorage`; nunca secretos en Git; nunca HTML arbitrario en contenido de usuarios.
- **Tests**: tests primero (rojo → verde) en lógica de dominio; cambios de seguridad añaden tests negativos. Ningún cambio se cierra con tests en rojo.

## Arquitectura (consulta bajo demanda)
Lee únicamente el archivo relevante cuando la tarea toque ese dominio; no cargues la carpeta entera:
- `docs/architecture/overview.md` · `system.md` · `database.md` · `authentication.md` · `security.md` · `infrastructure.md`

## Forma de trabajar (Planear → Ejecutar → Revisar)
- Haz únicamente lo especificado; cambios pequeños y enfocados; no reescribas partes funcionales sin necesidad.
- **Cambios pequeños, refactors o mantenimiento**: plan breve directo antes de editar, ejecutar y revisar con tests/diff (sin spec formal).
- **Features de producto o cambios en los límites de abajo**: usa la skill `sdd` (spec ligera y plan en `docs/specs/`).
- Si descubres un conflicto arquitectónico o falta una decisión: para y pregunta, no lo resuelvas en silencio.
- Nunca leas ni busques con grep en `dist/`, `node_modules/`, `*.lock`, `pnpm-lock.yaml`, `package-lock.json`, `*.min.js`. Para dependencias usa `pnpm list <paquete>`.
- Aprendizajes técnicos nuevos y vigentes: una línea en `docs/learnings.md`.
- Comentarios y docstrings en código/config: en inglés, explicando el *porqué* vigente; sin referencias de proceso (`RF-n`, `spec 00X`, `plan §`, `T5`) ni narración histórica.

## Límites (requieren confirmación y ADR si aplica)
Nueva dependencia importante · nuevo servicio de infraestructura · cambio de modelo de datos · cambio de autenticación o roles/permisos · cambio del modelo de anotaciones · nueva superficie pública de API · nueva funcionalidad de seguridad.

## Verificación
- Backend: `cd backend && ruff check . && pytest -q`
- Frontend: `cd frontend && pnpm run lint && pnpm run typecheck && node --test && pnpm run build`
- Compose: `docker compose up -d --wait`
- Completa (espejo de CI): `./scripts/verify.sh`
