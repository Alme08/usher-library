# Spec 009 — Comentarios sobre anotaciones
Estado: implementada

## Objetivo
Convertir cada anotación (`Highlight` o `Note`) en un punto de conversación contextual entre lectores a través del tiempo, incorporando comentarios directos de un solo nivel (`Annotation → Comment`) dentro del panel contextual de escritorio y el *Bottom Sheet* móvil, sin crear feeds globales, sub-hilos densos ni romper la calma de la lectura.

## Requisitos verificables
- **R1 (Modelo plano de comentarios e invariantes):**
  - Todo comentario pertenece directamente a una anotación activa (`deleted_at IS NULL`) de un usuario `active` (tanto `highlight` como `note`), en un único nivel plano (`parent_comment_id` siempre `NULL`, sin respuestas anidadas a otros comentarios).
  - La columna `comments.parent_comment_id` se mantiene intacta en PostgreSQL sin migración de esquema para preservar compatibilidad futura.
  - El contenido (`body`) es texto plano obligatorio de 1–2000 caracteres tras recortar espacios externos, preservando saltos de línea legítimos y rechazando HTML (`<`, `>`) y caracteres de control.
- **R2 (Lectura pública de comentarios):**
  - Endpoint público que devuelve los comentarios visibles de una anotación activa en lista plana ordenada cronológicamente en orden ascendente (`created_at ASC, id ASC`).
  - Solo expone comentarios de primer nivel (`parent_comment_id IS NULL`) con `deleted_at IS NULL`, `moderation_status = 'visible'` y autor `active`, mostrando únicamente la *Reader Identity* pública del autor (`username`, `display_name`, `ink_style`). Nunca expone `keycloak_subject`, `role`, `status` ni texto de comentarios borrados u ocultos.
- **R3 (Conteo discreto de comentarios en anotaciones):**
  - La lectura pública de anotaciones de un capítulo incluye `comment_count` (número exacto de comentarios visibles activos de primer nivel de usuarios `active` en esa anotación) para indicar discretamente actividad conversacional sin añadir consultas N+1 por tarjeta.
- **R4 (Creación de comentarios):**
  - Endpoint autenticado con protección CSRF (`Origin`/`Referer` + `X-CSRF-Token`) para crear un comentario directo sobre una anotación activa.
  - La identidad del autor se resuelve siempre en el servidor desde PostgreSQL (bloqueando *mass assignment* de `user_id`, `parent_comment_id`, `moderation_status`, `deleted_at`) y se registra evento `comment.created` en `audit_events`.
- **R5 (Edición de comentarios propios):**
  - Endpoint autenticado con protección CSRF que permite únicamente al propietario editar el `body` de su comentario activo y `visible`, actualizando `updated_at` y registrando `comment.updated` en `audit_events`.
- **R6 (Eliminación lógica — *soft delete*):**
  - Endpoint autenticado con protección CSRF que permite al propietario o a un `ADMIN` marcar un comentario activo como borrado (`deleted_at = now()`), registrando `comment.deleted` en `audit_events`.
- **R7 (Experiencia conversacional en el panel contextual y *Bottom Sheet*):**
  - En las tarjetas del margen de escritorio y en el panel/drawer, las anotaciones con conversación muestran un indicador discreto (`1 comment` / `N comments`).
  - Al abrir una anotación en el panel lateral (escritorio) o *Bottom Sheet* (móvil), se carga su conversación en **tipografía editorial (`EB Garamond`)** con un borde lateral fino en el `ink_style` del autor de cada comentario, manteniendo la nota original del margen en su caligrafía manuscrita.
  - Los lectores autenticados pueden escribir comentarios directos sobre la anotación, editar los propios (`Edit`) y eliminarlos (`Remove`); los lectores anónimos pueden leer la conversación y ven un enlace tranquilo *Sign in to join the conversation* (conservando `return_to` hacia el libro).
  - Al crear o eliminar un comentario, `comment_count` en la vista del libro se sincroniza inmediatamente sin recargar la página.

## Casos límite y reglas de error
- **Intento de anidar respuestas o *mass assignment*:** enviar `parent_comment_id`, `user_id`, `moderation_status` o `annotation_id` en el payload → `422` (`validation_error`).
- **Comentar o listar sobre anotación inexistente, borrada o de autor `suspended`:** → `404` (`annotation_not_found`).
- **Editar o borrar comentario inexistente o borrado (o editar un comentario `hidden`):** → `404` (`comment_not_found`).
- **Cuerpo inválido:** vacío, solo espacios, > 2000 caracteres, con HTML (`<`/`>`) o caracteres de control → `422` (`validation_error`).
- **Autorización, ownership y CSRF:** mutación anónima → `401`; sin CSRF o con `Origin` ajeno → `403` (`csrf_failed`); usuario `suspended` → `403` (`account_suspended`); editar comentario ajeno (incluso siendo `ADMIN`) o borrar comentario ajeno siendo `READER` → `403` (`forbidden`).
- **Degradación:** fallo de PostgreSQL en comentarios → `503` (`service_unavailable`); en el lector, un fallo al cargar los comentarios muestra aviso localizado dentro del drawer sin afectar la lectura del libro.

## Fuera de alcance
- Respuestas anidadas sobre comentarios (`Comment → Reply`) o *placeholders* de mensajes borrados (se mantiene la columna `parent_comment_id` en BD por si el producto lo necesitara más adelante).
- Panel administrativo de moderación (`moderation_status = 'hidden'`, suspensión de usuarios, cola de moderación — Spec 011).
- Likes, votos, menciones con notificación, feeds de actividad global o mensajería privada.
- Cambios en el esquema de base de datos (la tabla `comments` e índices ya existen en `0002_annotations_and_comments` y `0003_users_styles_audit`).

## Criterios de finalización
- [x] Tests unitarios offline (TDD en dominio puro) cubren validación de `body` (1–2000 chars sin HTML/controles), proyección plana ordenada de comentarios visibles y reglas de ownership (`READER`/`ADMIN`).
- [x] Tests de API y seguridad negativos cubren lectura plana de comentarios, `comment_count` en anotaciones, CRUD completo, rechazo de `parent_comment_id` y *mass assignment* (`422`), CSRF (`403`), ownership (`403`), `404` en anotaciones/comentarios no visibles, usuarios `suspended` y *fail-closed* (`503`).
- [x] Tests de integración contra PostgreSQL real validan persistencia de comentarios con FKs reales, `comment_count` agregado sin N+1, ocultación por `moderation_status='hidden'` / `deleted_at` / usuario `suspended` y `audit_events`.
- [x] Tests de frontend (`node --test`) cubren el cliente tipado de comentarios (`GET/POST/PATCH/DELETE` con `X-CSRF-Token` y manejo de errores).
- [x] Flujo real verificado en `docker compose up -d --wait`: abrir una anotación → comentar → editar → borrar → ver sincronización de `comment_count`.
- [x] `./scripts/verify.sh all` en verde (4/4 secciones).
