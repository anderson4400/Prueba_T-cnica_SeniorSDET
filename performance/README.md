# Reto 3 — Pruebas de carga y rendimiento con Locust

Suite de carga en `locustfile.py` contra el mini-SUT, en modo `--headless`, con validación
automática de SLOs e integridad financiera. **Sale con código ≠ 0 si algo falla**, así que bloquea el pipeline.

## Perfil de tráfico

| Peso | Tarea | Endpoint | Qué valida |
|---|---|---|---|
| 65 | `get_account` | `GET /api/v1/accounts/{id}` | 200, cuenta correcta, saldo ≥ 0 |
| 25 | `transfer` | `POST /api/v1/transfers` | 201 con `Idempotency-Key` único; comisión exacta (`Decimal`, HALF_EVEN) |
| 5 | `retry_transfer` | `POST /api/v1/transfers [retry]` | reenvía un key ya usado con el mismo payload: 201 con el **mismo** `transfer_id` |
| 5 | `classify` | `POST /api/v1/ai/classify-transfer` | 200 y categoría válida |

Cada usuario virtual inicia sesión una vez (`on_start`) con uno de los usuarios de carga
`perf_u0..perf_u<N-1>`. Al empezar la prueba se crean desde cero con dos cuentas DOP
(`PERF-U<n>-1/2`, 1 000 000.00 c/u), así que **no se tocan los datos seed**.

## Configuración (variables de entorno)

| Variable | Default | Uso |
|---|---|---|
| `TARGET_HOST` | `http://localhost:8000` | URL del SUT |
| `LOCUST_USERS` / `LOCUST_SPAWN_RATE` / `LOCUST_RUN_TIME` | `20` / `5` / `1m` | Carga (Locust las lee de forma nativa) |
| `DB_PATH` | `../data/sut.db` | SQLite **que usa el SUT en ejecución** |
| `PERF_USER_POOL` | `10` | Número de usuarios de carga |
| `PERF_USER_PASSWORD` | — (obligatoria) | Password de los usuarios de carga |
| `SLO_P95_MS` / `SLO_MAX_ERROR_RATE` | `500` / `0.01` | Umbrales de aceptación |
| `REPORT_DIR` | `reports` | Carpeta de reportes |

Los defaults de ejecución (headless, HTML y CSV) están en `locust.conf`. Las variables de
entorno y los argumentos de línea de comandos tienen prioridad sobre ese archivo.

## SLOs e integridad (`events.quitting`)

| Check | Criterio |
|---|---|
| `p95_under_slo` | p95 de los endpoints de negocio < `SLO_P95_MS`. El login (PBKDF2) es setup y no entra en el p95 |
| `error_rate_under_slo` | fallos / requests < `SLO_MAX_ERROR_RATE`. Todo el tráfico es válido, así que cualquier 4xx también es fallo. El reporte separa `server_errors_5xx_timeouts` de `unexpected_4xx_or_invalid` |
| `integrity_no_negative_balances` | ninguna cuenta del SUT con saldo < 0 |
| `integrity_no_duplicate_debits` | ningún `idempotency_key` con más de una fila en `transfers` |
| `integrity_money_conserved` | Σ saldos del pool = saldo inicial − Σ comisiones (exacto, con `Decimal`) |

Si algún check falla, `environment.process_exit_code = 1`.

## Ejecutar

**Docker (recomendado, desde la raíz `APP/`).** Comparte el volumen `sut-data` con el SUT:

```powershell
docker compose up -d --build sut
docker compose --profile tests run --rm --build locust
docker compose --profile tests run --rm -e LOCUST_USERS=100 -e LOCUST_RUN_TIME=2m locust   # más carga
```

**Local.** El SUT debe correr con uvicorn sobre `../data/sut.db`, porque desde el host no se ve la base del contenedor:

```powershell
.venv\Scripts\pip install -r performance\requirements.txt
cd performance
$env:PERF_USER_PASSWORD = "Perf-Load-Local-2026!"
..\.venv\Scripts\locust                      # usa locust.conf
```

## Reportes (`reports/`)

- `locust_report.html`: reporte HTML de Locust.
- `locust_stats.csv`, `locust_stats_history.csv`, `locust_failures.csv`, `locust_exceptions.csv`.
- `slo_report.json`: resultado de cada check, métricas por endpoint, porcentaje real del mix y detalle de integridad.
