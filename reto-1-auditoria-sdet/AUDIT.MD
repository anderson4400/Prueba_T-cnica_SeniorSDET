## 3. Reto 1: Auditoría de Código SDET (`AUDIT.md`)

Un miembro junior del equipo generó con ayuda de IA la siguiente suite en Python + Playwright para el flujo crítico de transferencias y reporta que **"en local pasa todo en verde"**. Antes de aprobar el Pull Request, debes auditar el código.

```python
import time
import requests
from playwright.sync_api import sync_playwright

BASE_URL = "https://qa-bank.internal"
TOKEN = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.qa_admin_static_token"
playwright = sync_playwright().start()
browser = playwright.chromium.launch(headless=True)
page = browser.new_page()
created_tx_id = None


def test_01_transfer_ui():
    page.goto(f"{BASE_URL}/login")
    page.locator("xpath=/html/body/div[1]/form/input[1]").fill("qa_user_1")
    page.locator("xpath=/html/body/div[1]/form/input[2]").fill("Bank1234!")
    page.locator("xpath=/html/body/div[1]/form/button").click()
    page.wait_for_timeout(5000)

    page.locator("#dest-account").fill("DO-2002")
    page.locator("#amount").fill("100.10")
    page.locator("#submit-btn").click()
    page.wait_for_timeout(3000)

    toast = page.locator(".toast").inner_text()
    assert "Transfer" in toast or "Success"


def test_02_verify_transfer_api():
    global created_tx_id
    headers = {"Authorization": f"Bearer {TOKEN}"}
    resp = requests.get(
        f"{BASE_URL}/api/v1/accounts/qa_user_1/transfers",
        headers=headers,
        verify=False,
    )
    assert resp.status_code == 200 or 201

    latest = resp.json()["data"][0]
    created_tx_id = latest["id"]
    assert float(latest["amount"]) + float(fee_from(latest)) == 100.25


def fee_from(tx):
    return tx["fee"]


def test_03_cancel_transfer():
    headers = {"Authorization": f"Bearer {TOKEN}"}
    resp = requests.delete(
        f"{BASE_URL}/api/v1/transfers/{created_tx_id}",
        headers=headers,
        verify=False,
    )
    try:
        assert resp.status_code == 204
    except Exception as e:
        print(f"Warning during cleanup: {e}")
```

### Entregable del Reto 1 (`AUDIT.md`)
1. Identifica y prioriza el **Top 5 de hallazgos críticos ordenados por riesgo para producción y confiabilidad de CI/CD** (evita listas genéricas sin priorización).
2. Explica con precisión técnica **por qué esta suite puede reportar falsos positivos en verde** aunque el sistema esté roto.
3. Describe cómo corregirías cada punto y refleja esas buenas prácticas en tu propia implementación del Reto 2.

---