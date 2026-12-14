# Plan — Spec 004: Contenido canónico del libro y API pública de lectura

Plan de `docs/specs/004-book-content/spec.md` (implementada). Sin cambios de esquema Alembic ni dependencias nuevas: usa `sqlalchemy[asyncio]`, `asyncpg`, `redis`, `fastapi` y `pydantic` ya instalados.

## Archivos afectados
```text
content/the-fall-of-the-house-of-usher/
  book.json                                   # R1: metadatos canónicos del libro (slug, título, autor, fuente, licencia)
  source.txt                                  # R1: texto UTF-8 original de Project Gutenberg #932 (offline)

backend/app/domain/book_content.py            # R2–R5: modelos puros, normalizador Gutenberg 1:1 UTF-16, SHA-256 y decide_ingestion_action
backend/app/application/book_ingestion.py     # R5–R6: caso de uso de ingesta idempotente y publicación explícita de nueva versión
backend/app/application/book_reading.py       # R7–R11: casos de uso de lectura pública sobre puertos de repositorio y caché
backend/app/infrastructure/database.py        # R5–R9: engine/session asyncpg/SQLAlchemy (import perezoso para tests offline)
backend/app/infrastructure/book_repository.py # R5–R10: consultas/escrituras transaccionales en PostgreSQL (sin exponer ORM)
backend/app/infrastructure/book_cache.py      # R11: caché read-through en Redis con TTL y degradación fail-open
backend/app/cli/ingest_books.py               # R6: CLI `python -m app.cli.ingest_books [--publish-new-version]`
backend/app/api/errors.py                     # R12: excepciones de aplicación/API y handlers globales 404/422/503/500
backend/app/api/books.py                      # R7–R12: router `/api/v1/books*`, esquemas Pydantic, ETag/304 y Cache-Control
backend/app/core/config.py                    # R1, R11: `content_dir` y `book_cache_ttl_seconds`
backend/app/core/startup.py                   # R6: paso de auto-ingesta tras migraciones (aborta con código 4 ante drift)
backend/app/main.py                           # R7–R12: montaje de `books_router` y handlers globales de error

compose.yaml                                  # R1, R6: bind-mount `:ro` `./content:/app/content:ro` en `backend`
.env.example                                  # R1, R11: valores por defecto documentados (`CONTENT_DIR`, `BOOK_CACHE_TTL_SECONDS`)
scripts/verify.sh                             # R1, R7–R9: montar `content` en `database`/`stack` y comprobar `/api/v1/books` en `stack`
AGENTS.md                                     # R1: quitar `(futura)` de `content/` en el árbol del repositorio

backend/tests/test_book_content_domain.py     # R2–R5: tests unitarios TDD del normalizador, versos, hashes y guard de ingesta
backend/tests/test_book_ingestion.py          # R5–R6: tests unitarios de aplicación/CLI con repositorio en memoria
backend/tests/test_books_api.py               # R7–R12: tests API offline (200, 304, 404, 422, 503, fail-open Redis, draft/archived)
backend/tests/test_startup.py                 # R6: ampliar cobertura de auto-ingesta (publish/skip/abort_drift)
backend/tests/integration/test_book_content.py# R5–R12: integración real PostgreSQL + Redis (ingesta, v2/archived, HTTP, fail-open)
```

No se tocan: `frontend/`, `backend/alembic/`, `infra/`, `.github/`.

## Decisiones clave (alternativa descartada entre corchetes)
1. **Normalización pura en dominio sobre el `.txt` real de Gutenberg `#932`** [JSON pre-curado manual]: garantiza trazabilidad y tests unitarios offline deterministas sobre la fuente real.
2. **Mapeo explícito SQLAlchemy Core → dataclasses de dominio → esquemas Pydantic** [serializar modelos ORM]: mantiene el dominio libre de SQLAlchemy y cumple `database.md` §27.
3. **Bind-mount `./content:/app/content:ro` en `compose.yaml` y reescritura en `scripts/verify.sh`** [cambiar build context de `backend` a raíz]: mantiene intacto el contexto de build y sigue exactamente el patrón de `infra/keycloak/realm-export.json`.
4. **Decisión de ingesta aislada en función pura `decide_ingestion_action`** [lógica imperativa en `startup.py`]: replica el patrón probado de `decideMigrationAction` y facilita TDD.
5. **Caché Redis *read-through* con claves por recurso + *fail-open* silencioso (log warning)** [fallar si Redis cae]: satisface `system.md` §6 y §18; cualquier publicación por CLI invalida las claves del libro.
6. **`ETag` fuerte entre comillas derivado de SHA-256 (`content_hash` en libro/capítulo; SHA-256 de hashes activos en catálogo)** [ETag sobre bytes serializados al vuelo]: estable, barato y alineado con el modelo inmutable.

## Estrategia de verificación
- Offline backend: `cd backend && ruff check . && pytest -q` (tests de dominio escritos primero en rojo → verde).
- Integración y stack completo (espejo CI): `./scripts/verify.sh all` (verifica backend, frontend, database con migraciones + tests integración de contenido, y stack aislado con `GET /api/v1/books/the-fall-of-the-house-of-usher/chapters/1`).
- Entorno local: `docker compose build backend && docker compose up -d --wait` + comprobación HTTP de los 3 endpoints y `304 Not Modified`.

## Checklist de bloques
1. [x] **Fuente canónica (`R1`):** incorporar `content/the-fall-of-the-house-of-usher/{source.txt,book.json}` con el texto íntegro de Project Gutenberg `#932` y verificar marcadores/epígrafe/estrofas reales.
2. [x] **Dominio puro — TDD (`R2–R5`):** escribir primero `test_book_content_domain.py` e implementar `app/domain/book_content.py` (normalización 1:1 UTF-16, segmentación, SHA-256, `decide_ingestion_action`).
3. [x] **Aplicación, repositorio PostgreSQL y CLI (`R5–R6`):** implementar `infrastructure/database.py`, `infrastructure/book_repository.py`, `application/book_ingestion.py` y `cli/ingest_books.py`, con tests en `test_book_ingestion.py`.
4. [x] **Arranque automático (`R6`):** integrar la auto-ingesta idempotente en `core/config.py` y `core/startup.py` (aborto ante drift) y ampliar `test_startup.py`.
5. [x] **API `/api/v1`, caché Redis y errores (`R7–R12`):** implementar `infrastructure/book_cache.py`, `application/book_reading.py`, `api/errors.py`, `api/books.py` y registro en `main.py`, cubiertos con `test_books_api.py` (incluidos tests negativos y *fail-open*).
6. [x] **Infraestructura de desarrollo e integración (`R1, R5–R12`):** actualizar `compose.yaml`, `.env.example`, `scripts/verify.sh` y `AGENTS.md`; añadir `tests/integration/test_book_content.py` y pasar `./scripts/verify.sh all` y `git diff` contra la spec.
