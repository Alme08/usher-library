# Spec 004 — Contenido canónico del libro y API pública de lectura
Estado: implementada

## Objetivo
Incorporar el *Source Text* de *The Fall of the House of Usher* (Edgar Allan Poe) al repositorio, construir el pipeline determinista de normalización e ingesta hacia PostgreSQL y exponer la primera superficie pública de lectura (`/api/v1`) sin requerir autenticación.

El libro es el centro de la experiencia y todo lo posterior (interfaz de lectura, validación de rangos UTF-16 de anotaciones, comentarios y densidad) depende de contar con un *Canonical Text* inmutable, versionado y consultable por HTTP. La interfaz visual de lectura en React se construirá sobre este contrato en la Spec 005.

## Requisitos verificables
- **R1 (Fuente offline versionada):** El repositorio incluye bajo `content/` el texto plano UTF-8 original de Project Gutenberg (`#932`, *The Fall of the House of Usher*) junto con un manifiesto de metadatos canónicos (`slug`, `title`, `author`, `source_name`, `source_url`, `license`). El entorno y la ingesta operan 100 % offline, sin descargas de red en arranque ni en tests.
- **R2 (Normalización determinista 1:1 con UTF-16):** La lógica de dominio (independiente de framework, base de datos y caché) transforma el texto fuente de Project Gutenberg en texto plano canónico aplicando de forma determinista:
  - recorte del encabezado y pie de Project Gutenberg (`*** START ... ***` / `*** END ... ***`) y de las líneas de título/autor redundantes del encabezado de la obra;
  - normalización de saltos de línea (`\r\n` → `\n`) y Unicode NFC;
  - despliegue de saltos de línea duros dentro de párrafos de prosa (uniéndolos con un único espacio y colapsando espacios redundantes);
  - preservación de saltos de línea `\n` dentro de bloques de verso (el epígrafe de *De Béranger* y cada estrofa del poema *The Haunted Palace*), eliminando sangrías artificiales;
  - limpieza de marcadores tipográficos crudos de Gutenberg (`_..._` de cursivas y `--` → `—`) para que `paragraphs.text` coincida 1:1 carácter a carácter con el texto visible sobre el que se medirán los futuros offsets UTF-16.
- **R3 (Estructura canónica `Chapter` y `Paragraph`):** *The Fall of the House of Usher* se segmenta en un único `Chapter` (`chapter_number = 1`, `position = 1`, `title = "The Fall of the House of Usher"`) y una secuencia ordenada de `Paragraph` (`position = 1..N`) en texto plano puro (sin HTML), no vacíos, que preservan íntegramente el relato desde el epígrafe hasta la frase final.
- **R4 (Hashes deterministas de integridad):** Cada `Paragraph` almacena el SHA-256 hexadecimal (64 caracteres) de su `text` (`text_hash`), y cada `BookVersion` almacena un SHA-256 hexadecimal (`content_hash`) calculado de forma determinista sobre el conjunto ordenado de capítulos y párrafos normalizados. Dos ejecuciones sobre la misma fuente producen hashes idénticos; cualquier cambio de carácter produce un `content_hash` distinto.
- **R5 (Ingesta atómica, idempotente e inmutable):**
  - Sobre una base de datos sin versión publicada para el `slug`, la ingesta crea (o reutiliza) el `Book` e inserta en una única transacción atómica `BookVersion` (`version_number = 1`, `status = 'published'`, `published_at` en UTC), su `Chapter` y todos sus `Paragraph`.
  - Si ya existe una versión `published` con el mismo `content_hash`, la ingesta termina sin errores como *no-op* sin duplicar ni modificar registros.
  - Ninguna operación modifica ni sobrescribe en sitio una `BookVersion` publicada ni sus `Chapter` o `Paragraph`.
- **R6 (CLI explícito y auto-ingesta segura al arranque):**
  - Existe un comando CLI invocable manualmente para ejecutar la ingesta idempotente y, mediante una opción explícita de publicación de nueva versión, insertar `version_number + 1` en estado `published` y pasar la versión `published` previa a `archived` dentro de la misma transacción.
  - Al arrancar el backend, inmediatamente después de las migraciones, se ejecuta la comprobación/ingesta automática: publica `v1` si no existe versión publicada, hace *no-op* si el `content_hash` coincide, y **aborta el arranque con código de salida distinto de cero y mensaje accionable** si el `content_hash` calculado difiere de la versión `published` existente (evitando publicar o mutar contenido en silencio).
