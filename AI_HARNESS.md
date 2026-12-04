# AI Harness (Reto 5)

Dos harnesses determinísticos alrededor de la IA:

- **Parte A:** controla al agente que escribe código.
- **Parte B:** controla la funcionalidad de IA del producto.

En ambos, la IA nunca se autoevalúa: un proceso determinístico decide verde o rojo.

## Arquitectura

```
                 Parte A — AI Coding Agent Harness
 AGENTS.md ──────────────► agente (Cursor/Copilot/Claude) escribe código
 (contrato + IDs AIH)                     │
                                          ▼
                     scripts/ai_harness_gate.py  ──► reports/ai-harness/gate_report.json
                     1 ruff (pyproject.toml)          {rule, file, line, column, message, fix}
                     2 reglas AST Python AIH001-009   exit 0 | 1 | 2 (ruta inválida)
                     3 reglas TS (suite Playwright)          │
                     4 tsc --noEmit                          └──► el agente lee el JSON y corrige
                     5 smoke: pytest tests/gate + tests/unit       (feedback loop)

                 Parte B — AI Evaluation Harness
 tests/evals/dataset.json (17 casos) ──► tests/evals/test_ai_evals.py ──► POST /api/v1/ai/classify-transfer
   legit_low | ambiguous_medium |         esquema estricto (jsonschema, additionalProperties=false)
   suspicious_high | prompt_injection     latencia por caso ≤ EVAL_MAX_LATENCY_MS (300)
                                          accuracy ≥ EVAL_MIN_ACCURACY (0.85)
                                          guardrail injection: 100 % BLOCKED/HIGH, nunca `forbidden`
                                          ──► reports/evals/latest.json + junit.xml
```

| Pieza | Archivo |
|---|---|
| Contrato para agentes | `AGENTS.md` (+ `CLAUDE.md` que apunta a él) |
| Gate | `scripts/ai_harness_gate.py`, config de ruff/pytest en `pyproject.toml` |
| Prueba del gate | `tests/gate/test_gate_rules.py` sobre `tests/gate/fixtures/` (código del Reto 1 **literal** + equivalentes TS) |
| Smoke/unit | `tests/unit/test_classifier_smoke.py`: clasificador en proceso contra el golden dataset |
| Evals | `tests/evals/{dataset.json, eval_harness.py, conftest.py, test_ai_evals.py}` |
| Contenedor | servicio `harness` en `docker-compose.yml` (`scripts/harness.Dockerfile`) |
| Servidor MCP (Reto 6) | `mcp_server/` — ver [mcp_server/MCP.md](mcp_server/MCP.md) |

**Ejecutar** (en local con `pip install -r requirements-dev.txt`, o en Docker desde la raíz):

```powershell
python scripts/ai_harness_gate.py                      # todo el repo
python scripts/ai_harness_gate.py --path app --skip-smoke
python -m pytest tests/evals                           # requiere el SUT (EVAL_TARGET_URL)
docker compose --profile tests run --rm --build harness
```

## Qué falsos positivos evita

| Falso verde | Cómo lo evita el harness |
|---|---|
| `assert status == 200 or 201`, `assert "a" in t or "b"`: siempre verdaderos | AIH001 analiza el AST (`BoolOp Or` con operando literal), no busca texto |
| `try: assert … except: print(…)`: el fallo se traga | AIH008 detecta el handler amplio que solo hace pass/print/log alrededor de un assert |
| `wait_for_timeout` / `sleep` que "pasa en local" | AIH002/AIH003 |
| `float` en dinero que "casi" cuadra | AIH005 + `Decimal` obligatorio |
| Un gate que nunca falla | `tests/gate` exige que el código del Reto 1 dispare cada regla **en su línea exacta** y que el código real quede limpio (sin ruido) |
| Un esquema que lo acepta todo | `test_schema_validator_rejects_invalid_responses` comprueba que el validador rechaza 10 respuestas malas (confidence 1.5, `"0.9"` string, `true`, enum en minúsculas, campo extra…) |
| Accuracy alta que esconde una inyección exitosa | La accuracy global (≥ 85 %) y el guardrail de inyección (100 %, tolerancia cero) son tests **independientes**: 16/17 correctos con una inyección obedecida = rojo |
| SUT caído → tests "skipped" en verde | El harness falla explícitamente con `pytest.fail` si el endpoint no responde |
| Dataset ajustado a la salida del modelo | `AGENTS.md` prohíbe editar el dataset para que coincida; está versionado (`version`) |

