# ADR-0009 — Layout del repositorio: `compose.yaml` en la raíz y capa de agentes local

- Estado: aceptado (2026-12-13).
- Spec: `docs/specs/003-project-layout/spec.md` (RF-7).

## Contexto

Tras cerrar las specs 001 y 002, el repositorio funcionaba con CI en verde pero presentaba dos fricciones de layout:

1. El archivo de orquestación de desarrollo vivía en `infra/docker-compose.yml`, lo que obligaba a pasar `-f infra/docker-compose.yml` en cada comando y hacía que el directorio de proyecto de Compose fuera `infra/` (leyendo `infra/.env` en vez del `.env` raíz).
2. La configuración local de agentes (skills, agentes y comandos) estaba versionada junto al proyecto, imponiendo herramientas específicas de un entorno local a cualquier persona que clonara el repositorio.

## Decisión

1. **Orquestación de desarrollo en la raíz como `compose.yaml`**: se traslada `infra/docker-compose.yml` a `compose.yaml` en la raíz del repositorio (convención actual de la especificación Compose), reduciendo `infra/` únicamente a activos de contenedores (`infra/keycloak/realm-export.json`). `scripts/verify.sh` adapta la copia temporal para reescribir contextos de build y montajes a rutas absolutas bajo `${REPO_ROOT}`.
2. **Solo `AGENTS.md` versionado de la capa de agentes**: `AGENTS.md` en la raíz es la única documentación de agentes versionada en el repositorio. La carpeta `.agents/` (skills locales usadas por Antigravity) se conserva en disco para uso local pero queda fuera del control de versiones (`.gitignore`), y se retiran los artefactos heredados de OpenCode.

## Alternativas consideradas

- **Mantener `infra/docker-compose.yml` con `-f`**: descartada porque contradice la convención estándar de Compose, impide el descubrimiento automático de `compose.override.yaml` y desalinea el `.env` raíz con el directorio del proyecto Compose.
- **Versionar la configuración completa de agentes y skills**: descartada para evitar acoplar el repositorio público a la configuración o herramienta local de un mantenedor concreto.

## Consecuencias

- El arranque y operación local de Compose funcionan desde la raíz sin `-f` (`docker compose up -d --wait`) y leen directamente el `.env` de la raíz; las cuatro grafías de override local (`compose.override.*`, `docker-compose.override.*`) quedan ignoradas en `.gitignore`.
- No cambia ningún comportamiento del stack: se conservan `name: usher-library`, la red `usher_net`, los volúmenes `usher_*_data` y el aislamiento completo del proyecto de verificación `usher-verify`.
- Un clon limpio del repositorio recibe `AGENTS.md` como guía del proyecto sin arrastrar configuraciones locales de herramientas de agentes.
