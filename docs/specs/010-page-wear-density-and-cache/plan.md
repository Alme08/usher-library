# Plan — Spec 010: Page Wear, densidad colectiva y caché derivada en Redis

Plan de `docs/specs/010-page-wear-density-and-cache/spec.md` (implementada). Sin migraciones Alembic, sin nuevas dependencias ni nuevos endpoints públicos.

## Archivos afectados
```text
# Backend — caché derivada fail-open en Redis
backend/app/core/config.py                           # R5: TTLs configurables (`styles_cache_ttl_seconds=300`, `public_profile_cache_ttl_seconds=120`, `annotations_cache_ttl_seconds=60`)
backend/app/infrastructure/public_cache.py           # R5–R6: adaptador `RedisPublicReadCache` fail-open (styles, public profile por username, anotaciones de capítulo versionadas por generación `INCR`, limpieza en `close()`)
backend/app/application/reader_profile_service.py    # R5–R6: puerto opcional `PublicProfileCachePort` en `list_active_styles`, `get_public_profile` e invalidación en `update_my_profile` (old/new username + generación de anotaciones)
backend/app/application/annotation_service.py        # R5–R6: puerto opcional `ChapterAnnotationsCachePort` en `list_chapter_annotations` e invalidación en create/update/delete
backend/app/application/comment_service.py           # R6: invalidación best-effort de generación de anotaciones al crear o borrar comentarios (cambia `comment_count`)
backend/app/api/{styles,users,annotations,comments}.py & main.py # R5–R6: cableado compartido de `RedisPublicReadCache` en `app.state.public_cache` y cierre ordenado en `_lifespan`

# Frontend — Page Wear y densidad colectiva
frontend/src/features/annotations/pageWear.ts & pageWear.test.ts # R1, R3: cálculo puro de `computePageWearLevel` (niveles 0–3 ponderados por lectores únicos), agregación por página/párrafo y resumen de lectores únicos
frontend/src/features/annotations/segments.ts & segments.test.ts # R3: `densityLevel` por lectores únicos cubriendo cada tramo + exposición de `uniqueReaderCount`
frontend/src/features/reader/BookSpread.tsx          # R1–R2, R4: calcular y aplicar `data-wear="0..3"` por página (verso/recto independientes), respetando `showMarks`
frontend/src/features/reader/ScrollReader.tsx        # R1–R4: aplicar `data-wear="0..3"` y `data-collective-density` en párrafos de Scroll Mode, respetando `showMarks`
frontend/src/features/annotations/AnnotationDrawer.tsx # R3: mostrar resumen discreto en cabecera (`N marks · M readers`)
frontend/src/styles/reader.css                       # R2–R4: pátina cálida sutil en borde/esquina de Book Mode, aura lateral en Scroll Mode y pulso sutil de densidad colectiva (WCAG AA en las 4 texturas)

# Tests
backend/tests/test_public_cache.py                   # R5–R6: tests unitarios/API de cache hit/miss, invalidación tras mutaciones (anotaciones, comentarios, perfil/username), ETag/304, no-cacheo de 404/privados y fail-open
backend/tests/integration/test_public_cache.py       # R5–R6: integración real PostgreSQL + Redis (cache hit, invalidación inmediata tras CRUD real y recuperación sin Redis)
```

## Decisiones clave (alternativa descartada entre corchetes)
1. **Generación global `INCR usher:cache:annotations:gen` para invalidar anotaciones de capítulo** [`KEYS`/`SCAN` por patrón o mapear cada `comment_id → chapter`]: es `O(1)`, nunca bloquea Redis, y cubre en una sola operación tanto cambios en anotaciones/comentarios como cambios de estilo o `display_name` de un lector que afecten a varios capítulos.
2. **Un único adaptador `RedisPublicReadCache` compartido en `app.state` y cerrado en `_lifespan`** [un cliente Redis por servicio]: reutiliza pool de conexiones, centraliza serialización/errores *fail-open* y mantiene los servicios desacoplados mediante `Protocol`.
3. **Cálculo de *Page Wear* y densidad colectiva 100% derivado en frontend desde anotaciones de capítulo** [endpoint extra de métricas o tabla de estadísticas]: cumple la invariante de `database.md` (sin estado visual ni contadores de visitas en BD) y evita consultas extra por página.
4. **Estilos de *Page Wear* con gradientes radiales/lineales muy tenues (`rgba` cálidos) en bordes/esquina sin opacar el texto** [filtros CSS globales o imágenes pesadas]: cero peso de red, contraste WCAG AA garantizado sobre las 4 *paper textures* y desactivación limpia con *Hide marks*.

## Estrategia de verificación
- Frontend: `cd frontend && pnpm run lint && pnpm run typecheck && node --test && pnpm run build`.
- Backend offline: `cd backend && ruff check . && pytest -q`.
- Suite espejo CI (incluye integración PostgreSQL + Redis reales): `./scripts/verify.sh all`.
- Comprobación en vivo (`docker compose up -d --build --wait`): revisar *Page Wear* en Book Mode y Scroll Mode con las 4 texturas, verificar *Hide marks*, y comprobar hit/invalidación en Redis.

## Checklist de bloques
1. [x] **Lógica pura frontend de *Page Wear* y densidad por lectores únicos — TDD (`R1, R3`):** crear `pageWear.ts` + `pageWear.test.ts` y actualizar `segments.ts` + `segments.test.ts`.
2. [x] **Integración UI de *Page Wear*, densidad colectiva y *Hide marks* (`R2–R4`):** conectar `BookSpread.tsx`, `ScrollReader.tsx`, `AnnotationDrawer.tsx` y estilos editoriales en `reader.css`.
3. [x] **Caché derivada *fail-open* en Redis + tests offline (`R5–R6`):** implementar `public_cache.py`, ampliar `config.py`, cablear servicios/routers/`main.py` y cubrir con `test_public_cache.py`.
4. [x] **Integración real PostgreSQL+Redis y verificación completa (`R1–R6`):** añadir `tests/integration/test_public_cache.py`, pasar `./scripts/verify.sh all` y verificar visualmente en Compose.