- **R7 (Catálogo público `GET /api/v1/books`):** Endpoint público (sin autenticación) que devuelve los libros que tienen una `BookVersion` en estado `published`, ordenados de forma determinista por `slug`, con metadatos (`id`, `slug`, `title`, `author`, `source_name`, `source_url`, `license`) y resumen de su versión publicada activa (`id`, `version_number`, `content_hash`, `published_at`).
- **R8 (Detalle de libro `GET /api/v1/books/{slug}`):** Endpoint público que devuelve los metadatos del libro, su `BookVersion` publicada activa y la lista ordenada por `position` de sus `chapters` (`id`, `chapter_number`, `title`, `position`, `paragraph_count`).
- **R9 (Lectura de capítulo `GET /api/v1/books/{slug}/chapters/{chapter_number}`):** Endpoint público que devuelve el `book_slug`, `book_version_id`, los datos del capítulo (`id`, `chapter_number`, `title`, `position`) y la lista ordenada por `position` de sus `paragraphs` (`id`, `position`, `text`).
- **R10 (Aislamiento de versiones no publicadas):** Ningún endpoint público expone versiones `draft` ni `archived`, ni libros que carezcan de versión `published` (responden `404`).
- **R11 (Caché HTTP y Redis *fail-open*):**
  - Las respuestas `200` de `/api/v1/books*` incluyen `ETag` derivado del estado publicado (`content_hash`) y cabecera `Cache-Control` pública. Si el cliente envía `If-None-Match` coincidente, el servidor responde `304 Not Modified` sin cuerpo manteniendo `ETag` y `Cache-Control`.
  - Las lecturas públicas consultan una caché *read-through* en Redis antes de ir a PostgreSQL y almacenan el resultado en caché tras un *miss*. Si Redis no está disponible, falla o devuelve datos inválidos, la petición continúa de forma transparente contra PostgreSQL sin degradar el código HTTP (*fail-open*).
- **R12 (Contrato uniforme de errores HTTP):** Toda respuesta de error (`4xx`/`5xx`) en `/api/v1` devuelve el sobre JSON `{"error": {"code": "<snake_case>", "message": "<texto en inglés>"}}` con códigos estables (`book_not_found`, `chapter_not_found`, `validation_error`, `service_unavailable`, `internal_error`), sin incluir *stack traces*, SQL ni secretos.

## Casos límite y reglas de error
- **Fuente ausente o inválida:** Si falta el manifiesto, falta el archivo de texto, el manifiesto incumple campos requeridos o el texto carece de delimitadores válidos de Project Gutenberg (o resulta en 0 párrafos), la ingesta falla con error claro y no deja filas parciales en PostgreSQL.
- **Publicación explícita redundante:** Invocar el CLI con la opción de publicar nueva versión cuando el `content_hash` ya coincide con la versión `published` activa es un *no-op* (no crea una versión duplicada).
- **Divergencia de `content_hash` en arranque:** Si el texto normalizado difiere de la versión `published` actual en BD, el arranque se detiene antes de levantar el servidor HTTP e informa del conflicto y del comando CLI para publicar nueva versión.
- **Re-ingesta repetida:** Ejecutar el arranque o el CLI varias veces consecutivas con el mismo contenido mantiene exactamente 1 libro, 1 versión publicada, 1 capítulo y `N` párrafos con los mismos UUIDs.
- **Recurso inexistente o parámetro inválido:** `slug` inexistente o sin versión `published` → `404` (`book_not_found`); `chapter_number` inexistente en la versión publicada activa → `404` (`chapter_not_found`); `chapter_number` no entero o `<= 0` → `422` (`validation_error`).
- **Caída de Redis en lectura pública:** Con Redis apagado o lanzando error de conexión/timeout, `GET /api/v1/books`, `GET /api/v1/books/{slug}` y `GET /api/v1/books/{slug}/chapters/{chapter_number}` siguen devolviendo `200` (o `304`) desde PostgreSQL.
- **Caída de PostgreSQL en lectura pública (sin hit de caché):** La API devuelve `503` con `{"error": {"code": "service_unavailable", ...}}` sin filtrar trazas ni fabricar datos.
- **Inmutabilidad del contenido publicado:** Los endpoints de `/api/v1/books*` son estrictamente de solo lectura (`GET`); los métodos mutadores responden `405`.

## Fuera de alcance
- Interfaz de lectura en `frontend/` (*Scroll Mode*, *Book Mode*, tipografía, estilos o configuración de CORS/proxy de desarrollo): Spec 005.
- Anotaciones, subrayados, comentarios, respuestas y densidad de anotaciones.
- Autenticación OIDC con Keycloak, sesiones, usuarios y tablas de estilos de referencia.
- Endpoints HTTP de escritura/administración para subir libros o publicar versiones.
- Rutas de lectura por versión explícita (`/versions/{version_number}/...`).
- Cambios en el esquema de base de datos (nuevas migraciones Alembic) o incorporación de nuevas dependencias o servicios de infraestructura.

## Criterios de finalización
- [x] `content/the-fall-of-the-house-of-usher/` contiene el texto original de Project Gutenberg (`#932`) y `book.json`, y el normalizador de dominio extrae el relato completo con epígrafe, prosa y estrofas de *The Haunted Palace* intactas, sin marcadores crudos (`_..._`, `--`) ni HTML.
- [x] Tests unitarios offline (escritos primero en lógica de dominio) validan normalización, preservación de versos, determinismo de SHA-256, decisión de ingesta (`publish_initial` / `skip` / `abort_drift` / `publish_new_version`) y contratos/errores/caché HTTP y *fail-open* de Redis.
- [x] Tests de integración contra PostgreSQL y Redis reales validan ingesta atómica, idempotencia, publicación explícita de `v2` archivando `v1`, aislamiento de `draft`/`archived`, lectura HTTP de los 3 endpoints, `ETag`/`304` y degradación *fail-open* con Redis caído.
- [x] `docker compose up -d --wait` levanta el entorno con el libro ya ingestado automáticamente y consultable en `/api/v1/books/the-fall-of-the-house-of-usher/chapters/1`.
- [x] `./scripts/verify.sh all` finaliza en verde (4/4 secciones) sin romper el aislamiento del entorno de desarrollo.
