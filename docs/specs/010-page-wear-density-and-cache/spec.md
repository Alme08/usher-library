# Spec 010 — Page Wear, densidad colectiva y caché derivada en Redis
Estado: implementada

## Objetivo
Completar la dimensión visual y de rendimiento de la lectura compartida: hacer perceptible el paso acumulado de otros lectores mediante **Page Wear** sutil y una **densidad colectiva (*The Collective Mark*)** resistente al auto-solapamiento, respaldado por **caché derivada *fail-open* en Redis** para anotaciones de capítulo, catálogo de estilos y perfiles públicos, sin alterar el modelo canónico en PostgreSQL ni comprometer la legibilidad.

## Requisitos verificables
- **R1 (Cálculo derivado de *Page Wear* ponderado por lectores únicos):**
  - El nivel de desgaste de una página (Book Mode) o párrafo (Scroll Mode) es un valor puramente derivado en frontend (`0 | 1 | 2 | 3`), nunca persistido en base de datos ni vinculado a coordenadas DOM.
  - Se calcula a partir de la actividad colectiva visible que intersecta la página o párrafo: número de lectores únicos (autores distintos de anotaciones), total de anotaciones y suma de comentarios visibles (`comment_count`).
  - Un único lector nunca puede llevar una página o párrafo más allá de nivel `1`; el nivel `2` exige al menos 2 lectores distintos con actividad acumulada y el nivel `3` exige al menos 3 lectores distintos con actividad sostenida.
- **R2 (Presentación editorial sutil de *Page Wear* en ambos modos):**
  - **Book Mode:** cada página del pliego (verso y recto de forma independiente) refleja su nivel de desgaste con una pátina cálida muy sutil en el borde exterior y esquina inferior (zona de paso de página) y levísima variación tonal del papel, compatible con las 4 *paper textures* existentes.
  - **Scroll Mode:** los párrafos con actividad colectiva muestran un aura/pátina lateral discreta acorde a su nivel (`1–3`) sin desplazar la columna de lectura ni competir con el texto.
  - El contraste texto/fondo mantiene cumplimiento WCAG AA en todos los niveles y texturas, respetando `prefers-reduced-motion`.
- **R3 (Densidad colectiva por lectores únicos y resumen en el drawer):**
  - La densidad de cada segmento subrayado (`densityLevel: 0 | 1 | 2 | 3`) se calcula por **lectores únicos** cubriendo ese tramo de texto (evitando que múltiples subrayados del mismo lector inflen la intensidad colectiva).
  - Los pasajes/párrafos con densidad colectiva alta (`>= 2` lectores) muestran un pulso editorial sutil en el borde lateral, y la cabecera del panel/drawer de anotaciones muestra un resumen discreto de actividad colectiva (p. ej. `4 marks · 3 readers`).
- **R4 (Modo edición limpia con «Hide marks»):**
  - Cuando el lector activa *Hide marks*, se ocultan simultáneamente subrayados, marginalia, pulso lateral de densidad y *Page Wear*, ofreciendo una página completamente limpia; al pulsar *Show marks* se restauran todos juntos.
- **R5 (Caché derivada *fail-open* en Redis para lecturas públicas):**
  - Se incorpora caché de lectura *fail-open* en Redis (nunca fuente de verdad) para:
    - `GET /api/v1/styles` (TTL configurable, 300s por defecto), preservando `ETag` y `304 Not Modified`.
    - `GET /api/v1/users/{username}` (TTL configurable, 120s por defecto), exponiendo únicamente identidad pública de usuarios activos.
    - `GET /api/v1/books/{slug}/chapters/{chapter_number}/annotations` sin filtro `paragraph_id` (TTL corto configurable, 60s por defecto), versionada por generación para invalidación `O(1)` sin `KEYS`/`SCAN`.
  - Nunca se cachean respuestas privadas (`/auth/me`, `/users/me`), errores (`404`, `503`), usuarios `suspended` ni contenido borrado/oculto.
- **R6 (Invalidación inmediata y degradación segura ante caída de Redis):**
  - Las mutaciones confirmadas en PostgreSQL invalidan de forma *best-effort* las entradas afectadas:
    - Crear, editar o borrar una anotación, o crear o borrar un comentario → invalida la caché de anotaciones de capítulo (incrementando la generación).
    - Actualizar el perfil propio (`PATCH /api/v1/users/me`) → invalida la caché del perfil público (username anterior y nuevo) y la generación de anotaciones de capítulo para que el nuevo `display_name`, `handwriting_font` o `ink_style` se refleje al instante.
  - Ante cualquier fallo, timeout o payload corrupto en Redis durante lectura, escritura o invalidación, el sistema registra un aviso y responde consultando PostgreSQL directamente (*fail-open*), sin fallar la lectura pública ni revertir mutaciones ya confirmadas.

## Casos límite y reglas de error
- **Auto-solapamiento de un solo lector:** si un mismo lector crea varias anotaciones o comentarios en una misma página/pasaje, tanto la densidad del segmento como *Page Wear* quedan acotados a nivel `1` hasta que participen más lectores distintos.
- **Consultas filtradas por `paragraph_id` o `limit` no estándar:** pueden servirse directamente desde PostgreSQL o bajo clave separada sin contaminar la clave principal del capítulo.
- **Cambio de `username` en `PATCH /api/v1/users/me`:** se invalidan tanto el `username` anterior (para que pase a responder `404` inmediatamente) como el nuevo.
- **Redis caído o lento:** las lecturas públicas (`/styles`, `/users/{username}`, `/annotations`) siguen respondiendo `200` desde PostgreSQL y las mutaciones siguen completándose sin error `500`/`503` causado por caché (solo las sesiones autenticadas siguen siendo *fail-closed* según Spec 006).
- **Fallo de PostgreSQL con fallo o miss en Redis:** sigue respondiendo `503` (`service_unavailable`) sin fabricar datos.

## Fuera de alcance
- Persistencia de métricas de lectura, visitas anónimas o coordenadas de página en PostgreSQL.
- Panel administrativo de moderación (`ADMIN`), suspensión de usuarios o cola de moderación (Spec 011).
- Rate limiting en Redis, reverse proxy Caddy o cabeceras HTTP de producción (Spec 012).
- Sincronización en tiempo real por WebSocket / Redis Pub/Sub.
- Migraciones Alembic o nuevas dependencias de terceros.

## Criterios de finalización
- [x] Tests unitarios frontend (`node --test`) cubren cálculo puro de *Page Wear* (niveles `0–3`, tope anti-gaming de 1 lector, combinación de anotaciones + comentarios), densidad colectiva por lectores únicos en `segments.ts` y conteo de lectores únicos para el drawer.
- [x] Tests unitarios/API backend (offline) cubren hits/misses de caché para `/styles`, `/users/{username}` y `/annotations`, invalidación inmediata tras mutaciones (incluyendo cambio de `username` y edición de estilo), preservación de `ETag`/`304`, no-cacheo de `404`/datos privados y degradación *fail-open* ante fallo de Redis.
- [x] Tests de integración contra PostgreSQL y Redis reales validan round-trip de caché, invalidación O(1) tras mutación real y lectura correcta tras vaciado/fallo de caché.
- [x] `./scripts/verify.sh all` en verde (4/4 secciones) y comprobación visual en vivo en `docker compose up -d --build --wait` (Book Mode, Scroll Mode, 4 *paper textures* y toggle *Hide marks*).
