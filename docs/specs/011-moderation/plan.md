# Plan — Spec 011: Moderación administrativa

Plan de `docs/specs/011-moderation/spec.md` (implementada). Sin migraciones Alembic ni nuevas dependencias; reutiliza `users`, `annotations`, `comments.moderation_status`, `audit_events`, `RedisSessionStore` y `RedisPublicReadCache`.

## Archivos afectados
```text
# Backend — dominio, servicio, repositorio, API y CLI
backend/app/domain/moderation.py                      # R1, R4: modelos puros, validación de `reason` (texto plano <= 500 chars) y salvaguardas anti-bloqueo (auto-suspensión, auto-degradación, último ADMIN activo)
backend/app/application/moderation_service.py         # R1–R6: casos de uso paginados + mutaciones (ocultar/restaurar comentario, borrar anotación, suspender/reactivar/cambiar rol de usuario con revocación Redis + invalidación caché + auditoría) y `promote_admin_by_username`
backend/app/infrastructure/moderation_repository.py   # R2–R6: SQLAlchemy Core async sobre `comments`, `annotations`, `users` y `audit_events` (con chequeo transaccional del último ADMIN activo)
backend/app/api/auth.py                               # R1: añadir dependencia reutilizable `AdminCsrfSessionDep` (`require_csrf` + `is_admin_user`)
backend/app/api/admin.py                              # R1–R5: endpoints `/api/v1/admin/{comments,annotations,users,audit-events}` con `no-store` y Pydantic `extra="forbid"`
backend/app/api/errors.py & main.py                   # R1–R5: handlers (`ModerationValidationError` 422, `ModerationGuardrailError` 409, `ModerationInfrastructureError` 503) y montaje de `admin_router`
backend/app/cli/__main__.py                           # R6: CLI operativa `python -m app.cli promote-admin <username>`

# Frontend — ruta /admin, cliente API, panel editorial y acción Hide en el lector
frontend/src/lib/routing.ts & routing.test.ts         # R7: añadir ruta `/admin` y `buildAdminPath()`
frontend/src/lib/api/admin.ts & admin.test.ts         # R1–R5, R7: cliente tipado `/api/v1/admin/*` con `X-CSRF-Token` y tests `node --test`
frontend/src/features/auth/AuthControls.tsx           # R7: enlace discreto `Moderation` hacia `/admin` solo si `auth.user.role === "ADMIN"`
frontend/src/features/annotations/CommentThread.tsx   # R7: botón sutil `Hide` para `ADMIN` junto a `Remove`
frontend/src/features/admin/AdminView.tsx             # R7: panel sobrio `/admin` (pestañas Comments, Annotations, Users, Audit Log, filtros, motivo opcional, paginación y guarda de acceso)
frontend/src/App.tsx & styles/reader.css              # R7: montar `/admin` y estilos editoriales coherentes

# Tests backend
backend/tests/test_moderation_domain.py               # R1, R4: TDD dominio puro (`reason`, salvaguardas anti-bloqueo)
backend/tests/test_moderation_api.py                  # R1–R5: API + negativos seguridad (401/403 READER/CSRF/Origin/suspended, 409 guardrails, 422, 404, no-leak `keycloak_subject`, revocación + caché)
backend/tests/integration/test_moderation.py          # R2–R6: integración real PostgreSQL + Redis (moderar comentarios, borrar anotaciones, suspender con revocación real de sesión, último ADMIN, CLI `promote-admin`, `audit_events`)
```

## Decisiones clave (alternativa descartada entre corchetes)
1. **Dependencia dedicada `AdminCsrfSessionDep` que verifica sesión + CSRF + `role == ADMIN`** [chequear rol manualmente en cada handler]: evita olvidos en futuros endpoints administrativos y garantiza `401`/`403` uniforme antes de ejecutar cualquier lógica.
2. **Chequeo del último `ADMIN` activo tanto en dominio puro como dentro de la transacción SQL (`SELECT COUNT(*)` con bloqueo)** [validar solo en memoria]: impide carreras concurrentes entre dos administradores que intenten degradarse simultáneamente.
3. **CLI operativa `python -m app.cli promote-admin <username>` sin endpoint HTTP de bootstrap** [env var automática o endpoint secreto]: elimina vectores de escalada remota y registra auditoría trazable (`source: "cli"`).
4. **Revocación de sesiones en Redis + validación en PostgreSQL en `AuthService`** [depender solo de TTL de sesión]: un usuario suspendido queda expulsado al instante incluso si ya tenía múltiples pestañas abiertas.

## Estrategia de verificación
- Backend offline (TDD dominio + negativos API/seguridad): `cd backend && ruff check . && pytest -q`.
- Frontend: `cd frontend && pnpm run lint && pnpm run typecheck && node --test && pnpm run build`.
- Suite espejo CI (incluye integración real PostgreSQL + Redis de moderación): `./scripts/verify.sh all`.
- Comprobación en vivo (`docker compose up -d --build --wait`): probar CLI `promote-admin`, abrir `/admin`, ocultar/restaurar comentario, revisar `audit_events` y comprobar la acción `Hide` desde el lector.

## Checklist de bloques
1. [x] **Dominio puro de moderación — TDD (`R1, R4`):** crear `test_moderation_domain.py` e implementar `domain/moderation.py` (validación `reason`, modelos y salvaguardas anti-bloqueo).
2. [x] **Repositorio, servicio, API `/api/v1/admin/*`, CLI `promote-admin` y tests de seguridad (`R1–R6`):** implementar `moderation_repository.py`, `moderation_service.py`, `api/admin.py`, `cli.py`, wire en `auth.py`/`errors.py`/`main.py` y pasar `test_moderation_api.py`.
3. [x] **Cliente frontend, panel `/admin` y acción `Hide` en el lector (`R7`):** implementar `routing.ts`, `lib/api/admin.ts` + tests, `AdminView.tsx`, `AuthControls.tsx`, `CommentThread.tsx`, `App.tsx` y `reader.css`.
4. [x] **Integración real PostgreSQL+Redis y verificación completa (`R1–R7`):** añadir `tests/integration/test_moderation.py`, pasar `./scripts/verify.sh all` y verificar en Compose.
