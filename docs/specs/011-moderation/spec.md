# Spec 011 — Moderación administrativa
Estado: implementada

## Objetivo
Dotar a Usher Library de controles operativos de moderación exclusivamente para administradores (`ADMIN`) sobre contenido generado por usuarios y cuentas de lectores, con auditoría inmutable, revocación inmediata de sesiones al suspender, invalidación de caché derivada y un panel sobrio `/admin` más acción contextual de ocultación en el lector — sin añadir tablas ni migraciones de base de datos.

## Requisitos verificables
- **R1 (Autorización estricta `ADMIN` y protección CSRF):**
  - Toda lectura en `/api/v1/admin/*` exige sesión activa válida de un usuario con `role = 'ADMIN'` y `status = 'active'` resuelto en servidor desde PostgreSQL; toda mutación exige además validación CSRF (`Origin`/`Referer` + `X-CSRF-Token`).
  - Todas las respuestas administrativas incluyen `Cache-Control: no-store`, nunca se cachean en Redis público y jamás exponen `keycloak_subject`, identificadores de sesión ni secretos.
  - Los payloads de mutación usan validación estricta (`extra="forbid"`) y aceptan un campo `reason` opcional de texto plano (≤ 500 caracteres tras recortar espacios, sin HTML `<`/`>` ni caracteres de control) guardado exclusivamente en `audit_events.metadata`.
- **R2 (Moderación de comentarios — ocultar y restaurar):**
  - Listado paginado de comentarios activos (`deleted_at IS NULL`) filtrable por `moderation_status` (`all | visible | hidden`) con contexto mínimo (texto del comentario, pasaje anotado, autor y fecha).
  - Mutación para cambiar `moderation_status` entre `visible` y `hidden`, invalidando la caché de anotaciones de capítulo (para refrescar `comment_count`) y registrando `comment.hidden` o `comment.restored` en `audit_events`.
- **R3 (Moderación de anotaciones):**
  - Listado paginado de anotaciones activas (`deleted_at IS NULL`) con pasaje seleccionado, tipo (`highlight`/`note`), cuerpo, autor y `comment_count`.
  - Mutación para eliminar lógicamente una anotación activa (`deleted_at = now()`), invalidando la caché de anotaciones y registrando `annotation.deleted` en `audit_events` (con `reason` opcional y origen administrativo).
- **R4 (Gestión de usuarios, suspensión inmediata y salvaguardas anti-bloqueo):**
  - Listado paginado de usuarios filtrable por búsqueda (`q` en `username`/`display_name`), `status` (`all | active | suspended`) y `role` (`all | READER | ADMIN`), sin exponer `keycloak_subject`.
  - Suspender un usuario (`status = 'suspended'`) revoca inmediatamente todas sus sesiones activas en Redis, invalida su perfil público y la generación de anotaciones en caché derivada, y registra `user.suspended` en `audit_events`.
  - Reactivar un usuario (`status = 'active'`) restaura su acceso, invalida las cachés públicas correspondientes y registra `user.reactivated`.
  - Cambiar el rol de un usuario (`READER` ↔ `ADMIN`) actualiza PostgreSQL y registra `user.role_changed` con `previous_role` y `new_role`.
  - **Salvaguardas obligatorias:** un `ADMIN` no puede suspenderse ni degradarse a sí mismo, y el sistema impide suspender o degradar al **último `ADMIN` activo** (en dominio y dentro de la transacción SQL).
- **R5 (Consulta paginada de `audit_events`):**
  - Endpoint de solo lectura y paginado para inspeccionar el registro cronológico descendente de eventos de auditoría (`created_at DESC`), filtrable por `action` y sin exponer datos sensibles.
- **R6 (Bootstrap operativo de administrador por CLI):**
  - Comando CLI backend (`python -m app.cli promote-admin <username>`) ejecutable solo con acceso operativo al contenedor/entorno PostgreSQL: promueve a `ADMIN` a un usuario activo existente (idempotente si ya es `ADMIN`) y registra `user.role_changed` en `audit_events` con `actor_user_id = NULL` y `metadata.source = "cli"`.
