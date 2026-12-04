# AGENTS.md — Contrato para agentes de programación (Cursor, Copilot, Claude, …)

Este repositorio es un sistema financiero de pruebas. Un test que pasa en verde con el sistema roto es
**peor que no tener test**. Estas reglas son obligatorias; el gate las verifica automáticamente.

## Antes de entregar cualquier cambio

```bash
python scripts/ai_harness_gate.py            # debe terminar con exit code 0
```

Si falla, lee `reports/ai-harness/gate_report.json`: cada violación trae `file`, `line`, `rule` y `fix`.
Corrige y vuelve a ejecutar hasta que pase. **Nunca** desactives una regla, añadas `# noqa` o
excluyas archivos para hacerlo pasar sin la aprobación explícita de un humano.

## Estructura

| Ruta | Contenido |
|---|---|
| `app/` | mini-SUT (FastAPI + SQLite). Dinero siempre `Decimal` |
| `Automatización E2E, API y Datos con Playwright-2/` | Suite Playwright TS: `src/pages` (POM), `src/clients`, `src/db`, `tests/{e2e,api}`, `tests/fixtures` |
| `performance/` | Locust: carga, SLOs e integridad post-carga |
| `tests/evals/` | Golden dataset + evals del clasificador de IA |
| `tests/gate/`, `tests/unit/` | Tests del gate y smoke/unit rápidos |
| `scripts/ai_harness_gate.py` | Gate determinístico (ruff + reglas AIH + tsc + smoke) |
| `mcp_server/` | Servidor MCP de QA (solo lectura): gate, cuentas SQLite y reportes. Tests en `tests/mcp/` |

## Reglas obligatorias

1. **POM**: los tests de UI no usan `page.locator(...)` directamente; usan los Page Objects de `src/pages`.
2. **Locators resilientes**: `getByTestId` / `get_by_test_id`, `getByRole`, `getByLabel`. Si falta un
   `data-testid`, se añade al HTML del SUT; no se escribe un selector frágil.
3. **Dinero**: `Decimal` en Python y `decimal.js` en TS. Se compara con strings exactos (`"9749.12"`) o `Decimal.equals`.
4. **Sincronización reactiva**: `expect(...)` con auto-wait, `waitForResponse`, `waitForURL`, `expect.poll`.
5. **Datos aislados**: cada test crea sus datos con las fixtures (`testData`, `uiUser`) y los limpia en el teardown.
   Cero estado global compartido; todo debe correr en paralelo (`--workers`).
6. **Configuración**: URLs, rutas y credenciales salen de variables de entorno (`.env.example` documenta cada una).
7. **Aserciones explícitas**: un valor esperado por aserción (`toBe(201)`, `assert status in (200, 201)`).
8. **Cleanup** en fixtures o `finally`: nunca silencia un fallo.

## Prohibiciones (las detecta el gate)

| ID | Prohibido | Usa en su lugar |
|---|---|---|
| AIH001 | `assert x == 200 or 201`, `assert "a" in t or "b"`, `expect(a \|\| "b")` | una comparación explícita por valor |
| AIH002 | `wait_for_timeout`, `waitForTimeout` | auto-wait de `expect`, `waitForResponse` |
| AIH003 | `time.sleep`, `sleep()`, `setTimeout` en pruebas | esperar el evento real |
| AIH004 | `verify=False`, `ignoreHTTPSErrors: true`, `rejectUnauthorized: false` | CA bundle; `ALLOW_INSECURE_TLS` solo por env |
| AIH005 | `float(...)`, `parseFloat`, `Number(...)` sobre montos | `Decimal` / `decimal.js` |
| AIH006 | XPath absoluto (`/html/body/...`) | `data-testid`, roles, labels |
| AIH007 | contraseñas, tokens, JWT o secretos en el código | variables de entorno / OCI Vault |
| AIH008 | `try: assert ... except: pass/print/log` | dejar que el assert falle |
| AIH009 | `except: pass`, `catch {}` vacíos | manejar el error o propagarlo |
| ruff | cualquier hallazgo de `ruff check` (incluye reglas de seguridad `S`) | corregir el código |

## Límites para agentes

- No modifiques `tests/gate/fixtures/`: es código malo **a propósito** que el gate debe detectar.
- No cambies los umbrales (`SLO_*`, `EVAL_MIN_ACCURACY`, `EVAL_MAX_LATENCY_MS`) para hacer pasar una prueba.
- No edites `tests/evals/dataset.json` para que coincida con una salida incorrecta del clasificador:
  si el clasificador falla, el bug está en el clasificador.
- No ejecutes comandos destructivos sobre la base de datos ni con `shell=True`.
