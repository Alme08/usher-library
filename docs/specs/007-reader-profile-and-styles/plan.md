# Plan — Spec 007: Perfil de lector y estilos literarios

Plan de `docs/specs/007-reader-profile-and-styles/spec.md` (implementada). Sin migraciones Alembic nuevas; reutiliza `handwriting_fonts`, `ink_styles`, `paper_textures`, `users` y `audit_events` (`0003_users_styles_audit`).

## Archivos afectados
```text
backend/app/domain/reader_profile.py                 # R1, R4: catálogo canónico de estilos (slugs/display_name/asset_path), validación pura de `username`, nombres reservados y `display_name`
backend/app/application/reader_profile_service.py    # R1–R5, R8: `seed_styles`, `list_active_styles`, `get_my_profile`, `update_my_profile`, `get_public_profile` y excepciones de dominio
backend/app/infrastructure/profile_repository.py     # R1–R5, R8: SQLAlchemy Core async para seeding idempotente, consulta de estilos activos, perfil con JOINs, UPDATE con manejo de `uq_users_username` y `audit_events`
backend/app/api/styles.py                            # R2: `GET /api/v1/styles` con ETag/304
backend/app/api/users.py                             # R3–R5, R8: `GET/PATCH /api/v1/users/me` (`get_current_user` + `require_csrf`, Pydantic `extra="forbid"`) y `GET /api/v1/users/{username}`
backend/app/api/errors.py & main.py & core/startup.py # R1–R5, R8: registrar errores (`username_taken`, `invalid_style`, `user_not_found`, `validation_error`), montar routers y sembrar estilos en `startup.py`

frontend/package.json                                # R1, R8: añadir 3 fuentes manuscritas offline ligeras (`@fontsource/caveat`, `@fontsource/kalam`, `@fontsource/cormorant-garamond`, solo latin 400)
frontend/src/lib/routing.ts & routing.test.ts        # R6: soportar ruta `/profile`
frontend/src/lib/api/profile.ts & profile.test.ts    # R2–R4, R6: cliente tipado para `/api/v1/styles` y `GET/PATCH /api/v1/users/me` con `X-CSRF-Token` y tests `node --test`
frontend/src/features/auth/useAuth.ts & AuthControls.tsx # R6–R7: cargar perfil/estilo del lector autenticado, exponer `refreshProfile`/`updateLocalProfile` y enlazar `display_name` a `/profile`
frontend/src/features/profile/ProfileView.tsx        # R6: editor sobrio de *Reader Identity* + selector accesible de *Handwriting/Ink/Paper* + vista previa de nota marginal en vivo
frontend/src/styles/tokens.css & reader.css & main.tsx # R1, R6–R7: importar pesos latin de fuentes manuscritas, definir variables de las 4 texturas de papel (`[data-paper-texture="..."]`) y 5 tintas WCAG AA + estilos de `/profile`
frontend/src/App.tsx & BookSpread.tsx & ScrollReader.tsx # R6–R7: montar `/profile` y aplicar `data-paper-texture` en la superficie del libro

backend/tests/test_reader_profile_domain.py          # R1, R4: TDD dominio puro (usernames, reservados, display_name, catálogo)
backend/tests/test_reader_profile_api.py             # R2–R5, R8: tests API + negativos (409, 422 estilo/mass assignment, 403 CSRF, 401/403/404, 304 ETag, 503 fail-closed)
backend/tests/integration/test_reader_profile.py     # R1–R5: integración real PostgreSQL (seeding idempotente, FKs de estilo, colisiones de username, audit_events)
scripts/verify.sh                                    # R1–R2: comprobar `GET /api/v1/styles` -> 200 con slugs sembrados en `stack`
```

## Decisiones clave (alternativa descartada entre corchetes)
1. **Mantener `GET /auth/me` minimalista y exponer perfil/estilos en `GET/PATCH /api/v1/users/me`** [inflar `/auth/me` con JOINs]: separa sesión/CSRF de perfil de dominio y mantiene `/auth/me` ligero.
2. **Seeding idempotente en `startup.py` tras migraciones e ingesta de libros** [migración de datos en Alembic]: permite evolucionar metadatos de estilos sin migraciones destructivas y es determinista por `slug` (`database.md` §5).
3. **Empaquetar 3 fuentes ligeras `@fontsource` (solo peso `400` latin) + `EB Garamond Italic` y texturas CSS/SVG puras para 100 % offline** [cargar Google Fonts por CDN o solo fuentes genéricas del SO]: garantiza 4 *Handwriting Styles* genuinos en cualquier navegador sin peticiones externas ni trazos/dibujos libres.
4. **Aplicar `paper_texture` vía atributo `data-paper-texture` y custom properties CSS con contraste WCAG AA verificado** [imágenes raster pesadas]: cero latencia, escala nítida en Retina y contraste garantizado en todos los temas.
5. **Rechazar campos desconocidos (`extra="forbid"`) en `PATCH /api/v1/users/me`** [ignorar campos extra en silencio]: hace explícito y testeable el bloqueo contra *mass assignment* (`role`, `status`).

## Estrategia de verificación
- Backend offline (TDD dominio + negativos API/seguridad): `cd backend && ruff check . && pytest -q`.
- Frontend: `cd frontend && npm run lint && npm run typecheck && node --test && npm run build`.
- Suite espejo CI (incluye integración real PostgreSQL + verificación de `/api/v1/styles` en `stack`): `./scripts/verify.sh all`.
- Comprobación en vivo (`docker compose up -d --build --wait`): editar perfil y estilos en `/profile`, verificar persistencia y *Paper Texture* aplicada en *Book Mode* y *Scroll Mode*.

## Checklist de bloques
1. [x] **Dominio puro de perfil y catálogo — TDD (`R1, R4`):** escribir `test_reader_profile_domain.py` e implementar `domain/reader_profile.py` (catálogo determinista, reglas de `username`/`display_name` y nombres reservados).
2. [x] **Repositorio PostgreSQL, servicio y *seeding* en arranque (`R1–R5, R8`):** implementar `profile_repository.py`, `reader_profile_service.py` y conectar `seed_styles` en `core/startup.py` (con tests de arranque).
3. [x] **API `/api/v1/styles` y `/api/v1/users/*` + negativos de seguridad (`R2–R5, R8`):** implementar `api/styles.py`, `api/users.py`, actualizar `errors.py`/`main.py` y pasar toda la batería en `test_reader_profile_api.py`.
4. [x] **Cliente frontend, fuentes/texturas y vista `/profile` (`R6–R8`):** añadir fuentes offline (si se aprueban), implementar `lib/api/profile.ts` + tests, ruta `/profile`, `ProfileView.tsx`, vista previa en vivo y aplicación de `data-paper-texture` en `BookSpread`/`ScrollReader`.
5. [x] **Integración real y verificación completa (`R1–R8`):** añadir `tests/integration/test_reader_profile.py`, ampliar `scripts/verify.sh`, pasar `./scripts/verify.sh all` y revisar `git diff` contra la spec.
