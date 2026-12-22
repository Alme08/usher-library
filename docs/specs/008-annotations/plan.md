# Plan — Spec 008: Anotaciones y subrayados en el texto y el margen

Plan de `docs/specs/008-annotations/spec.md` (implementada). Incluye migración Alembic `0004` (índice único parcial `WHERE deleted_at IS NULL` en `annotations`); sin dependencias nuevas en backend ni frontend.

## Archivos afectados
```text
backend/alembic/versions/0004_annotations_active_range.py # R1: reemplazar UNIQUE completo por índice único parcial WHERE deleted_at IS NULL
backend/app/domain/annotations.py                    # R1–R5: modelos puros (`Annotation`, `AnnotationAuthor`), slicing/validación UTF-16 (surrogates), validación de `body` (1..2000 sin HTML) y reglas de ownership
backend/app/application/annotation_service.py        # R1–R5: casos de uso `list_chapter_annotations`, `create_annotation`, `update_annotation`, `delete_annotation` + auditoría
backend/app/infrastructure/annotation_repository.py  # R1–R5: SQLAlchemy Core async (`annotations` + JOIN `users`/estilos filtrando `deleted_at IS NULL` y `users.status = 'active'`)
backend/app/api/annotations.py                       # R2–R5: `GET /api/v1/books/{slug}/chapters/{n}/annotations`, `POST /api/v1/annotations`, `PATCH/DELETE /api/v1/annotations/{id}`
backend/app/api/errors.py & main.py                  # R1–R5: errores (`paragraph_not_found`, `annotation_not_found`, `annotation_already_exists`, `validation_error`) y montaje del router

frontend/src/lib/api/annotations.ts & annotations.test.ts       # R2–R5: cliente tipado CRUD con `X-CSRF-Token` y tests `node --test`
frontend/src/features/annotations/segments.ts & segments.test.ts # R7: algoritmo puro sweep-line UTF-16 (segmentos sin solapamiento + niveles de densidad 1..3 + preservación exacta 1:1)
frontend/src/features/annotations/selection.ts & selection.test.ts # R6: mapeo DOM Range → `(paragraphId, startOffset, endOffset)` UTF-16 con detección multi-párrafo
frontend/src/features/annotations/useChapterAnnotations.ts      # R2–R7: estado en memoria de anotaciones del capítulo, toggle `showMarks` y mutaciones optimistas/sincronizadas
frontend/src/features/annotations/AnnotationToolbar.tsx         # R6: barra flotante contextual (*Highlight* / *Annotate* / aviso multi-párrafo / CTA *Sign in* anónimo) + compositor de nota
frontend/src/features/annotations/AnnotationDrawer.tsx          # R6, R8: panel contextual (lateral en desktop, *Bottom Sheet* en móvil) con listado de notas manuscritas y editar/promocionar/borrar
frontend/src/features/annotations/MarginNotes.tsx               # R8: hasta 2 notas manuscritas breves por página en `.book-margin` + enlace `+N more`
frontend/src/features/reader/{ParagraphBlock,BookSpread,ScrollReader,ReaderView}.tsx & styles/reader.css # R6–R8: integrar segmentos, botón Genius por párrafo, margen, toggle *Hide/Show marks* y drawer

backend/tests/test_annotations_domain.py             # R1, R3–R4: TDD dominio puro UTF-16, surrogates, invariante highlight/note, ownership
backend/tests/test_annotations_api.py                # R1–R5: tests API + negativos seguridad (401/403 CSRF/ownership/suspended, 404, 409, 422 mass assignment/offsets, 503)
backend/tests/integration/test_annotations.py & test_initial_schema.py # R1–R5: integración PostgreSQL real, migración 0004 (re-creación tras soft-delete) y ajuste de test de esquema
scripts/verify.sh                                    # R2: comprobar `GET /api/v1/books/.../chapters/1/annotations` -> 200 en `stack`
```

## Decisiones clave (alternativa descartada entre corchetes)
1. **Migración Alembic `0004` a índice único parcial `WHERE deleted_at IS NULL`** [reactivar fila soft-deleted]: permite volver a anotar un rango borrado creando una fila limpia sin resucitar hilos de comentarios futuros (Spec 009).
2. **Segmentación *sweep-line* UTF-16 pura en `ParagraphBlock`** [envolver rangos anidados con `Range.surroundContents`]: garantiza `textContent` 1:1 inmutable y selecciones precisas incluso sobre pasajes con varios subrayados solapados.
3. **Derivación server-side de `selected_text` desde UTF-16 en PostgreSQL** [guardar `selected_text` del cliente]: impide suplantación de citas o desincronización con el texto canónico.
4. **Margen de escritorio limitado a 2 notas por página + drawer contextual; móvil con botón discreto estilo Genius + *Bottom Sheet*** [scroll infinito en el margen]: mantiene el libro legible sin importar cuántos lectores anoten un mismo pasaje.
5. **Endpoint público de anotaciones del capítulo sin acoplarse a la sesión** [endpoint autenticado o personalizado]: mantiene la lectura pública rápida/cacheable mientras `PATCH`/`DELETE` siempre verifican ownership real en PostgreSQL.

## Estrategia de verificación
- Backend offline (TDD dominio + negativos API/seguridad): `cd backend && ruff check . && pytest -q`.
- Frontend (algoritmos UTF-16/sweep-line + cliente + lint/typecheck/build): `cd frontend && pnpm run lint && pnpm run typecheck && node --test && pnpm run build`.
- Suite espejo CI (incluye migración `0004` `upgrade → downgrade → upgrade`, integración PostgreSQL real y smoke de `/annotations` en `stack`): `./scripts/verify.sh all`.
- Comprobación en vivo (`docker compose up -d --build --wait`): crear `highlight` y `note`, verificar margen desktop y *Bottom Sheet* móvil, editar/promocionar/borrar y toggle de marcas.

## Checklist de bloques
1. [x] **Migración `0004` y dominio puro UTF-16 — TDD (`R1, R3–R5`):** crear migración `0004`, actualizar `test_initial_schema.py`, escribir `test_annotations_domain.py` e implementar `domain/annotations.py`.
2. [x] **Repositorio PostgreSQL, servicio y API `/api/v1/annotations` + seguridad (`R1–R5`):** implementar `annotation_repository.py`, `annotation_service.py`, `api/annotations.py`, registrar errores/router y pasar `test_annotations_api.py`.
3. [x] **Algoritmos puros frontend UTF-16 y cliente API — TDD (`R2–R7`):** implementar `lib/api/annotations.ts`, `features/annotations/segments.ts`, `selection.ts` y sus tests `node --test`.
4. [x] **UI de lectura colaborativa en `Book Mode` y `Scroll Mode` (`R6–R8`):** integrar `ParagraphBlock` segmentado, `AnnotationToolbar`, `MarginNotes` (máx. 2/página + `+N more`), marcador Genius + `AnnotationDrawer` (*Bottom Sheet* móvil), toggle *Hide/Show marks* y estilos WCAG AA.
5. [x] **Integración real y verificación completa (`R1–R8`):** añadir `tests/integration/test_annotations.py`, ampliar `scripts/verify.sh`, pasar `./scripts/verify.sh all` y probar el flujo real en Compose.
