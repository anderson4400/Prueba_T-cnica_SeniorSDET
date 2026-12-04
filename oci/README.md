# Pipeline de calidad para OCI (Reto 4)

| Archivo | Qué es |
|---|---|
| `ci.sh` | Implementación de cada etapa con `docker compose`. Es la **fuente única de verdad** |
| `build_spec.yaml` | Build stage de **OCI DevOps**: cada step llama a `ci.sh <etapa>` |
| [`../OCI_CICD.md`](../OCI_CICD.md) | Arquitectura en OCI: secretos, red, artefactos y flakiness |

## Ejecutar el pipeline

Funciona igual en local (Git Bash + Docker Desktop), en un runner self-hosted sobre OCI Compute y en OCI DevOps:

```bash
bash oci/ci.sh all                    # pipeline completo; exit != 0 si alguna etapa falla
bash oci/ci.sh lint                   # o una etapa suelta
BUILD_ID=pr-42 bash oci/ci.sh all     # aislamiento por build: proyecto compose qa-pr-42
```

| Etapa del requisito | `ci.sh` | Qué hace |
|---|---|---|
| Lint & Static Checks | `lint` | Gate del Reto 5 (ruff, reglas AIH001-009 y smoke) + `tsc --noEmit` de la suite Playwright |
| Build & Start SUT | `build-sut` | Construye las 4 imágenes y ejecuta `up --wait`, que bloquea hasta que el healthcheck esté *healthy*; después verifica `/healthz` desde la red de compose |
| Playwright API + E2E | `playwright` | Proyectos `api-db` y `e2e-ui` en **2 contenedores paralelos**, cada uno con su JUnit, HTML y traces en `results/ci/{api,e2e}` |
| Locust Smoke + SLO Gate | `locust` | 10 usuarios durante 30 s; falla si p95 > 500 ms, el error rate supera el 1 % o la integridad en SQLite no cuadra |
| AI Harness & MCP Contract Gate | `harness` | Evals del clasificador (`tests/evals`) + contrato y seguridad del servidor MCP (`tests/mcp`) |
| Publish Artifacts | `publish` + `upload` | `ci-artifacts/<BUILD_ID>/` + `qa-reports.tar.gz` + `summary.json`; si hay bucket, sube todo a Object Storage |
| (limpieza) | `down` | `down -v`: borra contenedores, red y volumen del build |

## Qué lo hace aislado y determinístico

- **Un proyecto compose por build** (`qa-<BUILD_ID>`): red y volumen SQLite propios, que se crean desde cero y se destruyen al terminar. El SUT se publica en un puerto aleatorio de loopback (`SUT_PUBLISH=127.0.0.1::8000`), así que varios builds conviven en el mismo runner.
- **Versiones fijadas:** imágenes base por versión (`python:3.13-slim`, `playwright:v1.65.2-noble`), `npm ci` con lockfile, `requirements*.txt` con `==` y docker compose fijado y verificado por checksum en OCI DevOps.
- **Sin reportes viejos:** `all` borra las salidas anteriores antes de empezar.
- **Ningún fallo esconde evidencias:** `all` continúa tras un fallo de test, publica siempre y al final sale con ≠ 0. En OCI DevOps, cada step lleva un `onFailure` que publica y limpia.

## Variables

| Variable | Default | Uso |
|---|---|---|
| `BUILD_ID` | `OCI_BUILD_RUN_ID` saneado, o `local` | Nombre del proyecto compose y carpeta de artefactos |
| `OCIR_REPO` / `IMAGE_TAG` | `apap-qa` / `local` (en OCI: el commit) | Nombre de las imágenes: `<region>.ocir.io/<namespace>/apap-qa/sut:<commit>` |
| `LOCUST_USERS` / `LOCUST_RUN_TIME` | `10` / `30s` | Tamaño del smoke de carga |
| `SLO_P95_MS` / `SLO_MAX_ERROR_RATE` | `500` / `0.01` | SLOs |
| `OCI_ARTIFACT_BUCKET` | vacío (no se sube nada) | Bucket de Object Storage |
| `OCI_CLI_AUTH` | `resource_principal` | En un runner de Compute, `instance_principal` |
| `JWT_SECRET`, `SEED_PASSWORD`, `UI_TEST_PASSWORD`, `PERF_USER_PASSWORD` | defaults de desarrollo | En OCI llegan desde **Vault** (`vaultVariables`) |

## Verificado en local

- `bash oci/ci.sh all` termina con exit 0 en unos 66 s:
  - lint y gate en verde;
  - SUT *healthy*;
  - Playwright: api-db 9/9 y e2e-ui 7/7, en paralelo;
  - Locust aprobado;
  - evals 50/50 y MCP 47/47;
  - 21 artefactos publicados;
  - después de `down -v` no queda ningún contenedor ni volumen del build.
- Con un SLO imposible (`SLO_P95_MS=1`), el pipeline sale con exit 1 y `summary.json` marca `"locust": "failed(exit=1)"`. Los reportes de Locust se publican igualmente y el resto de etapas se ejecuta.
