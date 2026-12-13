# Spec 003 — Layout del repositorio: `compose.yaml` en la raíz y limpieza de raíz
Estado: aprobada

## Contexto y objetivo
Las specs 001 (foundation) y 002 (verificación automática y documentación) están cerradas con CI en verde. Además, la migración a Antigravity ya retiró los archivos heredados de OpenCode y dejó `.agents/` fuera del control de versiones (local en disco), manteniendo únicamente `AGENTS.md` versionado de la capa de agentes.

Quedan pendientes el layout convencional de Compose y la limpieza de la raíz:
- Mover el archivo de orquestación de `infra/docker-compose.yml` a `compose.yaml` en la raíz (convención estándar de Compose, sin `-f` y con soporte natural para `compose.override.yaml`).
- Gobernar explícitamente el cambio de directorio de proyecto de Compose (que pasa de leer `infra/.env` a leer `.env` en la raíz) sin alterar ningún valor efectivo ni perder datos del volumen `usher_postgres_data`.
- Dejar `infra/` solo con activos de contenedores (`keycloak/realm-export.json`), actualizar `scripts/verify.sh`, `.gitignore` y la documentación vigente (`AGENTS.md`, `README.md`, `docs/architecture/infrastructure.md`), limpiar artefactos residuales de la raíz y registrar `ADR-0009`.

El objetivo es dejar el layout convencional y limpio con **cero cambios de comportamiento** del producto y del entorno, verificado en runtime local y CI. La higiene de comentarios, licencia MIT, índices y guía de migraciones sigue fuera de alcance (es la spec 004).

## Definiciones
- **Ruta antigua**: `infra/docker-compose.yml` (y su prefijo `infra/docker-compose`).
- **Registros fechados**: `docs/specs/001-foundation/**`, `docs/specs/002-foundation-ci/**`, `docs/decisions/**` y el borrador `docs/specs/004-hygiene/**`.
- **Ámbito vigente**: todo archivo versionado excepto los registros fechados y `docs/specs/003-project-layout/**`.
- **Ruido de raíz**: directorios de artefactos en la raíz del árbol de trabajo (`__pycache__/`, `.pytest_cache/`, `.ruff_cache/`, `.verify-stack/`, `foo.egg-info/`).

## Requisitos verificables
- **RF-1 (`compose.yaml` en raíz):** El archivo de orquestación vive en la raíz como `compose.yaml`. Desde un clon limpio (`cp .env.example .env && docker compose up -d --wait`, sin `-f`), los cinco servicios alcanzan estado healthy.
- **RF-2 (cero referencias antiguas):** El ámbito vigente queda libre de referencias a `infra/docker-compose`, comprobable con búsqueda mecánica excluyendo solo registros fechados y esta spec.
- **RF-3 (`infra/` limpia):** `infra/` conserva únicamente los activos de contenedores (`keycloak/realm-export.json`), referenciados desde `compose.yaml` con su nueva ruta relativa, y sin marcadores vacíos innecesarios (`infra/.gitkeep`).
- **RF-4 (`.gitignore` coherente):** Se retira `infra/.env`, se añaden las cuatro grafías de override (`compose.override.yaml`, `compose.override.yml`, `docker-compose.override.yaml`, `docker-compose.override.yml`), se mantiene `.agents/` ignorado y se actualiza el comentario de `.verify-stack/`.
- **RF-5 (`scripts/verify.sh`):** Se adapta la ruta del compose a `compose.yaml` y la generación de la copia temporal para reescribir contextos de build y el montaje del realm a rutas absolutas (`${REPO_ROOT}/backend`, `${REPO_ROOT}/frontend`, `${REPO_ROOT}/infra/keycloak/realm-export.json`). Se conservan intactas las propiedades congeladas por la spec 002 (proyecto `usher-verify`, puertos 18000/15173, teardown aislado). No se autoriza ningún otro cambio en `verify.sh`.
- **RF-6 (limpieza de raíz):** Se eliminan los directorios de ruido de raíz existentes (`__pycache__/`, `.pytest_cache/`, `.ruff_cache/`, `.verify-stack/`, `foo.egg-info/`). No se añade puerta automática anti-artefactos; basta la limpieza y no introducir entradas nuevas inesperadas en `git status --porcelain`.
- **RF-7 (`ADR-0009`):** Se añade `docs/decisions/ADR-0009-layout-repositorio.md` registrando (a) `compose.yaml` en raíz vs. `-f infra/docker-compose.yml` y (b) versionar solo `AGENTS.md` de la capa de agentes manteniendo `.agents/` local para Antigravity. Se lista en `docs/architecture/infrastructure.md` §12.
- **RF-8 (equivalencia de `.env` y configuración):** Si existe `infra/.env`, sus valores se fusionan en el `.env` de la raíz con precedencia de `infra/.env` y se renombra a `infra/.env.migrated`. El diff entre `docker compose -f infra/docker-compose.yml config` (antes) y `docker compose config` (después), con secretos redactados, debe quedar vacío.
- **RF-9 (conservación de datos de desarrollo):** Un dato marcador insertado en PostgreSQL antes del movimiento sigue presente tras el primer `docker compose up -d --wait` en la nueva ubicación, reutilizando `usher_postgres_data`. **Prohibido** ejecutar `docker compose down -v` sobre el proyecto de desarrollo `usher-library`.
- **RF-10 (documentación vigente):** `AGENTS.md`, `README.md` y `docs/architecture/infrastructure.md` reflejan `compose.yaml` en raíz, comandos sin `-f` e `infra/` solo para activos de contenedores; `infrastructure.md` §10 reescribe la explicación de la copia temporal con el mecanismo de rutas absolutas (RF-5).
- **RF-11 (verificación en runtime y CI):** Arranque desde clon limpio (RF-1), `./scripts/verify.sh all` en verde y, tras publicar, CI en verde con exactamente los 4 trabajos existentes.

