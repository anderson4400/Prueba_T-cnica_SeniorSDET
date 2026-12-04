# AUDIT.md — Reto 1: Auditoría de la suite de transferencias

**Veredicto: PR rechazado.** La suite puede terminar en verde con el sistema roto. Además, filtra un token administrativo, desactiva TLS y depende del orden de ejecución. "En local pasa todo en verde" no aporta información: en esta suite, verde no demuestra que el sistema funcione.

Las líneas citadas corresponden al código original, conservado tal cual en
[`tests/gate/fixtures/reto1_bad_suite.py`](tests/gate/fixtures/reto1_bad_suite.py). El gate del Reto 5 lo detecta automáticamente: `python scripts/ai_harness_gate.py --path tests/gate/fixtures/reto1_bad_suite.py` sale con exit 1 y reporta 20 violaciones, con archivo, línea, regla y corrección.

## 1. Top 5 de hallazgos, ordenados por riesgo

| # | Hallazgo | Líneas | Riesgo para producción y CI/CD |
|---|---|---|---|
| 1 | **Aserciones que nunca fallan:** `assert "Transfer" in toast or "Success"` y `assert resp.status_code == 200 or 201`, más un `try/except` que convierte el `assert` de la cancelación en un `print` | 26, 37, 55-58 | **Crítico.** Son las 3 verificaciones de resultado de la suite y ninguna puede fallar. Una transferencia rota, un 500 o una cancelación fallida se reportan como éxito, y el pipeline promueve el defecto a producción |
| 2 | **Secreto estático y TLS desactivado:** JWT de `qa_admin` y contraseña `Bank1234!` en el código, y `verify=False` en todas las llamadas | 6, 16, 35, 53 | **Crítico (seguridad).** El token queda en el historial de git para siempre y tiene privilegios de administrador. `verify=False` acepta cualquier certificado, permite MITM sobre tráfico con credenciales y oculta certificados mal configurados en QA, que luego fallan en producción |
| 3 | **Verificación que no verifica lo que dice:** no espera la respuesta del POST, lee `data[0]` sin correlacionar con la transferencia creada, consulta un endpoint que usa un *usuario* (`/accounts/qa_user_1/transfers`) en lugar de una cuenta y nunca comprueba saldos ni la base de datos | 22-25, 33, 39-41 | **Alto.** Puede validar una transferencia de otra ejecución o de otro test, y no detecta los defectos financieros reales: débito doble, comisión mal cobrada o crédito no aplicado |
| 4 | **Estado global y orden implícito:** `page`, `browser` y `created_tx_id` a nivel de módulo; `test_02` depende de `test_01` y `test_03` depende de `test_02`; recursos de Playwright que nunca se cierran | 7-10, 30, 40, 51 | **Alto (CI/CD).** Imposible ejecutar en paralelo (`-n auto`) o un test aislado (`-k test_03` cancela `None`). Un fallo se propaga en cascada y el diagnóstico apunta al test equivocado. Deja procesos de Chromium huérfanos en el runner |
| 5 | **Flakiness estructural:** `wait_for_timeout(5000/3000)`, XPath absolutos (`/html/body/div[1]/form/...`) y dinero en `float` | 15-18, 23, 41 | **Medio-alto.** Las esperas fijas son lentas cuando sobran y fallan cuando faltan. Cualquier cambio de layout rompe los XPath. `float` es inexacto: `100.1 + 0.15 == 100.25` es `True` por casualidad, pero `1234.57 + 1.85 == 1236.42` es `False` |

## 2. Por qué la suite da falsos positivos en verde

1. **Línea 26:** `assert "Transfer" in toast or "Success"` se evalúa como `("Transfer" in toast) or "Success"`. Una cadena no vacía es *truthy*, así que el `assert` siempre pasa, aunque el toast diga "Error 500".
2. **Línea 37:** `assert resp.status_code == 200 or 201` se evalúa como `(status == 200) or 201`, y `201` es *truthy*. Un 401, 404 o 500 pasan. El fallo solo aparecería más tarde, por accidente, en `resp.json()["data"]`.
3. **Líneas 55-58:** `except Exception` captura el `AssertionError` y solo imprime un *warning*. pytest no ve ninguna excepción y marca el test en verde, aunque la cancelación devuelva 404 o 500.
4. **Líneas 22-25:** sin esperar la respuesta del POST, el test lee el toast que haya en ese momento, incluido uno anterior. Que el toast exista no demuestra que el backend procesara nada.
5. **Línea 39:** `data[0]` es "la última transferencia de alguien". Si el POST falló pero existe una transferencia previa de 100.10 (de otra ejecución, de otro worker o de datos semilla), el test valida esa y pasa. Y como `test_03` la cancela, en la siguiente ejecución puede borrar datos ajenos.
6. **Línea 41:** comprueba `amount + fee` *según la API*, pero no el saldo. Un backend que debita dos veces o no acredita el destino devuelve el mismo registro y pasa.

