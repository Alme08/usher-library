# Plan — Spec 005: Experiencia de lectura pública (Reader UI)

Plan de `docs/specs/005-public-reader/spec.md` (implementada). Sin cambios en backend ni esquema BD; única adición en `frontend/package.json`: paquete de fuentes estáticas offline `@fontsource/eb-garamond`.

## Dirección visual y tokens
- **Paleta (*Usher* — mesa oscura + papel de trapo):** mesa `#191A1D`, papel `#EFEBE2`, borde/lomo `#E2DCD0`, tinta hierro-agalla `#1F1D19`, tinta secundaria `#5C574E`, acento editorial burdeos apagado `#6B3438`.
- **Tipografía:** `EB Garamond` auto-hospedada offline (`@fontsource/eb-garamond`, pesos 400/500/600 + itálica) para lectura y títulos; medidas `< 68ch`, `line-height: 1.65`, `white-space: pre-line` en versos para preservar `\n` 1:1.

## Archivos afectados
```text
frontend/package.json & package-lock.json     # R8: añadir `@fontsource/eb-garamond` (activos .woff2 offline)
frontend/vite.config.ts                       # R3: `server.proxy` de `/api` hacia `API_PROXY_TARGET`
frontend/index.html                           # R8: metadatos/título sobrio del documento

frontend/src/lib/api/books.ts                 # R1–R3, R9: tipos de contrato `/api/v1/books*`, cliente `fetch` con caché en memoria y errores tipados
frontend/src/lib/routing.ts                   # R1–R2, R9: parseo/construcción pura de rutas (`/` y `/books/:slug`)
frontend/src/features/reader/
  pagination.ts                               # R4–R5, R7: paginador determinista por párrafos completos, cálculo de pliegos y anclaje por `paragraphId`
  readingPosition.ts                          # R7: lectura/escritura segura en `localStorage` (modo + `{bookVersionId, chapterNumber, paragraphId}`)
  paragraphFormat.ts                          # R4, R8: clasificación visual pura (epígrafe, verso, nota al pie, prosa) sin mutar `paragraph.text`
  LibraryView.tsx                             # R1, R9: portada/biblioteca sobria con `Open book` / `Continue reading`
  ReaderView.tsx                              # R2, R4–R9: carga libro+capítulo, barra discreta, alternador modo, teclado `←`/`→` y estados de error
  BookSpread.tsx                              # R4–R5, R8: pliego de doble página sobre mesa oscura con márgenes reales reservados para marginalia
  ScrollReader.tsx                            # R4, R6–R8: lectura vertical continua y seguimiento de `paragraphId` visible con `IntersectionObserver`
  ParagraphBlock.tsx                          # R4, R8: nodo único `<p data-paragraph-id data-paragraph-position>` con texto 1:1 intacto

frontend/src/styles/tokens.css                # R5–R8: tokens de paleta, tipografía, espaciado y `prefers-reduced-motion`
frontend/src/styles/reader.css                # R1, R5–R9: estilos editoriales de biblioteca, *Book Mode* (mesa+pliego+márgenes) y *Scroll Mode*
frontend/src/App.tsx & main.tsx               # R1–R2, R8: enrutado ligero (`popstate`), carga de `@fontsource/eb-garamond` y CSS base

frontend/src/lib/api/books.test.ts            # R1–R3, R9: tests `node --test` de cliente HTTP, caché en memoria y errores `404`/`503`/red
frontend/src/lib/routing.test.ts              # R1–R2, R9: tests `node --test` de rutas válidas/inválidas y encoding de slug
frontend/src/features/reader/
  pagination.test.ts                          # R4–R5, R7: tests TDD de paginación, párrafos largos, pliegos y salto a `paragraphId`
  readingPosition.test.ts                     # R7: tests TDD de `localStorage` válido, bloqueado, corrupto y versión obsoleta
  paragraphFormat.test.ts                     # R4, R8: tests de clasificación visual sin alterar caracteres

compose.yaml & scripts/verify.sh              # R3: `API_PROXY_TARGET=http://backend:8000` en `frontend` y comprobación proxy `/api/v1/books` en `stack`
```

No se tocan: `backend/`, `content/`, `infra/`, `.github/`.

## Decisiones clave (alternativa descartada entre corchetes)
1. **Paginación determinista en `pagination.ts` adaptada al viewport medido con fragmentos UTF-16 (`startOffset`, `endOffset`)** [altura fija con scroll interno]: elimina todo scroll en *Book Mode* incluso en párrafos largos de Poe manteniendo mapeo 1:1 a offsets UTF-16 (`canonicalOffset = startOffset + domOffset`) y 100 % testeable con `node --test`.
2. **Proxy de Vite con `API_PROXY_TARGET`** [abrir CORS en FastAPI]: paridad *same-origin* con Caddy y listo para cookies `HttpOnly` de la Spec 006.
3. **Cero dependencias de estado/routing (`fetch` + History API)** [añadir TanStack Query + React Router]: 2 rutas y 3 `GET` inmutables no justifican infraestructura adicional todavía.
4. **Fuente `@fontsource/eb-garamond` empaquetada en build** [Google Fonts CDN / solo sistema]: 100 % offline en runtime y calidad tipográfica literaria consistente en Linux/macOS/Windows.
5. **Clasificación visual pura sin transformar el texto** [parsear/reemplazar texto en render]: diferencia epígrafe/verso/nota al pie solo mediante clases CSS, manteniendo `textContent === paragraph.text`.

## Estrategia de verificación
- Frontend local y contenedor: `cd frontend && npm run lint && npm run typecheck && node --test && npm run build`.
- Suite completa espejo CI: `./scripts/verify.sh all` (incluye prueba en `stack` del proxy `http://localhost:15173/api/v1/books`).
- Revisión visual en runtime local (`docker compose build frontend && docker compose up -d --wait`) en escritorio (*Book Mode* + *Scroll Mode*) y viewport móvil.

## Checklist de bloques
1. [x] **Proxy y fuente offline (`R3, R8`):** añadir `@fontsource/eb-garamond`, configurar proxy `/api` en `vite.config.ts` y `API_PROXY_TARGET` en `compose.yaml`.
2. [x] **Lógica pura de frontend — TDD (`R1–R2, R4–R5, R7–R9`):** tests primero y módulos `routing.ts`, `lib/api/books.ts`, `pagination.ts`, `readingPosition.ts` y `paragraphFormat.ts`.
3. [x] **Sistema de diseño y vistas (`R1–R2, R4–R9`):** crear `tokens.css`, `reader.css`, `ParagraphBlock`, `LibraryView`, `BookSpread`, `ScrollReader`, `ReaderView` y conectar `App.tsx` / `main.tsx`.
4. [x] **Verificación integral y revisión visual (`R1–R9`):** ampliar `scripts/verify.sh` (`stack` prueba el proxy de `frontend`), pasar `./scripts/verify.sh all`, levantar `compose` local y comprobar el flujo completo en escritorio y móvil.
