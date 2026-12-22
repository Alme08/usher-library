# Spec 007 — Perfil de lector y estilos literarios (*Reader Identity*)
Estado: implementada

## Objetivo
Permitir que cada `Authenticated Reader` configure su *Reader Identity* (`username`, `display_name`, *Handwriting Style*, *Ink Style* y *Paper Texture*) sobre el catálogo curado de estilos literarios almacenado en PostgreSQL, aplicando de inmediato la textura de papel elegida en la lectura y dejando preparada la identidad visual manuscrita para las anotaciones colaborativas (Spec 008).

La lectura pública permanece intacta para lectores anónimos; el perfil vive en una vista sobria y separada que nunca compite con el libro.

## Requisitos verificables
- **R1 (Catálogo curado y *seeding* determinista de estilos):**
  - El sistema mantiene un catálogo curado e inmutable por `slug` estable de estilos activos en PostgreSQL (siempre orientados a texto plano renderizado con tipografía manuscrita y tinta, nunca trazos ni dibujos libres):
    - 4 *Handwriting Styles* (`editorial-italic`, `copperplate-hand`, `quill-script`, `clerk-hand`), siendo `editorial-italic` el predeterminado de la casa.
    - 5 *Ink Styles* históricos con contraste WCAG AA verificado sobre todos los papeles (`iron-gall`, `oxblood`, `prussian-blue`, `slate-graphite`, `forest-gall`), siendo `iron-gall` el predeterminado de la casa.
    - 4 *Paper Textures* táctiles con contraste WCAG AA verificado (`warm-rag`, `aged-parchment`, `linen-laid`, `dusky-vellum`), siendo `warm-rag` el predeterminado de la casa.
  - El *seeding* se ejecuta de forma automática e idempotente al arrancar el backend (sin duplicar filas ni alterar UUIDs existentes ni reactivar estilos retirados manualmente).
- **R2 (Catálogo público `GET /api/v1/styles`):**
  - Endpoint público de solo lectura que devuelve únicamente los estilos con `is_active = true` agrupados en `handwriting_fonts`, `ink_styles` y `paper_textures`, ordenados de forma determinista y sin exponer datos internos.
  - Incluye cabecera `ETag` / soporte de caché condicional (`304 Not Modified`) para evitar transferencias repetidas.
- **R3 (Lectura del perfil propio `GET /api/v1/users/me`):**
  - Requiere sesión válida de usuario `active` (`401` para anónimo, `403` para `suspended`).
  - Responde `200` con `Cache-Control: no-store` devolviendo `{id, username, display_name, role, status, handwriting_font, ink_style, paper_texture, created_at, updated_at}`, donde cada estilo resuelto es `null` o `{id, slug, display_name, asset_path}`.
  - Nunca expone `keycloak_subject`, tokens OIDC ni `session_id`.
- **R4 (Edición del perfil propio `PATCH /api/v1/users/me`):**
  - Requiere sesión válida de usuario `active` y protección CSRF completa (`Origin`/`Referer` + `X-CSRF-Token`).
  - Permite actualización parcial de `username`, `display_name`, `handwriting_font_id`, `ink_style_id` y `paper_texture_id` (admitiendo `null` en los tres estilos para volver al valor predeterminado).
  - Reglas de validación estrictas:
    - `username`: normalizado a minúsculas sin espacios externos, longitud 3–32 caracteres (`[a-z0-9][a-z0-9_-]{2,31}`), rechazando nombres reservados del sistema (`admin`, `administrator`, `system`, `usher`, `moderator`, `root`, `support`, `api`, `auth`, `me`, `profile`, `settings`, `library`, `books`).
    - `display_name`: texto plano sin HTML ni caracteres de control, longitud 1–80 tras recortar espacios, con al menos un carácter alfanumérico.
    - Los UUID de estilo enviados deben existir en su tabla correspondiente con `is_active = true`.
  - Previene *mass assignment*: rechaza cualquier intento de enviar `role`, `status`, `keycloak_subject`, `id` u otros campos no permitidos.
  - Actualiza `users.updated_at` y registra un evento *append-only* `user.profile_updated` en `audit_events` indicando solo los nombres de campos modificados.
- **R5 (Perfil público mínimo `GET /api/v1/users/{username}`):**
  - Endpoint público que devuelve únicamente la *Reader Identity* pública (`username`, `display_name`, `handwriting_font`, `ink_style`, `paper_texture`) de un usuario `active`.
  - Responde `404` si el usuario no existe o está `suspended` (sin filtrar la existencia de cuentas suspendidas) y nunca expone `id`, `keycloak_subject`, `role` ni `status`.