- **R7 (Interfaz editorial de moderación `/admin` y acción contextual en el lector):**
  - La cabecera (`AuthControls`) muestra un enlace discreto **Moderation** hacia `/admin` únicamente cuando el lector autenticado tiene rol `ADMIN`.
  - En la vista `/admin`, el administrador dispone de 4 secciones limpias en estética editorial (*Comments*, *Annotations*, *Users*, *Audit Log*) con filtros, campo opcional de motivo, confirmación en acciones destructivas y paginación; si un usuario anónimo o `READER` accede a `/admin`, ve un aviso limpio de acceso restringido sin filtrar datos.
  - Dentro del lector (`CommentThread`), los usuarios `ADMIN` ven además un botón sutil **Hide** junto a **Remove** en cada comentario visible para ocultarlo en un clic y actualizar inmediatamente el hilo y `comment_count`.

## Casos límite y reglas de error
- **Acceso no autorizado:** anónimo en `/api/v1/admin/*` → `401` (`unauthenticated`); `READER` en `/api/v1/admin/*` → `403` (`forbidden`); mutación sin CSRF válido u `Origin` ajeno → `403` (`csrf_failed`); `ADMIN` suspendido → `403` (`account_suspended`) y revocación de sesión.
- **Salvaguardas anti-bloqueo:** intentar suspenderse o degradarse a sí mismo, o suspender/degradar al último `ADMIN` activo → `409` (`moderation_guardrail`).
- **Validación y *mass assignment*:** `reason` > 500 caracteres, con `<`/`>` o caracteres de control, estados/roles inválidos, `limit` fuera de `1..100`, `offset < 0` o campos desconocidos → `422` (`validation_error`).
- **Recursos inexistentes o ya borrados:** moderar comentario inexistente/borrado → `404` (`comment_not_found`); borrar anotación inexistente/borrada → `404` (`annotation_not_found`); modificar usuario inexistente → `404` (`user_not_found`).
- **Degradación:** fallo de PostgreSQL → `503` (`service_unavailable`, *fail-closed*); fallo de Redis durante invalidación de caché pública → aviso en log sin revertir la mutación ya confirmada en PostgreSQL (la suspensión sigue bloqueando al usuario en cada request porque `AuthService` valida `status` en PostgreSQL).

## Fuera de alcance
- Botón «Report» para lectores y cola de reportes en nueva tabla (`reports`).
- Edición administrativa del texto de anotaciones o comentarios de otros usuarios (solo ocultar o eliminar).
- Gestión de usuarios en Keycloak desde Usher Library (Keycloak sigue siendo proveedor de identidad externo).
- Rate limiting y cabeceras HTTP en Caddy (Spec 012).
- Migraciones Alembic o nuevas dependencias de terceros.

## Criterios de finalización
- [x] Tests unitarios offline (TDD en dominio puro) cubren validación de `reason` (texto plano ≤ 500 chars), validación de transiciones de estado/rol y todas las salvaguardas anti-bloqueo (auto-suspensión, auto-degradación, último `ADMIN` activo).
- [x] Tests de API y negativos de seguridad cubren 401/403 (anónimo, `READER`, CSRF, `Origin`, `ADMIN` suspendido), 409 en salvaguardas anti-bloqueo, 422 en `reason` inválido y *mass assignment*, 404 en recursos inexistentes, ocultación/restauración de comentarios, eliminación de anotaciones, suspensión con revocación de sesiones + invalidación de caché, `audit_events` paginado y ausencia de `keycloak_subject` en respuestas.
- [x] Tests de integración contra PostgreSQL y Redis reales validan las operaciones completas de moderación, protección transaccional del último `ADMIN`, revocación real de sesión en Redis, invalidación de caché pública, CLI `promote-admin` y persistencia en `audit_events`.
- [x] Tests de frontend (`node --test`) cubren la ruta `/admin` en `routing.ts` y el cliente tipado `lib/api/admin.ts` (incluyendo `X-CSRF-Token` y manejo de `403`/`409`/`422`).
- [x] `./scripts/verify.sh all` en verde (4/4 secciones) y flujo real probado en `docker compose up -d --build --wait` promoviendo un admin con `python -m app.cli promote-admin <username>`.
