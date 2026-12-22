# Spec 008 — Anotaciones y subrayados en el texto y el margen
Estado: implementada

## Objetivo
Habilitar la interacción central de lectura colaborativa de Usher Library: que cualquier `Authenticated Reader` pueda seleccionar pasajes dentro de un párrafo para crear `Highlight` o `Note` anclados a rangos UTF-16 canónicos, editar o borrar sus propias anotaciones, y que tanto lectores anónimos como autenticados descubran los subrayados colectivos y notas manuscritas en el texto, el margen de escritorio y el *Bottom Sheet* móvil sin romper la calma ni la escalabilidad de la lectura.

## Requisitos verificables
- **R1 (Integridad canónica UTF-16 y unicidad activa en BD):**
  - Toda anotación se ancla estrictamente a `(paragraph_id, start_offset, end_offset)` con offsets UTF-16 *half-open* `[start_offset, end_offset)` dentro de un único párrafo publicado.
  - El servidor valida siempre `0 <= start_offset < end_offset <= utf16_length(paragraph.text)`, impide partir *surrogate pairs* UTF-16 y deriva `selected_text` directamente del texto canónico almacenado en PostgreSQL (nunca confía en texto ni ubicaciones DOM enviadas por el cliente).
  - Se migra la unicidad de rango a índice único parcial sobre filas activas (`WHERE deleted_at IS NULL`), de modo que un lector no puede tener dos anotaciones activas sobre el mismo rango exacto, pero tras borrar con *soft-delete* puede volver a anotar ese mismo pasaje creando una fila nueva sin mezclar historiales pasados.
- **R2 (Lectura pública de anotaciones por capítulo):**
  - Endpoint público que devuelve las anotaciones activas (`deleted_at IS NULL`) pertenecientes a usuarios `active` de un capítulo publicado (con filtro opcional por párrafo y límite acotado), ordenadas de forma determinista.
  - Cada anotación incluye `{id, paragraph_id, start_offset, end_offset, selected_text, kind, body, created_at, updated_at, author}`, donde `author` expone únicamente la *Reader Identity* pública (`username`, `display_name`, `handwriting_font`, `ink_style`). Nunca expone `keycloak_subject`, `role`, `status` ni anotaciones de usuarios suspendidos.
- **R3 (Creación de `Highlight` y `Note`):**
  - Endpoint autenticado con protección CSRF (`Origin`/`Referer` + `X-CSRF-Token`) para crear un `highlight` (`body = null`) o una `note` (`body` texto plano de 1–2000 caracteres sin HTML ni caracteres de control).
  - La identidad del autor se obtiene siempre de la sesión server-side en PostgreSQL (ignorando cualquier `user_id` enviado por el cliente) y se registra evento `annotation.created` en `audit_events`.
- **R4 (Edición y promoción de anotaciones propias):**
  - Endpoint autenticado con protección CSRF que permite únicamente al propietario editar el `body` de una `note` activa o promocionar su propio `highlight` activo a `note` añadiendo `body`.
  - La ubicación `(paragraph_id, start_offset, end_offset)` es inmutable; se bloquea *mass assignment* de campos prohibidos y se registra `annotation.updated` en `audit_events`.
- **R5 (Eliminación lógica — *soft delete*):**
  - Endpoint autenticado con protección CSRF que permite al propietario (o a un `ADMIN`) marcar una anotación activa como borrada (`deleted_at = now()`), desapareciendo de inmediato de las lecturas públicas y registrando `annotation.deleted` en `audit_events`.
- **R6 (Selección de texto y *Annotation Toolbar* en frontend):**
  - Al seleccionar texto dentro de un único párrafo del libro (en *Book Mode* o *Scroll Mode*), aparece una barra flotante discreta con las acciones *Highlight* y *Annotate*.
  - Si la selección cruza varios párrafos, muestra un aviso sobrio (*"Select text within a single paragraph"*) sin botones activos.
  - Si el lector es anónimo y pulsa *Highlight* o *Annotate*, ofrece acceso discreto a iniciar sesión conservando `return_to` hacia el libro actual.
  - Al pulsar *Annotate*, abre un compositor ligero (con vista previa en su propia tinta/caligrafía) para escribir y guardar la nota; el lector también puede editar, promocionar de *Highlight* a *Note* o borrar sus propias anotaciones desde el panel contextual.