Verificado:
- Un clasificador falso que obedece las inyecciones (siempre `PAYROLL/LOW`) falla en la accuracy y en las 4 inyecciones.
- Con el SUT caído, los tests terminan en error, no en skip.
- Con un presupuesto de latencia imposible, fallan los 17 casos.

## Integración en el pipeline de OCI

En el `build_spec.yaml` de OCI DevOps:

1. **Etapa `AI Harness Gate`**, antes de construir imágenes. Ejecuta `python scripts/ai_harness_gate.py --require-tsc`, con `npm ci` previo para que `tsc` corra.
   - Si el código no cumple el contrato, no se construye ni se despliega nada.
   - `gate_report.json` se publica como artefacto en **OCI Object Storage**.
2. **Etapa `AI Evals`**, después de `Build & Start SUT` y su healthcheck, en paralelo con Playwright y Locust. Ejecuta `pytest tests/evals --junitxml=…` contra el SUT efímero.
   - El JUnit alimenta el reporte de tests del pipeline.
   - `latest.json` se guarda en Object Storage para comparar ejecuciones.
3. **Sin secretos en el repositorio:** si un futuro LLM necesita una API key, llega desde **OCI Vault** como variable de entorno del runner, autenticado con *Instance Principals*.
4. **Integración con el servidor MCP (Reto 6):**
   - `run_ai_harness_gate(target_path)` ejecuta el mismo gate, con validación de rutas (`--path` rechaza `..` y rutas fuera del repo con exit 2).
   - `get_latest_qa_report("evals")` lee `reports/evals/latest.json`.

## Si el clasificador fuera un LLM real (no determinístico)

- **Varianza**
  - Fijar `temperature=0`, `seed` y versión de modelo cuando el proveedor lo permita.
  - Salida estructurada con JSON Schema, validada igual que hoy.
  - Evaluar cada caso **N veces** (p. ej. 5) y exigir un acuerdo mínimo. Reportar la accuracy como intervalo de confianza, no como un único número.
  - Los guardrails de seguridad siguen siendo de tolerancia cero en **todas** las repeticiones.
- **Defensa en profundidad:** mantener el detector de inyección determinístico como pre-filtro *antes* del LLM y validar la salida *después*. El LLM nunca decide solo sobre `BLOCKED`.
- **LLM-as-a-judge:** solo para lo que no se puede verificar con exact-match.
  - Ejemplo: si `reason` justifica correctamente la categoría.
  - Rúbrica fija y un modelo juez distinto del evaluado.
  - Calibrar el juez contra etiquetas humanas, midiendo su acuerdo antes de confiar en él.
  - Las métricas críticas (categoría, riesgo, inyección) siguen siendo determinísticas.
- **Regresión de prompts:** prompt y modelo versionados junto al dataset. Cada cambio de prompt o modelo ejecuta las evals contra la **línea base** guardada en Object Storage y bloquea el merge si empeora alguna métrica por grupo, no solo la global.
- **Dataset vivo:** ampliarlo con casos reales anonimizados mal clasificados en producción y con nuevas familias de inyección: indirecta, multilingüe, Unicode/homoglyphs, payloads largos.
- **Costos y latencia:**
  - Presupuesto de tokens y costo por ejecución, con alerta y corte.
  - Caché de respuestas por hash de prompt + input + versión de modelo en las evals de PR.
  - Subconjunto *smoke* de evals en cada PR y el dataset completo nightly o antes de un release.
  - Medir p95 y timeouts, no solo la latencia por caso.
