# Plan — Spec 003: Layout del repositorio (`compose.yaml` en raíz)

Plan de `docs/specs/003-project-layout/spec.md` (aprobada). La limpieza de OpenCode y la salida de `.agents/` del índice ya están resueltas antes de esta spec; este plan cubre únicamente el movimiento de Compose, `verify.sh`, documentación, ADR-0009 y verificación en runtime.

## Reglas de seguridad operativa
- **Prohibido** `docker compose down -v` (o borrado de volúmenes) sobre el proyecto de desarrollo `usher-library` (RF-9). Solo se permite `down -v` en el clon desechable y dentro del teardown aislado de `scripts/verify.sh`.
- Capturar línea base **antes de tocar nada** en `/tmp/usher-spec003/` (fuera del repo, RNF-3):
  - `git status --porcelain` → `/tmp/usher-spec003/status-before.txt`
  - `docker compose -f infra/docker-compose.yml config` redactado → `/tmp/usher-spec003/config-before.txt`
  - Marcador en tabla dedicada `spec003_layout_marker` en la BD de desarrollo.
- Redacción de secretos (idéntica antes y después):
  `sed -E 's/(POSTGRES_PASSWORD|KEYCLOAK_ADMIN_PASSWORD): .*/\1: REDACTED/; s#(//usher:)[^@]+@#\1REDACTED@#'`

## Archivos afectados
```text
compose.yaml                                  # RF-1, RF-3, RNF-1: git mv desde infra/docker-compose.yml; solo rutas relativas y cabecera
infra/.gitkeep                                # RF-3: retirar si existe; infra/ queda solo con keycloak/realm-export.json
scripts/verify.sh                             # RF-5: COMPOSE_FILE → compose.yaml; reescritura temporal a rutas absolutas ${REPO_ROOT}/...
.gitignore                                    # RF-4: retirar infra/.env; añadir 4 grafías override; actualizar comentario .verify-stack
AGENTS.md                                     # RF-10: comando Compose sin -f y árbol con compose.yaml en raíz
README.md                                     # RF-10: comandos sin -f e infra/ solo activos de contenedores
docs/architecture/infrastructure.md           # RF-7, RF-10: §10 reescrito (rutas absolutas); referencias de ruta; §12 lista ADR-0009
docs/decisions/ADR-0009-layout-repositorio.md # RF-7: ADR nuevo (compose.yaml en raíz y capa de agentes local)
```

No se tocan: `backend/`, `frontend/`, `.github/`, `docs/product/`, `docs/learnings.md`, `.env*`, `infra/keycloak/realm-export.json`, `.agents/` ni los registros fechados (specs 001, 002, 004 y ADRs 0001–0008).

## Decisiones clave (alternativa descartada entre corchetes)
1. **`git mv infra/docker-compose.yml compose.yaml`** [copia + borrado: pierde rename]. Cambios textuales estrictos (RNF-1): `../backend` → `./backend`, `../frontend` → `./frontend`, `./keycloak/realm-export.json` → `./infra/keycloak/realm-export.json` y comentarios de cabecera.
2. **Copia temporal de `verify.sh` reescribe a rutas absolutas** (`${REPO_ROOT}/backend`, `${REPO_ROOT}/frontend`, `${REPO_ROOT}/infra/keycloak/realm-export.json`) [relativas `../`: dependen de la profundidad de `.verify-stack/`]. Se mantiene el nombre `.verify-stack/docker-compose.yml`.
3. **Marcador de datos en tabla dedicada `spec003_layout_marker`** [fila en tabla de dominio: contamina datos de app].
4. **Clon desechable con `git clone . /tmp/usher-spec003-clone` tras commitear** [worktree: `git clone` reproduce exactamente lo que recibe un clon externo].
5. **`infra/.env` ausente en este árbol**: si aparece al ejecutar, se fusiona en `.env` con precedencia de `infra/.env` y se renombra a `infra/.env.migrated`. Si `.env` raíz causa un diff no vacío en `docker compose config`, parar y consultar al usuario.

## Estrategia de verificación
- Comandos del proyecto (`AGENTS.md`): `./scripts/verify.sh all` (cubre backend, frontend, database y stack) y `docker compose up -d --wait`.
- Búsqueda mecánica de ruta antigua (0 coincidencias):
  ```bash
  git grep -nE 'infra/docker-compose' -- . ':(exclude)docs/specs/001-foundation/**' ':(exclude)docs/specs/002-foundation-ci/**' ':(exclude)docs/specs/003-project-layout/**' ':(exclude)docs/specs/004-hygiene/**' ':(exclude)docs/decisions/**'
  ```
- Equivalencia de configuración: `diff /tmp/usher-spec003/config-before.txt /tmp/usher-spec003/config-after.txt` vacío.
- Conservación de datos: lectura del marcador tras `docker compose up -d --wait` (y limpieza de la tabla temporal tras confirmar).
- Clon limpio: `cp .env.example .env && docker compose up -d --wait` → 5 healthy; `down -v` solo en `/tmp/usher-spec003-clone`.

## Checklist de bloques
1. [x] **Línea base (RF-8, RF-9):** capturar `status-before.txt`, `config-before.txt` e insertar marcador `spec003_layout_marker` en la BD dev.
2. [x] **Movimiento de Compose y `.gitignore` (RF-1, RF-3, RF-4, RF-8):** `mv` a `compose.yaml`, ajustar rutas/cabecera, retirar `infra/.gitkeep`, actualizar `.gitignore` y verificar diff vacío en `config-after.txt`.
3. [x] **Adaptación de `scripts/verify.sh` (RF-5):** actualizar `COMPOSE_FILE` y reescritura de rutas absolutas; verificado dentro de `./scripts/verify.sh all`.
4. [x] **Documentación y ADR-0009 (RF-2, RF-7, RF-10):** actualizar `AGENTS.md`, `README.md`, `docs/architecture/infrastructure.md` (§10 y §12), crear `ADR-0009-layout-repositorio.md` y comprobar `git grep` a 0.
5. [x] **Limpieza de raíz y runtime completo (RF-6, RF-9, RF-11):** limpiar artefactos de raíz, levantar dev con `docker compose up -d --wait`, validar marcador en PostgreSQL y correr `./scripts/verify.sh all` (4/4 secciones en verde; incluyó ajuste autorizado `asyncio_default_fixture_loop_scope = "function"` en `backend/pyproject.toml`).
6. [x] **Cierre CI (RF-11):** tras commitear y publicar por el usuario, confirmados los 4 trabajos de CI en verde y cerrada `Estado: implementada` en `spec.md`.