- **R6 (Vista de perfil `/profile` en frontend):**
  - Sin onboarding obligatorio tras el primer login: mientras las preferencias de estilo sean `null`, la interfaz aplica los estilos predeterminados de la casa (`editorial-italic`, `iron-gall`, `warm-rag`).
  - Para lectores autenticados, su `display_name` en la barra superior (Portada, *Book Mode* y *Scroll Mode*) enlaza discretamente a `/profile`.
  - Si un lector anónimo visita `/profile`, muestra una invitación sobria a iniciar sesión (conservando `return_to=/profile`) o volver a la biblioteca.
  - Permite editar `display_name`, `username` y seleccionar *Handwriting Style*, *Ink Style* y *Paper Texture* mediante controles accesibles con teclado, mostrando una vista previa en vivo de una nota marginal con la combinación elegida y enviando `PATCH /api/v1/users/me` con `X-CSRF-Token`.
  - Al guardar cambios, refresca el `display_name` y la preferencia de papel en memoria sin exigir nuevo login.
- **R7 (Aplicación inmediata de *Paper Texture* en la lectura):**
  - Cuando un lector autenticado tiene una *Paper Texture* seleccionada, tanto *Book Mode* como *Scroll Mode* la aplican sobre la superficie del papel mediante tokens CSS locales (100 % offline, sin CDN ni pérdida de contraste WCAG AA).
  - Los lectores anónimos y los usuarios sin preferencia guardada continúan viendo `warm-rag` exactamente como en Spec 005.
- **R8 (Resiliencia y seguridad):**
  - Los endpoints de perfil fallan cerrados (`503 service_unavailable`) si PostgreSQL o Redis no están disponibles, sin afectar la lectura pública de libros.
  - Todas las fuentes manuscritas y texturas de papel se sirven empaquetadas localmente (cero dependencias de red externas).

## Casos límite y reglas de error
- **Colisión de `username`:** intentar cambiar a un `username` ya ocupado por otro `Application User` responde `409` (`username_taken`) sin filtrar información de la otra cuenta; enviar el propio `username` actual se acepta de forma idempotente.
- **Nombre reservado o formato inválido:** `username` fuera de patrón/reservado o `display_name` vacío, con HTML o caracteres de control → `422` (`validation_error`).
- **Estilo inexistente, de tabla equivocada o inactivo:** enviar un `handwriting_font_id` que corresponde a un `ink_style`, que no existe o que tiene `is_active = false` → `422` (`invalid_style`).
- **Intento de escalación (*mass assignment*):** incluir `role: "ADMIN"` o `status: "active"` en `PATCH /api/v1/users/me` → `422` (`validation_error`), sin modificar el registro.
- **Mutación sin CSRF o con `Origin` externo:** `PATCH /api/v1/users/me` sin `X-CSRF-Token` válido o con `Origin` ajeno → `403` (`csrf_failed`).
- **Perfil público de usuario suspendido:** `GET /api/v1/users/{username}` devuelve `404` (`user_not_found`) igual que un usuario inexistente.
- **Payload vacío en `PATCH /api/v1/users/me`:** `{}` responde `422` (`validation_error`) exigiendo al menos un campo modificable.

## Fuera de alcance
- Creación, edición o visualización de anotaciones, subrayados y comentarios (Specs 008–009).
- Subida de avatares, biografías extensas, listas de seguidores, actividad social o cambio de contraseña/email (gestionados por Keycloak).
- Gestión administrativa de estilos (alta/desactivación vía API de admin) o moderación de usuarios (Spec 011).
- Cambios en el esquema de base de datos (nuevas migraciones Alembic; las tablas `handwriting_fonts`, `ink_styles`, `paper_textures`, `users` y `audit_events` ya existen).

## Criterios de finalización
- [x] Tests unitarios offline (TDD en dominio puro) cubren validación/normalización de `username`, lista de nombres reservados, validación de `display_name` (incluyendo rechazo de HTML/controles) y catálogo determinista de estilos.
- [x] Tests de API y seguridad negativos cubren `GET /api/v1/styles` (`ETag`/`304`, solo `is_active = true`), `GET/PATCH /api/v1/users/me`, `GET /api/v1/users/{username}`, colisión `409`, estilo inactivo/ajeno `422`, *mass assignment* `422`, CSRF `403`, anónimo `401`, suspendido `403`/`404` y *fail-closed* `503`.
- [x] Tests de integración contra PostgreSQL real validan *seeding* idempotente de las tres tablas de estilos, actualización persistente de perfil con FKs reales, colisión concurrente de `username`, conservación de estilos inactivos y registro en `audit_events`.
- [x] Tests de frontend (`node --test`) cubren el cliente de estilos/perfil (envío de `X-CSRF-Token`, manejo de `409`/`422`) y la ruta `/profile`.
- [x] Flujo real verificado en `docker compose up -d --wait`: editar `display_name`, `username` y estilos en `/profile`, recargar y comprobar la *Paper Texture* aplicada en *Book Mode* y *Scroll Mode*.
- [x] `./scripts/verify.sh all` en verde (4/4 secciones).
