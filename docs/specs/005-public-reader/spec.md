# Spec 005 — Experiencia de lectura pública (Reader UI)
Estado: implementada

## Objetivo
Reemplazar la página provisional del frontend por una experiencia de lectura literaria pública y anónima para *The Fall of the House of Usher*, consumiendo la API `/api/v1/books*` de la Spec 004.

El producto exige que cualquier lector pueda abrir el libro sin crear cuenta y leer cómodamente tanto en escritorio (*Book Mode* con márgenes reales y *Scroll Mode*) como en móvil (*Scroll Mode*), conservando la fidelidad 1:1 del texto canónico en el DOM para las futuras anotaciones UTF-16.

## Requisitos verificables
- **R1 (Portada / biblioteca pública en `/`):** Al abrir `/`, la aplicación consulta `GET /api/v1/books` y presenta una vista literaria sobria (sin estética SaaS ni tarjetas genéricas) centrada en los libros publicados —inicialmente *The Fall of the House of Usher* de Edgar Allan Poe— con acción clara *Open book* (o *Continue reading* si existe una `Reading Position` local para ese libro) que navega a `/books/{slug}`.
- **R2 (Ruta directa de lectura `/books/{slug}`):** Navegar directamente a `/books/{slug}` (incluido recargar la página en esa URL) consulta `GET /api/v1/books/{slug}` y `GET /api/v1/books/{slug}/chapters/{chapter_number}` y abre el libro sin pasos intermedios ni autenticación, ofreciendo un enlace discreto de vuelta a la biblioteca (`/`).
- **R3 (Conectividad *same-origin* en desarrollo):** El frontend realiza todas sus peticiones a rutas relativas `/api/v1/...`. El servidor de desarrollo proxea `/api` hacia el backend sin habilitar CORS en FastAPI, manteniendo paridad exacta con el proxy inverso de producción.
- **R4 (Fidelidad 1:1 del texto canónico en el DOM):** Todo fragmento de texto renderizado mantiene correspondencia exacta 1:1 con `paragraphs.text` sin insertar ni eliminar caracteres. En *Scroll Mode* cada `Paragraph` se renderiza íntegro en un único nodo DOM (`data-paragraph-id`, `data-paragraph-position`). En *Book Mode*, cuando un párrafo excede el alto útil de una página, puede continuar en la página siguiente mediante fragmentos contiguos cortados en frontera de palabra o salto de línea e identificados con sus offsets UTF-16 exactos (`data-start-offset`, `data-end-offset`). Los bloques con saltos de línea `\n` preservan visualmente sus saltos de verso 1:1.
- **R5 (*Book Mode* en escritorio):** En pantallas de escritorio (`>= 1024px`), el modo por defecto presenta un pliego de doble página encajado en el viewport (`100dvh`, sin scroll exterior de página ni barras de scroll dentro de las páginas del libro), sobre una mesa de lectura oscura, con papel de trapo envejecido, tinta hierro-agalla, lomo central sutil y márgenes exteriores generosos preparados para futuras *marginalia*.
  - La paginación se deriva dinámicamente en el cliente a partir de las dimensiones reales de la página y de los párrafos canónicos, sin persistir coordenadas ni números de página.
  - Permite avanzar y retroceder pliegos mediante botones accesibles y teclado (`ArrowLeft` / `ArrowRight`) y muestra un indicador sobrio de progreso/pliego.
- **R6 (*Scroll Mode* en móvil y escritorio):** En pantallas estrechas (`< 1024px`) la lectura usa automáticamente *Scroll Mode* continuo sobre papel cálido sin margen lateral persistente. En escritorio, el lector puede alternar libremente entre *Book Mode* y *Scroll Mode* desde un control discreto.
- **R7 (Preservación de `Reading Position` canónica):**
  - La ubicación de lectura se representa siempre como `(bookVersionId, chapterNumber, paragraphId)`, nunca mediante números de página ni píxeles.
  - Al alternar entre *Book Mode* y *Scroll Mode* o al cambiar el tamaño de la ventana, el lector permanece anclado al mismo `paragraphId` canónico.
  - La preferencia de modo (`book` | `scroll`) y la última `Reading Position` por `slug` se guardan localmente en `localStorage` (sin almacenar nunca secretos ni tokens) para retomar la lectura al recargar o al pulsar *Continue reading* desde `/`.