## 3. Corrección de cada punto y cómo se aplica en el Reto 2

| # | Corrección | Implementación en este repositorio |
|---|---|---|
| 1 | Una aserción explícita por valor (`== 201`, texto exacto del toast) y nunca `try/except` alrededor de un `assert`; el cleanup va en el *teardown* de la fixture | `expect(response.status()).toBe(201)` exacto; el toast se verifica por **rol** (`status` = éxito, `alert` = error) y texto, y en los escenarios de fallo se exige `expectNoSuccessToast()`, en [`tests/api`](Automatización%20E2E,%20API%20y%20Datos%20con%20Playwright-2/tests/api/transfers.api.db.spec.ts) y [`tests/e2e`](Automatización%20E2E,%20API%20y%20Datos%20con%20Playwright-2/tests/e2e/transfers.ui.spec.ts). Cleanup en `testFixtures.ts` (`cleanupTestData`), que falla si no puede limpiar. El gate bloquea AIH001 y AIH008 |
| 2 | Credenciales y URL desde el entorno (en CI, **OCI Vault**); usuarios de prueba propios con contraseña aleatoria; TLS siempre validado, y solo excepción explícita por variable | [`.env.example`](Automatización%20E2E,%20API%20y%20Datos%20con%20Playwright-2/.env.example) y `src/config/env.ts`, que valida y falla si faltan variables. `ALLOW_INSECURE_TLS=false` por defecto. Usuarios con contraseña aleatoria (`randomBytes`). Vault en [`oci/build_spec.yaml`](oci/build_spec.yaml). El gate bloquea AIH004 y AIH007 |
| 3 | Esperar el POST real (`waitForResponse`), correlacionar por `transfer_id` o `Idempotency-Key` y verificar en **SQLite** el débito, el crédito y el registro | `TransferPage` sincroniza con la respuesta del POST. Los tests de API comprueban la comisión exacta con `decimal.js`, los saldos de origen y destino y las filas de `transfers` e `idempotency_keys`. Incluye idempotencia (un solo débito) y **concurrencia** (dos débitos simultáneos: exactamente uno aceptado y saldo ≥ 0) |
| 4 | Fixtures por test, sin globales; datos propios por test o por worker y cero orden implícito; el contexto del navegador lo gestiona Playwright | Fixtures `testData` (cuentas `QA-<uuid>` por test), `uiUser` (usuario fijo por worker) y `db`. `fullyParallel: true`. Los tests corren en contenedores paralelos en el pipeline (`oci/ci.sh`) |
| 5 | Esperas reactivas (`expect` con auto-wait), locators `data-testid` o por rol y dinero con `Decimal` | POM en `src/pages` con `getByTestId`, sin XPath ni `waitForTimeout`. `src/utils/money.ts` con `decimal.js` (HALF_EVEN, igual que el SUT). Trace y screenshot solo en fallo. El gate bloquea AIH002, AIH003, AIH005 y AIH006 |

**Hallazgos adicionales**, fuera del Top 5 pero bloqueantes para el merge:
- `import time` sin uso.
- `BASE_URL` apunta a un entorno compartido, sin aislamiento de datos.
- `DELETE /transfers/{id}` no existe en el contrato del SUT: una transferencia inmediata no se "cancela", se revierte con otra operación.
- No hay reportes JUnit, HTML ni traces para CI.

**Prevención:** el contrato [`AGENTS.md`](AGENTS.md) prohíbe estos patrones a cualquier agente de IA, y [`scripts/ai_harness_gate.py`](scripts/ai_harness_gate.py) los detecta en CI antes del merge. Esto evita que una suite como esta vuelva a entrar en el repositorio.