- **R7 (Renderizado de subrayados, densidad colectiva y modo limpio):**
  - El texto de cada párrafo se segmenta sin solapamientos manteniendo correspondencia 1:1 exacta con el texto canónico y los offsets UTF-16 del párrafo (garantizando nuevas selecciones precisas sobre pasajes ya subrayados).
  - Los subrayados únicos muestran un tintado suave en la tinta del autor; cuando varios lectores se solapan, se aplica sombreado colectivo progresivo en 3 niveles (1, 2–3, 4+) manteniendo contraste WCAG AA; los segmentos que incluyen al menos una `note` añaden un subrayado fino distintivo.
  - Un control discreto en la barra superior (*Hide marks* / *Show marks*) permite ocultar temporalmente las marcas para leer el texto limpio.
- **R8 (Margen escalable en escritorio y patrón Genius + *Bottom Sheet* en móvil):**
  - En **escritorio (*Book Mode*)**, el margen lateral muestra hasta **2 notas manuscritas breves por página** (priorizando la del lector actual o la más reciente) renderizadas con el *Handwriting Style* y *Ink Style* de su autor, más un enlace discreto `+N more` cuando existen más notas.
  - Hacer clic en un pasaje subrayado o en `+N more` abre un panel lateral contextual con todas las notas de ese pasaje/página (y acciones de editar/borrar sobre las propias).
  - En **móvil** (y *Scroll Mode*), no hay margen lateral fijo: cada párrafo con notas muestra un pequeño botón indicador discreto estilo Genius con el recuento de notas; tocar el pasaje subrayado o ese botón abre un *Bottom Sheet* desde abajo con las notas manuscritas del pasaje.

## Casos límite y reglas de error
- **Offsets inválidos o fuera de rango:** `start_offset < 0`, `end_offset <= start_offset`, `end_offset > utf16_length(paragraph.text)` o índice en mitad de un *surrogate pair* UTF-16 → `422` (`validation_error`).
- **Invariante `highlight`/`note`:** `highlight` con `body` no nulo, `note` con `body` vacío/nulo, HTML (`<` / `>`), caracteres de control o más de 2000 caracteres → `422` (`validation_error`).
- **Rango duplicado activo:** mismo usuario intentando crear otra anotación activa en exactamente `(paragraph_id, start_offset, end_offset)` → `409` (`annotation_already_exists`); rangos solapados pero distintos sí se permiten; tras *soft-delete*, re-anotar el mismo rango exacto sí se permite.
- **Párrafo o anotación inexistente/borrada:** `404` (`paragraph_not_found` / `annotation_not_found`).
- **Autorización y ownership:** mutación anónima → `401`; sin CSRF u `Origin` ajeno → `403` (`csrf_failed`); usuario `suspended` → `403` (`account_suspended`); editar o borrar anotación ajena siendo `READER` → `403` (`forbidden`); *mass assignment* (`user_id`, `start_offset`, `deleted_at`) → `422`.
- **Degradación:** fallo de PostgreSQL en anotaciones → `503` (`service_unavailable`); en el lector, si falla la carga de anotaciones, el texto del libro sigue leyéndose normalmente sin bloquear la lectura.

## Fuera de alcance
- Comentarios, respuestas anidadas e hilos de discusión sobre anotaciones (Spec 009).
- Cálculo de *Page Wear* (envejecimiento visual de página) y caché avanzada de densidad en Redis (Spec 010).
- Panel de moderación administrativa y suspensión de usuarios (Spec 011).
- Anotaciones privadas, filtros por usuario, likes/votos o trazos/dibujos libres.

## Criterios de finalización
- [x] Migración Alembic `0004` reversible (`upgrade → downgrade → upgrade`) convierte la unicidad de rango en `annotations` a índice único parcial `WHERE deleted_at IS NULL`.
- [x] Tests unitarios offline (TDD en dominio puro) cubren validación UTF-16 (incluidos emojis/*surrogate pairs*), extracción de `selected_text`, reglas de `highlight`/`note` y algoritmo *sweep-line* de segmentación en frontend (`node --test`).
- [x] Tests de API y seguridad negativos cubren CRUD completo, ownership (`403`), permisos `ADMIN` en borrado, CSRF (`403`), *mass assignment* (`422`), rango duplicado (`409`), re-creación tras *soft-delete*, ocultación de usuarios `suspended` y *fail-closed* (`503`).
- [x] Tests de integración contra PostgreSQL real validan la migración `0004`, persistencia UTF-16, unicidad parcial tras *soft-delete*, JOIN de identidad pública y `audit_events`.
- [x] Flujo real verificado en `docker compose up -d --wait`: seleccionar texto → subrayar y anotar → ver nota manuscrita en margen de escritorio y *Bottom Sheet* móvil → promocionar/editar/borrar → ocultar/mostrar marcas.
- [x] `./scripts/verify.sh all` en verde (4/4 secciones).
