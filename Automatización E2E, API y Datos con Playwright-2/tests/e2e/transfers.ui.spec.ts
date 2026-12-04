import { Decimal } from "decimal.js";
import type { TransferSuccessBody } from "../../src/clients/TransferApiClient";
import { calculateFee, toMoneyString, totalDebited } from "../../src/utils/money";
import { UI_ACCOUNTS, expect, snapshotBalances, test } from "../fixtures/testFixtures";

const TRANSFERS_ROUTE = "**/api/v1/transfers";
const INITIAL_BALANCE = UI_ACCOUNTS[0].balance;

/**
 * Cada worker usa su propio usuario fijo (qa_ui_w<n>, fixture `uiUser`), que se
 * restablece a saldos conocidos antes de cada test: sin datos aleatorios, sin
 * estado compartido y con aserciones exactas.
 */
test.describe("Transferencias — UI E2E @e2e", () => {
  test.beforeEach(async ({ uiUser, loginPage, transferPage }) => {
    await loginPage.loginAs(uiUser.username, uiUser.password);
    await transferPage.selectFromAccount(uiUser.accounts[0]);
    await transferPage.expectBalance(`${INITIAL_BALANCE} DOP`);
    await expect(transferPage.currencyInput).toHaveValue("DOP");
    await expect(transferPage.historyRows).toHaveCount(0);
  });

  test("transferencia exitosa actualiza confirmación, saldo e historial", async ({
    uiUser,
    transferPage,
    db,
  }) => {
    const [from, to] = uiUser.accounts;
    const amount = "250.50";
    const fee = toMoneyString(calculateFee(amount));
    const expectedFromBalance = toMoneyString(new Decimal(INITIAL_BALANCE).minus(totalDebited(amount)));
    expect(expectedFromBalance).toBe("9749.12");

    const response = await transferPage.submitTransfer(to, amount);
    expect(response.status()).toBe(201);
    const body = (await response.json()) as TransferSuccessBody;
    expect(body.amount).toBe(amount);
    expect(body.fee).toBe(fee);

    await test.step("confirmación visual", async () => {
      await transferPage.expectSuccessToast(
        `Transferencia exitosa #${body.transfer_id}: ${amount} DOP (comisión ${fee})`,
      );
      await expect(transferPage.errorToasts).toHaveCount(0);
    });

    await test.step("saldo actualizado en UI y SQLite", async () => {
      await transferPage.expectBalance(`${expectedFromBalance} DOP`);
      expect(db.getBalance(from).toFixed(2)).toBe(expectedFromBalance);
      expect(db.getBalance(to).toFixed(2)).toBe(toMoneyString(new Decimal(UI_ACCOUNTS[1].balance).plus(amount)));
    });

    await test.step("historial muestra la transferencia", async () => {
      await expect(transferPage.historyRows).toHaveCount(1);
      const row = transferPage.historyRows.first();
      for (const text of [String(body.transfer_id), from, to, amount, fee, "DOP"]) {
        await expect(row).toContainText(text);
      }
    });
  });

  const invalidCases = [
    { title: "monto por debajo del mínimo", toIndex: 1, amount: "0.50", message: "Monto mínimo es 1.00" },
    { title: "monto no numérico", toIndex: 1, amount: "abc", message: "amount must be a decimal string" },
    { title: "transferencia a la misma cuenta", toIndex: 0, amount: "100.00", message: "No se permite transferir a la misma cuenta" },
  ] as const;

  for (const testCase of invalidCases) {
    test(`validación: ${testCase.title} muestra error y no transfiere`, async ({
      uiUser,
      transferPage,
      db,
    }) => {
      const before = snapshotBalances(db, uiUser.accounts);

      const response = await transferPage.submitTransfer(uiUser.accounts[testCase.toIndex], testCase.amount);
      expect(response.ok()).toBe(false);

      await transferPage.expectErrorToast(`Error: ${testCase.message}`);
      await transferPage.expectNoSuccessToast();
      await transferPage.expectBalance(`${INITIAL_BALANCE} DOP`);
      await expect(transferPage.historyRows).toHaveCount(0);
      expect(snapshotBalances(db, uiUser.accounts)).toEqual(before);
      expect(db.countTransfersForAccounts(uiUser.accounts)).toBe(0);
    });
  }

  test("resiliencia: error 500 del backend no muestra falso éxito", async ({
    page,
    uiUser,
    transferPage,
    db,
  }) => {
    await page.route(TRANSFERS_ROUTE, async (route) => {
      await route.fulfill({
        status: 500,
        contentType: "application/json",
        body: JSON.stringify({
          detail: { error_code: "INTERNAL_ERROR", message: "Servicio de transferencias no disponible" },
        }),
      });
    });
    const before = snapshotBalances(db, uiUser.accounts);

    const response = await transferPage.submitTransfer(uiUser.accounts[1], "100.00");
    expect(response.status()).toBe(500);

    await transferPage.expectErrorToast("Error: Servicio de transferencias no disponible");
    await transferPage.expectNoSuccessToast();
    await expect(transferPage.submitButton).toBeEnabled();
    await transferPage.expectBalance(`${INITIAL_BALANCE} DOP`);
    expect(snapshotBalances(db, uiUser.accounts)).toEqual(before);
    expect(db.countTransfersForAccounts(uiUser.accounts)).toBe(0);
  });

  test("resiliencia: latencia prolongada no permite doble envío ni muestra falso éxito", async ({
    page,
    uiUser,
    transferPage,
    db,
  }) => {
    // El backend "se cuelga": el request queda retenido hasta que el test lo libera
    // (sin waits fijos) y luego responde con un timeout de gateway.
    let releaseResponse!: () => void;
    const responseHeld = new Promise<void>((resolve) => (releaseResponse = resolve));
    let interceptedRequests = 0;
    await page.route(TRANSFERS_ROUTE, async (route) => {
      interceptedRequests += 1;
      await responseHeld;
      await route.fulfill({
        status: 504,
        contentType: "application/json",
        body: JSON.stringify({
          detail: { error_code: "GATEWAY_TIMEOUT", message: "Tiempo de espera agotado" },
        }),
      });
    });
    const before = snapshotBalances(db, uiUser.accounts);

    await transferPage.fillTransferForm(uiUser.accounts[1], "100.00");
    const responsePromise = page.waitForResponse(
      (response) => response.url().includes("/api/v1/transfers") && response.request().method() === "POST",
    );
    await transferPage.submitButton.click();

    await test.step("mientras espera: botón deshabilitado y sin éxito", async () => {
      await expect(transferPage.submitButton).toBeDisabled();
      await transferPage.expectNoSuccessToast();
      expect(interceptedRequests).toBe(1);
    });

    releaseResponse();
    expect((await responsePromise).status()).toBe(504);

    await test.step("al responder: error claro y UI operativa", async () => {
      await transferPage.expectErrorToast("Error: Tiempo de espera agotado");
      await transferPage.expectNoSuccessToast();
      await expect(transferPage.submitButton).toBeEnabled();
      await transferPage.expectBalance(`${INITIAL_BALANCE} DOP`);
      expect(interceptedRequests).toBe(1);
      expect(snapshotBalances(db, uiUser.accounts)).toEqual(before);
      expect(db.countTransfersForAccounts(uiUser.accounts)).toBe(0);
    });
  });

  test("resiliencia: fallo de red se informa y la UI sigue operativa", async ({
    page,
    uiUser,
    transferPage,
    db,
  }) => {
    await page.route(TRANSFERS_ROUTE, (route) => route.abort("failed"));
    const before = snapshotBalances(db, uiUser.accounts);

    await transferPage.fillTransferForm(uiUser.accounts[1], "100.00");
    await transferPage.clickSubmitExpectingNetworkFailure();

    await transferPage.expectErrorToast("Error: Error de conexión con el servidor");
    await transferPage.expectNoSuccessToast();
    await expect(transferPage.submitButton).toBeEnabled();
    expect(snapshotBalances(db, uiUser.accounts)).toEqual(before);
    expect(db.countTransfersForAccounts(uiUser.accounts)).toBe(0);
  });
});
