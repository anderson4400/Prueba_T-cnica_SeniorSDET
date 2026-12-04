# Prueba Técnica Senior SDET — Portal de Transferencias Inmediatas & Clasificador Inteligente

Estrategia de calidad completa sobre un mini-SUT autocontenido (FastAPI + SQLite + UI HTML/JS):
- auditoría (Reto 1);
- Playwright E2E, API y base de datos (Reto 2);
- carga con Locust (Reto 3);
- pipeline para OCI (Reto 4);
- AI Harness (Reto 5);
- servidor MCP de QA (Reto 6).

## Ejecutar todo en un solo flujo (recomendado)

Requisitos: **Docker** con Compose v2 y **bash** (Linux/macOS, o Git Bash en Windows). No hace falta Python ni Node en el host.

```bash
bash oci/ci.sh all
```

Es el mismo pipeline que corre en OCI DevOps (`oci/build_spec.yaml`):
1. **Lint & Static Checks**: ruff, reglas AIH, smoke y `tsc`.
2. **Build & Start SUT**: espera al healthcheck.
3. **Playwright** API y E2E en paralelo.
4. **Locust** smoke con SLO gate.
5. **Evals de IA + contrato MCP**.
6. **Publicación de artefactos** y limpieza.

Cada ejecución usa una red y una base SQLite **nuevas y aisladas** (`qa-<BUILD_ID>`), que se destruyen al terminar. El script sale con código ≠ 0 si falla cualquier etapa, y siempre deja los reportes en `ci-artifacts/<BUILD_ID>/`:

```
ci-artifacts/local/
├── summary.json                 # estado de cada etapa + lista de JUnit
├── playwright/{api,e2e}/        # junit.xml, html/ (reporte), test-results/ (traces/screenshots/videos en fallo)
├── locust/                      # locust_report.html, locust_*.csv, slo_report.json
├── harness/                     # ai-harness/gate_report.json, evals/{latest.json,junit.xml}, mcp/junit.xml
└── logs/sut.log
```

## Ejecución paso a paso con Docker Compose

```bash
docker compose up -d --build --wait sut              # SUT en http://localhost:8000 (login: demo_user / Demo1234!)
docker compose --profile tests run --rm --build playwright   # Reto 2: E2E + API + SQLite (16 tests)
docker compose --profile tests run --rm --build locust       # Reto 3: carga 1 min + SLOs + integridad
docker compose --profile tests run --rm --build harness      # Retos 5 y 6: gate + evals + MCP
docker compose down -v                                # parar y borrar los datos
```

Los reportes quedan en:
- `Automatización E2E, API y Datos con Playwright-2/{playwright-report,results,test-results}`
- `performance/reports/`
- `reports/`

## Ejecución local (sin contenedores para las suites)

```powershell
python -m venv .venv; .venv\Scripts\pip install -r requirements-dev.txt     # SUT + gate + evals + MCP
.venv\Scripts\uvicorn app.main:app --port 8000                               # SUT (base en data/sut.db)
python scripts/ai_harness_gate.py                                            # Reto 5 A: gate
python -m pytest tests/evals                                                 # Reto 5 B: evals (requiere el SUT)
python -m pytest tests/mcp                                                   # Reto 6: servidor MCP
cd "Automatización E2E, API y Datos con Playwright-2"; npm ci; npx playwright install chromium; npx playwright test
```

Locust en local: ver [performance/README.md](performance/README.md).

## Configuración

Ningún secreto está fijado en el código. Los valores por defecto de `docker-compose.yml` son solo para desarrollo local; en OCI llegan desde **Vault**.

| Ámbito | Plantilla de variables |
|---|---|
| Suite Playwright | [`.env.example`](Automatización%20E2E,%20API%20y%20Datos%20con%20Playwright-2/.env.example): `BASE_URL`, `DB_PATH`, credenciales, `WORKERS`, `PW_*` |
| Locust | [`performance/.env.example`](performance/.env.example): `TARGET_HOST`, `LOCUST_USERS`, `LOCUST_SPAWN_RATE`, `LOCUST_RUN_TIME`, `SLO_*` |
| SUT (compose) | `JWT_SECRET`, `SEED_USERNAME`, `SEED_PASSWORD`, `SUT_PUBLISH` |
| Evals / MCP | `EVAL_TARGET_URL`, `EVAL_MIN_ACCURACY`, `EVAL_MAX_LATENCY_MS`, `QA_*` ([mcp_server/README.md](mcp_server/README.md)) |
| Pipeline | `BUILD_ID`, `OCIR_REPO`, `IMAGE_TAG`, `OCI_ARTIFACT_BUCKET` ([oci/README.md](oci/README.md)) |

## Mapa de entregables

| Reto | Entregable | Dónde |
|---|---|---|
| SUT | UI `/login` y `/transfers`, API REST, SQLite, clasificador de IA | [`app/`](app), [`Dockerfile`](Dockerfile) |
| 1 | Auditoría: Top 5, falsos verdes y correcciones | [`AUDIT.md`](AUDIT.md) (borradores de trabajo en `reto-1-auditoria-sdet/`) |
| 2 | Playwright TS: POM, fixtures aisladas, 7 E2E + 9 API/SQLite (parametrizados, idempotencia, authz y concurrencia) | [`Automatización E2E, API y Datos con Playwright-2/`](Automatización%20E2E,%20API%20y%20Datos%20con%20Playwright-2/README.md) |
| 3 | Locust 65/25/5/5, SLOs (p95 < 500 ms, errores < 1 %), integridad post-carga, exit ≠ 0, HTML y CSV | [`performance/`](performance/README.md) |
| 4 | Dockerfiles + compose, `oci/build_spec.yaml`, arquitectura OCI | [`oci/`](oci/README.md), [`OCI_CICD.md`](OCI_CICD.md) |
| 5 | `AGENTS.md`, gate (`scripts/ai_harness_gate.py`), golden dataset y evals | [`AI_HARNESS.md`](AI_HARNESS.md), [`AGENTS.md`](AGENTS.md), [`tests/evals/`](tests/evals) |
| 6 | Servidor MCP (3 tools, 2 resources, 1 prompt), config stdio, tests de seguridad | [`mcp_server/`](mcp_server/README.md), [`mcp_server/MCP.md`](mcp_server/MCP.md), [`tests/mcp/`](tests/mcp) |

## Decisiones clave

- **Dinero:** siempre decimal exacto (`Decimal` en el SUT, `decimal.js` en las pruebas), con comisión del 0.15 % y redondeo bancario (HALF_EVEN).
- **Concurrencia:** `BEGIN IMMEDIATE` en SQLite. Un test lanza dos débitos simultáneos y Locust verifica después de la carga que no quedan saldos negativos ni débitos duplicados.
- **Paralelismo seguro:** cada test crea sus propios datos (`QA-<uuid>`) y cada worker de UI tiene su propio usuario, sin estado compartido.
- **Gate determinístico como juez:** el código del Reto 1 está en `tests/gate/fixtures/` y el gate debe detectarlo línea por línea. Lo que el gate prohíbe, `AGENTS.md` lo explica a los agentes de IA.
- **Una sola definición del pipeline:** `oci/ci.sh` se ejecuta igual en local, en un runner self-hosted y en OCI DevOps.