- **R8 (Tipografía literaria offline y dirección visual):** La interfaz usa una tipografía serif literaria auto-hospedada empaquetada en build (sin llamadas a CDNs externos en runtime), medida editorial confortable (`< 80` caracteres por línea), jerarquía tipográfica clara para título, epígrafe, prosa, estrofas en verso y nota al pie de Poe, foco visible de teclado y respeto a `prefers-reduced-motion`. Todos los textos visibles de la interfaz están en inglés.
- **R9 (Estados de carga, vacío, `404` y error recuperable):**
  - Mientras cargan los datos se muestra un estado de carga sobrio y accesible.
  - Si `/books/{slug}` responde `404` (`book_not_found`) o se visita una ruta inexistente, se muestra una vista clara (*Book not found* / *Page not found*) con enlace directo a la biblioteca (`/`).
  - Si falla la red o el backend responde `5xx` (`service_unavailable` / `internal_error`), se muestra un mensaje claro en inglés con botón *Retry* que reintenta la petición sin recargar la página.

## Casos límite y reglas de error
- **`localStorage` inaccesible o corrupto:** Si el navegador bloquea `localStorage` (modo privado estricto) o contiene JSON inválido / esquema inesperado, la aplicación degrada sin lanzar errores y arranca desde el primer párrafo en el modo por defecto.
- **`Reading Position` obsoleta tras nueva `BookVersion`:** Si la posición guardada apunta a un `bookVersionId` distinto o a un `paragraphId` inexistente en el capítulo cargado, se descarta silenciosamente y se inicia en el primer párrafo.
- **Párrafos largos en *Book Mode*:** Un párrafo más extenso que el alto útil de la página (p. ej. el primer párrafo narrativo de *Usher*, 2.307 caracteres) fluye de forma natural a la página siguiente en frontera de palabra mediante fragmentos UTF-16 (`data-start-offset`/`data-end-offset`), sin sangría inicial en la continuación, sin truncar texto y sin mostrar scrollbars dentro del libro ni en el viewport.
- **Redimensionado entre escritorio y móvil:** Al reducir la ventana por debajo de `1024px`, la vista pasa automáticamente a *Scroll Mode* manteniendo el `paragraphId` actual; al volver a `>= 1024px`, respeta la preferencia de modo del lector.
- **Recarga directa en `/books/{slug}` y navegación del navegador:** Los botones *Atrás* y *Adelante* del navegador (`popstate`) actualizan correctamente entre `/` y `/books/{slug}`, y recargar `/books/{slug}` sirve el lector (SPA fallback).
- **Caché de cliente en memoria:** Reabrir un libro ya consultado en la misma sesión reutiliza los datos en memoria sin parpadeos innecesarios, preservando un botón de reintento efectivo tras errores previos.

## Fuera de alcance
- Anotaciones, subrayados (*Highlights* / *Notes*), selección de texto interactiva, *Annotation Toolbar*, *Bottom Sheet*, *Annotation Density* y *Page Wear*.
- Comentarios, respuestas e hilos de discusión.
- Autenticación OIDC con Keycloak, sesiones, perfiles de lector y personalización de tipografía/tinta/textura por usuario.
- Persistencia server-side del progreso de lectura (`reading_progress`).
- Búsqueda de texto completo, marcadores múltiples o soporte de múltiples capítulos con selector avanzado (el modelo de cliente soporta capítulos ordenados del libro, pero la UI inicial abre el capítulo activo sin añadir chrome innecesario para una obra de 1 capítulo).
- Cambios en el backend FastAPI o en el esquema de base de datos.

## Criterios de finalización
- [x] Al abrir `http://localhost:5173/` sin cuenta se muestra la portada/biblioteca literaria cargada desde `/api/v1/books` con *The Fall of the House of Usher* y acción *Open book* / *Continue reading*.
- [x] En `/books/the-fall-of-the-house-of-usher` el relato completo (51 párrafos, epígrafe, prosa, 6 estrofas de *The Haunted Palace*, versos del *Mad Trist* y nota al pie) se lee cómodamente en *Book Mode* (doble página con márgenes reales y teclado `←`/`→`) y en *Scroll Mode* (móvil y alternador escritorio), manteniendo la fidelidad 1:1 del texto por `paragraph.id`.
- [x] Alternar *Book Mode* ↔ *Scroll Mode* y recargar la página conserva la `Reading Position` canónica vía `localStorage` (y degrada sin errores si `localStorage` está bloqueado o corrupto).
- [x] Tests unitarios con `node --test` cubren cliente HTTP (éxito, caché en memoria, `404`/`503`/error de red), router, paginador determinista de *Book Mode* (incluidos párrafos largos y anclaje por `paragraphId`), clasificación de bloques literarios y persistencia segura de `Reading Position`.
- [x] `cd frontend && npm run lint && npm run typecheck && node --test && npm run build` y `./scripts/verify.sh all` (incluyendo comprobación del proxy `/api/v1/books` desde el contenedor `frontend`) pasan en verde.
