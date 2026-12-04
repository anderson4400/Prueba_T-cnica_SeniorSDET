
## Los 5 problemas (del más grave al menos grave)
1. **Contraseñas a la vista.** La clave y el usuario estaban escritos en el código y además estaba apagada la protección de la conexión segura (`TOKEN`, `Bank1234!`, `verify=False`).
2. **Revisiones que siempre aprueban.** Una revisión estaba mal escrita y siempre daba "correcto". Otra, si fallaba, solo mostraba un aviso (`or "Success"`, `try/except`).
3. **Pruebas que dependen unas de otras.** Compartían datos entre ellas y revisaban "la primera transferencia de la lista", que puede no ser la recién hecha (`created_tx_id` global, `data[0]`).
4. **Esperas a ciegas y botones frágiles.** Esperaba unos segundos fijos "por si acaso" y buscaba los botones por su posición exacta en la página (`wait_for_timeout`, XPath absoluto).
5. **Dinero con decimales imprecisos y el navegador abierto.** Las cuentas redondeaban mal y el navegador nunca se cerraba (`float`, sin `close()`).

## ¿Por qué decía "todo bien" estando roto?
- **`or "Success"`**: para Python, un texto que no está vacío siempre cuenta como "verdadero". Esa revisión nunca podía fallar.
- **`try/except`**: cuando la cancelación fallaba, el error se atrapaba y solo se mostraba un aviso. La prueba seguía saliendo en verde.
- **`data[0]`**: revisaba la primera transferencia de la lista. Si había otra parecida, aprobaba esa aunque la nueva no existiera.
- **Datos compartidos**: si la primera prueba fallaba, las siguientes seguían trabajando con datos viejos o vacíos.

## El código corregido
Ahora es **una sola prueba con 3 pasos**: hacer la transferencia, comprobar que se guardó bien y cancelarla para dejar todo limpio.

```python
import os
from decimal import Decimal
import pytest
import requests
from playwright.sync_api import sync_playwright, expect

# Las claves ya no están en el código: se leen de la configuración del equipo
BASE_URL = os.getenv("BASE_URL", "https://qa-bank.internal")
API_TOKEN = os.environ["QA_API_TOKEN"]
TEST_USER = os.getenv("QA_USER", "qa_user_1")
TEST_PASS = os.environ["QA_USER_PASS"]


@pytest.fixture(scope="session")
def api_headers():
    return {"Authorization": f"Bearer {API_TOKEN}"}


@pytest.fixture
def browser_page():
    # Abre el navegador para la prueba y SIEMPRE lo cierra al terminar
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context()
        page = context.new_page()
        yield page
        context.close()
        browser.close()


def calculate_total(tx: dict) -> Decimal:
    # Decimal = números exactos, ideal para dinero (sin errores de redondeo)
    amount = Decimal(str(tx["amount"]))
    fee = Decimal(str(tx["fee"]))
    return amount + fee


def test_transfer_end_to_end_flow(browser_page, api_headers):
    # --- Paso 1: entrar y hacer la transferencia ---
    browser_page.goto(f"{BASE_URL}/login")

    # Busca los campos por su nombre visible, no por su posición en la página
    browser_page.get_by_label("Username").fill(TEST_USER)
    browser_page.get_by_label("Password").fill(TEST_PASS)
    browser_page.get_by_role("button", name="Sign in").click()

    browser_page.locator("#dest-account").fill("DO-2002")
    browser_page.locator("#amount").fill("100.10")

    # Espera justo a que el servidor responda (nada de esperar segundos a ciegas)
    with browser_page.expect_response(
        lambda r: "/api/v1/transfers" in r.url and r.request.method == "POST"
    ) as create_resp_info:
        browser_page.locator("#submit-btn").click()

    create_resp = create_resp_info.value
    assert create_resp.status in (200, 201), f"Error creando transferencia: {create_resp.status}"
    # Guardamos el número (ID) de NUESTRA transferencia
    created_tx_id = create_resp.json()["id"]

    # Comprueba de verdad que el mensaje de éxito aparece y dice lo correcto
    toast = browser_page.locator(".toast")
    expect(toast).to_be_visible()
    toast_text = toast.inner_text()
    assert "Transfer" in toast_text or "Success" in toast_text

    # --- Paso 2: comprobar que se guardó bien ---
    # La conexión segura queda activada (no se usa verify=False)
    get_resp = requests.get(
        f"{BASE_URL}/api/v1/accounts/{TEST_USER}/transfers",
        headers=api_headers,
        timeout=10,
    )
    assert get_resp.status_code == 200

    # Busca NUESTRA transferencia por su ID, no "la primera de la lista"
    transfers = get_resp.json().get("data", [])
    created_tx = next((tx for tx in transfers if tx["id"] == created_tx_id), None)
    assert created_tx is not None, f"Transferencia {created_tx_id} no encontrada en el historial"

    # 100.10 de monto + 0.15 de comisión = 100.25 exactos
    assert calculate_total(created_tx) == Decimal("100.25")

    # --- Paso 3: cancelarla para dejar todo limpio ---
    del_resp = requests.delete(
        f"{BASE_URL}/api/v1/transfers/{created_tx_id}",
        headers=api_headers,
        timeout=10,
    )
    # Si la cancelación falla, la prueba falla (ya no se esconde el error)
    assert del_resp.status_code == 204, f"Fallo al cancelar {created_tx_id}: {del_resp.status_code}"
```

## Antes ❌ / Ahora ✅

| Antes ❌ | Ahora ✅ |
| :--- | :--- |
| Claves escritas en el código y conexión sin protección | Claves guardadas aparte y conexión segura activada |
| Revisiones que siempre aprueban o esconden errores | Revisiones que sí fallan cuando algo está mal |
| Pruebas encadenadas que revisan "la primera de la lista" | Una sola prueba que busca **su propia** transferencia por su ID |
| Esperar segundos a ciegas y botones buscados por posición | Esperar a que el servidor responda y buscar botones por su nombre |
| Números que redondean mal y navegador abierto | Números exactos para dinero y navegador que siempre se cierra |
