# Aprendizajes técnicos y trampas del stack

## Backend / Python
- **Python 3.14 asyncio**: `asyncio.get_event_loop().run_until_complete(...)` falla con `RuntimeError`; usar `asyncio.run(...)` o `@pytest.mark.asyncio`.
- **Tests deterministas de espera**: nunca combinar `time.monotonic` real con `asyncio.sleep` real; inyectar `clock` y un `sleep` fake que avance el reloj.
- **Imports async de BD**: importar `sqlalchemy.ext.asyncio` o `asyncpg` dentro de funciones async (no al top-level) para que los tests offline corran sin BD/greenlet.
- **pytest-asyncio**: fixtures `scope="class"` como métodos de instancia están deprecados (usar constantes/fixtures a nivel de módulo); fijar `asyncio_default_fixture_loop_scope = "function"` en `pyproject.toml` para que `filterwarnings = ["error"]` no falle con `PytestDeprecationWarning`.
- **Starlette 1.8**: `StarletteDeprecationWarning` hereda de `UserWarning`, no de `DeprecationWarning`; si `filterwarnings` usa `"error"`, ignorar explícitamente `ignore::starlette.exceptions.StarletteDeprecationWarning`.

## Alembic / PostgreSQL
- **Alembic offline (`sql=True`)**: usar `command.downgrade(cfg, "head:base", sql=True)` y `command.upgrade(cfg, "<rev>", sql=True)` (sin `:`, ya que `rev:rev` es no-op). Capturar SQL con `Config(file_=..., output_buffer=io.StringIO())` y usar `ScriptDirectory.from_config(cfg)`.
- **Alembic en Docker**: el `Dockerfile` debe copiar `alembic.ini` y `alembic/` (no solo `app/`). Desde `app/core/startup.py`, la raíz del backend es `.parent.parent.parent`.
- **Alembic `version_num`**: la columna `alembic_version.version_num` por defecto es `VARCHAR(32)`; mantener todos los `revision` IDs ≤ 32 caracteres.
- **`asyncpg` y `pg_catalog`**: columnas `"char"` (`pg_constraint.contype`, `confdeltype`) llegan como `bytes`; comparar con `bytes(row["kind"]) == b"f"`.
- **SQLAlchemy Core `Table` con PK UUID**: declarar `server_default=sa.text("gen_random_uuid()")` en las columnas `id` para evitar `SAWarning` (promovido a error por `filterwarnings = ["error"]`) al insertar sin UUID explícito en Python.
- **`asyncpg` y URLs libpq (Neon/Supabase)**: `asyncpg` y SQLAlchemy `postgresql+asyncpg` rechazan parámetros query `sslmode` y `channel_binding`; extraerlos con `app.domain.db_url.normalize_postgres_url` y pasar `ssl=<mode>` vía `connect_args` / kwargs.

## Frontend / Node
- **TypeScript**: `verbatimModuleSyntax: true` exige `import type` para tipos.
- **Node 24.21+**: hace strip-types por defecto para `.ts`; no hace falta flag extra en `node --test`.
- **pnpm en Docker con `USER node`**: fijar `COREPACK_HOME=/usr/local/share/corepack` + `chmod -R a+rX` al preparar `pnpm@10.x` (JS puro; `pnpm@12` intenta descargar un binario nativo extra desde GitHub Releases) y declarar `ignoredBuiltDependencies: [esbuild]` en `pnpm-workspace.yaml` para no ejecutar *postinstall* scripts.

## Docker / Compose / Keycloak
- **Imágenes cacheadas**: `docker compose up -d --wait` reutiliza imágenes existentes; tras cambios de `Dockerfile` o código empaquetado, ejecutar `docker compose build --no-cache <service>`.
- **Flags y YAML**: `--no-deps` pertenece a `docker compose run --rm --no-deps <service>` (no a `docker run`). Todos los servicios top-level de Compose deben compartir indentación exacta.
- **Keycloak 24**: rechaza campos de exports de KC ≥25 (`verifyEmailListedRealm`, `loginLifecycleBehavior`, `oauth2DeviceCodeLifespan` vs `oAuth2DeviceCodeLifespan`, `clientType`, `authenticatorConfig`) y limita `CLIENT.DESCRIPTION` a `VARCHAR(255)`; además, incluir `"clientScopes": []` o `"defaultDefaultClientScopes": []` vacía los scopes integrados (`profile`, `email`) y provoca `invalid_scope` en login (omitir esas claves para conservar los defaults). Validar arrancando con `--import-realm`.
- **Aislamiento de stacks paralelos (`verify.sh`)**: quitar líneas `name:` (tolerando ausencia de `\n` final), cambiar puertos, usar rutas absolutas en bind-mounts, mantener el compose temporal dentro del repo (BuildKit) y fijar `KC_CACHE=local` para impedir clustering JGroups entre Keycloaks.