## Requisitos no funcionales
- **RNF-1:** Cero cambios funcionales: mismos servicios, nombres de proyecto/red/volúmenes, puertos y valores efectivos. El movimiento del archivo de Compose solo altera rutas relativas cuya base cambió y comentarios de cabecera.
- **RNF-2:** Sin dependencias, servicios ni herramientas nuevas.
- **RNF-3:** Ningún secreto ni configuración local (`.env`, `infra/.env.migrated`, `.agents/`, evidencia en `/tmp`) entra en git.

## Casos límite
- Comando antiguo con `-f infra/docker-compose.yml`: falla sin symlink ni shim de compatibilidad.
- Variantes locales `compose.override.*` / `docker-compose.override.*`: disponibles para desarrollo y fuera de git; no afectan a `verify.sh` porque siempre invoca su copia temporal con `-f`.
- Entorno de desarrollo levantado durante `./scripts/verify.sh all`: el aislamiento del proyecto `usher-verify` sigue intacto.
- Modificaciones preexistentes en el árbol antes de empezar: la verificación de árbol limpio se mide contra una línea base de `git status --porcelain` capturada antes de tocar nada.

## Fuera de alcance
- Barrido de comentarios/referencias de proceso, licencia MIT, índices de `docs/`, guía de migraciones y puerta `hygiene` (spec 004).
- Renombrar `frontend/` o `backend/`, mover `.github/workflows/`, o tocar registros fechados (specs 001–002, ADRs 0001–0008).
- Desfijar nombres de proyecto/red/volúmenes o cambiar el mecanismo base de `verify.sh` más allá de RF-5.
- Publicar a remoto (lo hace el usuario).

## Criterios de finalización
- [x] **Arranque desde cero validado:** `docker compose up -d --wait` desde la raíz deja 5/5 servicios healthy y la sección `stack` de `verify.sh` valida arranque desde cero + `down -v` + rearranque sobre proyecto aislado `usher-verify` sin tocar `usher_postgres_data` (RF-1, RF-9). *(Nota: no se ejecuta `down -v` con `compose.yaml` sin parchear en el mismo daemon Docker de desarrollo porque `name: usher_postgres_data` está fijado y destruiría el volumen de desarrollo.)*
- [x] **Ruta antigua a cero:** `git grep -nE 'infra/docker-compose' -- . ':(exclude)docs/specs/001-foundation/**' ':(exclude)docs/specs/002-foundation-ci/**' ':(exclude)docs/specs/003-project-layout/**' ':(exclude)docs/specs/004-hygiene/**' ':(exclude)docs/decisions/**'` devuelve 0 coincidencias (RF-2, RF-10).
- [x] **Configuración idéntica:** diff vacío entre `config-before.txt` y `config-after.txt` con secretos redactados (RF-8, RNF-1).
- [x] **Datos conservados:** el marcador en PostgreSQL sobrevive al primer `docker compose up -d --wait` en `usher_postgres_data` sin ejecutar `down -v` en dev (RF-9).
- [ ] **Verificación y congelación:** `./scripts/verify.sh all` en verde (4/4 secciones) conservando `usher-library` / `usher_net` / `usher_*_data` intactos; pendiente confirmar los 4 trabajos de CI en verde tras publicar (RF-5, RF-11).
- [x] **Documentación y ADR:** existe `docs/decisions/ADR-0009-layout-repositorio.md`, `infrastructure.md` §10 y §12 están actualizados, y `AGENTS.md` / `README.md` no usan `-f` ni rutas inexistentes (RF-7, RF-10).
- [x] **Raíz limpia:** sin ruido de raíz y sin entradas inesperadas en `git status --porcelain` respecto a la línea base (RF-6, RNF-3).
