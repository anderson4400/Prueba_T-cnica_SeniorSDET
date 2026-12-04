# Reto 2 — Automatización E2E, API y Datos con Playwright

Suite TypeScript + `@playwright/test` + `better-sqlite3` + `decimal.js` contra el mini-SUT
(FastAPI en `../app`, SQLite en `../data/sut.db`).

## Instalación (dentro de esta carpeta)

```powershell
npm install
npm run install:browsers
Copy-Item .env.example .env   # ajustar valores si hace falta
```

## Variables de entorno (`.env`)

| Variable | Descripción |
|---|---|
| `BASE_URL` | URL de la UI del SUT (`http://localhost:8000`) |
| `API_BASE_URL` | URL de la API REST del SUT |
| `DB_PATH` | Ruta al SQLite que usa el SUT en ejecución (relativa a esta carpeta o absoluta) |
| `TEST_USER` / `TEST_PASSWORD` | Usuario seed; solo lo usa el test API de autorización (cuenta ajena) |
| `UI_TEST_PASSWORD` | Password de los usuarios UI que la suite crea por worker (`qa_ui_w0`, `qa_ui_w1`, ...) |
| `ALLOW_INSECURE_TLS` | `true` solo en QA con certificados internos (mapea a `ignoreHTTPSErrors`) |
| `WORKERS` | Workers de Playwright (vacío = default) |
| `TEST_TIMEOUT_MS` | Timeout por test |
| `PW_OUTPUT_DIR` / `PW_HTML_DIR` / `PW_JUNIT_FILE` | Rutas de salida (default: `test-results`, `playwright-report`, `results/junit.xml`). En CI, `oci/ci.sh` las separa por proyecto |
| `PW_VIDEO` | `off` (local) · `retain-on-failure` (Docker/CI) |

## Levantar el SUT (desde la raíz `APP/`)

```powershell
.venv\Scripts\python -m uvicorn app.main:app --port 8000
```

## Ejecutar

```powershell
npm test                 # toda la suite
npm run test:e2e         # solo UI (proyecto e2e-ui)
npm run test:api         # solo API + SQLite (proyecto api-db)
npm run test:parallel    # paralelo con 4 workers
npm run report           # abre el reporte HTML
npm run typecheck        # tsc --noEmit
```

CI/CD: `$env:CI="true"; npm run test:ci` (activa `forbidOnly` y 1 reintento).

## Ejecutar con Docker (recomendado, desde la raíz `APP/`)

```powershell
docker compose up -d --build sut                                                           # SUT con healthcheck
docker compose --profile tests run --rm --build playwright npx playwright test --project=e2e-ui  # solo UI
docker compose --profile tests run --rm playwright                                         # suite completa
```

El servicio `playwright` (perfil `tests`) monta el **mismo volumen `sut-data`** que el SUT, así que las
verificaciones en SQLite leen la base real del servicio. Corre como uid 1000, igual que `sutuser`, para
poder escribir `sut.db` y sus archivos `-wal`/`-shm`. Los reportes (`playwright-report/`, `test-results/`,
`results/junit.xml`) quedan en esta carpeta del host.

> Si ejecutas `npm test` desde el host, `DB_PATH` (`../data/sut.db`) debe ser la base que usa el SUT,
> así que levanta el SUT con uvicorn en local. Con el SUT de Docker, el host no ve la base del volumen.

## Evidencias

- HTML: `playwright-report/` · JUnit XML: `results/junit.xml`
- Trace, screenshot (y video si `PW_VIDEO=retain-on-failure`) **solo en fallo**: `test-results/` (`npx playwright show-trace <trace.zip>`)

## Aislamiento

- **UI (`e2e-ui`)**: cada worker crea **un usuario fijo** `qa_ui_w<n>` con cuentas `QA-UI-W<n>-1`
  (DOP 10000.00) y `QA-UI-W<n>-2` (DOP 5000.00); `n` es el `parallelIndex` del worker. Antes de cada
  test se restablecen sus saldos y se borran sus transferencias, así que las aserciones son exactas.
  Al terminar el worker se borra todo. Nombres deterministas, sin datos aleatorios, y los workers
  nunca comparten usuario: la suite corre en paralelo.
- **API (`api-db`)**: cada test crea en SQLite su propio usuario y cuentas `QA-<id>-n`
  (necesarios para afirmar saldos exactos) y los elimina en el teardown; son paralelizables.
