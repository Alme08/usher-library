# Plan — Spec 009: Comentarios sobre anotaciones

Plan de `docs/specs/009-comments/spec.md` (implementada). Sin migraciones Alembic nuevas ni nuevas dependencias; reutiliza la tabla `comments` (`0002_annotations_and_comments` + FK a `users` en `0003_users_styles_audit`).

## Archivos afectados
```text
backend/app/domain/comments.py                       # R1–R2, R5–R6: modelos puros (`RawCommentRow`, `CommentItem`), validación de `body` (1..2000 sin HTML), proyección plana ordenada de comentarios visibles y reglas de ownership
backend/app/application/comment_service.py           # R1–R2, R4–R6: casos de uso `list_annotation_comments`, `create_comment`, `update_comment`, `delete_comment` + auditoría
backend/app/infrastructure/comment_repository.py     # R1–R6: SQLAlchemy Core async sobre `comments` + JOIN `users`/`ink_styles`, validación de anotación activa y `audit_events`
backend/app/infrastructure/annotation_repository.py  # R3: subconsulta agregada `comment_count` de comentarios visibles de primer nivel en `list_chapter_annotations` (sin N+1)
backend/app/domain/annotations.py & api/annotations.py # R3: exponer `comment_count: int = 0` en `AnnotationRecord` y `AnnotationResponse`
backend/app/api/comments.py                          # R2, R4–R6: `GET/POST /api/v1/annotations/{id}/comments`, `PATCH/DELETE /api/v1/comments/{id}` con CSRF y Pydantic `extra="forbid"`
backend/app/api/errors.py & main.py                  # R1–R6: handlers (`comment_not_found`, `validation_error`, `service_unavailable`) y montaje de `comments_router`

frontend/src/lib/api/annotations.ts                  # R3: incluir `comment_count` en `AnnotationItem`
frontend/src/lib/api/comments.ts & comments.test.ts  # R2, R4–R6: cliente tipado CRUD plano con `X-CSRF-Token` y tests `node --test`
frontend/src/features/annotations/CommentThread.tsx  # R7: conversación plana en EB Garamond con acento `ink_style`, compositor de comentario, Edit, Remove y CTA anónimo
frontend/src/features/annotations/AnnotationDrawer.tsx & MarginNotes.tsx & useChapterAnnotations.ts # R3, R7: integrar `CommentThread`, contador discreto en margen/drawer y actualización reactiva de `comment_count`
frontend/src/features/reader/{ReaderView,ScrollReader}.tsx & styles/reader.css # R7: pasar callback `onCommentCountDelta` y estilos editoriales sobrios (desktop + Bottom Sheet móvil)

backend/tests/test_comments_domain.py                # R1–R2, R5–R6: TDD dominio puro (validación `body`, proyección plana visible, ownership)
backend/tests/test_comments_api.py                   # R1–R6: tests API + negativos seguridad (rechazo de `parent_comment_id`/mass assignment 422, 401/403 CSRF/ownership, 404, hidden/suspended, 503)
backend/tests/integration/test_comments.py           # R1–R6: integración real PostgreSQL (CRUD, ocultación tras soft-delete/hidden/suspended, `comment_count` agregado y `audit_events`)
scripts/verify.sh                                    # R2: validar que `/annotations` incluye `comment_count` en `stack`
```

## Decisiones clave (alternativa descartada entre corchetes)
1. **Un solo nivel plano sobre la anotación (`Annotation → Comment`)** [sub-respuestas `Comment → Reply` con *placeholders*]: la anotación ya actúa como hilo principal; mantener comentarios planos evita sangrías estrechas, exceso de botones (`Reply`) y densidad visual de foro en el panel lateral y *Bottom Sheet*, conservando la columna `parent_comment_id` intacta en PostgreSQL sin migración.
2. **Subconsulta SQL agregada para `comment_count` en `list_chapter_annotations`** [contar por cada anotación en bucle]: evita N+1 queries en capítulos con decenas de anotaciones.
3. **Tipografía editorial (`EB Garamond`) + borde fino en `ink_style` para comentarios** [usar `handwriting_font` en toda la conversación]: mantiene legibilidad prolongada reservando la caligrafía manuscrita para la nota del margen.

## Estrategia de verificación
- Backend offline (TDD dominio + negativos API/seguridad): `cd backend && ruff check . && pytest -q`.
- Frontend: `cd frontend && pnpm run lint && pnpm run typecheck && node --test && pnpm run build`.
- Suite espejo CI (incluye integración PostgreSQL real de comentarios y verificación en `stack`): `./scripts/verify.sh all`.
- Comprobación en vivo (`docker compose up -d --build --wait`): comentar sobre una anotación, editar, borrar y comprobar actualización de `comment_count`.

## Checklist de bloques
1. [x] **Dominio puro de comentarios — TDD (`R1–R2, R5–R6`):** `test_comments_domain.py` y `domain/comments.py` (validación `body`, proyección plana ordenada, ownership).
2. [x] **Repositorio PostgreSQL, `comment_count`, servicio y API `/comments` + seguridad (`R1–R6`):** `comment_repository.py`, `comment_service.py`, `api/comments.py`, `comment_count` en anotaciones y `test_comments_api.py`.
3. [x] **Cliente frontend y componente `CommentThread` (`R3, R7`):** `lib/api/comments.ts` + tests, `CommentThread.tsx`, integración en `AnnotationDrawer`, `MarginNotes`, `ScrollReader` y `reader.css` sincronizando `comment_count`.
4. [x] **Integración real y verificación completa (`R1–R7`):** `tests/integration/test_comments.py`, `scripts/verify.sh`, `./scripts/verify.sh all` y comprobación en Compose.
