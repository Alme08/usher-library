# ADR-0010 — Dependencias de runtime para OIDC y validación JWKS (`PyJWT[crypto]` y `httpx`)

- Estado: aceptado (2026-12-21).
- Spec: `docs/specs/006-authentication/spec.md`.

## Contexto

La Spec 006 introduce la autenticación OIDC (Authorization Code + PKCE `S256`) mediada por el backend contra Keycloak (`docs/architecture/authentication.md`). El backend debe:

1. Realizar llamadas HTTP asíncronas a Keycloak por la red interna Docker (intercambio del `authorization code` en el endpoint de tokens y obtención de claves públicas JWKS).
2. Verificar criptográficamente la firma `RS256` del ID Token contra la clave pública JWKS de Keycloak, además de validar `iss`, `aud`/`azp`, `exp`, `iat` y `nonce`.

Hasta ahora `httpx` solo figuraba en las dependencias opcionales de desarrollo (`[project.optional-dependencies].dev`) y el proyecto no contaba con ninguna librería de verificación JWT/JWKS en runtime.

## Decisión

1. **Promover `httpx>=0.27` a dependencia de runtime** en `backend/pyproject.toml` para la comunicación HTTP asíncrona saliente hacia Keycloak (evitando introducir un segundo cliente HTTP).
2. **Incorporar `PyJWT[crypto]>=2.8` como dependencia de runtime** para verificar firmas `RS256` con claves públicas RSA/JWKS mediante `cryptography` (PyCA), fijando explícitamente `algorithms=["RS256"]` y rechazando algoritmos simétricos o `none`.

## Alternativas consideradas

- **`authlib`**: cliente OIDC/OAuth completo pero con mayor superficie de código, abstracciones propias de sesión Starlette y más acoplamiento al framework frente a nuestro enfoque de dominio puro y almacén de sesiones explícito en Redis.
- **`python-jose`**: mantenimiento irregular y dependencias criptográficas menos alineadas con PyCA `cryptography` que `PyJWT[crypto]`.
- **Validación sin librería JWT o introspección remota por petición**: prohibido por seguridad y rendimiento; el ID Token debe verificarse localmente con JWKS cacheado.

## Consecuencias

- La validación OIDC queda aislada en `backend/app/infrastructure/oidc_client.py`, manteniendo el dominio (`app/domain/auth.py`) completamente independiente de `PyJWT` y `httpx`.
- Los tests unitarios de seguridad pueden generar pares RSA efímeros en memoria y probar firma inválida, confusión de algoritmo (`HS256`/`none`), `iss`/`aud`/`nonce`/`exp` inválidos sin depender de Keycloak en vivo.
- La imagen Docker del backend compila/instala `PyJWT[crypto]` (`cryptography` ya distribuye *wheels* precompilados para `python:3.12-slim`).
