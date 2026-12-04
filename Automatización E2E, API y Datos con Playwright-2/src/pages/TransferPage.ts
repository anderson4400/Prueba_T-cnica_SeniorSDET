import { expect, type Locator, type Page, type Response } from "@playwright/test";

const TRANSFERS_ENDPOINT = "/api/v1/transfers";

/**
 * POM de la pantalla /transfers del mini-SUT.
 * Locators por data-testid/rol; sincronización reactiva con
 * waitForResponse/waitForEvent — nunca waits fijos.
 */
export class TransferPage {
  readonly page: Page;
  readonly fromSelect: Locator;
  readonly toInput: Locator;
  readonly amountInput: Locator;
  readonly currencyInput: Locator;
  readonly submitButton: Locator;
  readonly balanceValue: Locator;
  readonly historyRows: Locator;
  readonly toasts: Locator;
  readonly errorToasts: Locator;
  readonly successToasts: Locator;
  readonly logoutButton: Locator;

  constructor(page: Page) {
    this.page = page;
    this.fromSelect = page.getByTestId("transfer-from");
    this.toInput = page.getByTestId("transfer-to");
    this.amountInput = page.getByTestId("transfer-amount");
    this.currencyInput = page.getByTestId("transfer-currency");
    this.submitButton = page.getByTestId("transfer-submit");
    this.balanceValue = page.getByTestId("balance-value");
    this.historyRows = page.getByTestId("history-row");
    this.toasts = page.getByTestId("toast");
    this.errorToasts = page.getByRole("alert");
    this.successToasts = page.locator("[data-testid='toast'][role='status']");
    this.logoutButton = page.getByTestId("logout");
  }

  async goto(): Promise<void> {
    await this.page.goto("/transfers");
  }

  async selectFromAccount(accountId: string): Promise<void> {
    await this.fromSelect.selectOption(accountId);
  }

  async expectBalance(text: string): Promise<void> {
    await expect(this.balanceValue).toHaveText(text);
  }

  async fillTransferForm(toAccount: string, amount: string): Promise<void> {
    await this.toInput.fill(toAccount);
    await this.amountInput.fill(amount);
  }

  /** Rellena y envía esperando la respuesta real del endpoint de transferencias. */
  async submitTransfer(toAccount: string, amount: string): Promise<Response> {
    await this.fillTransferForm(toAccount, amount);
    const responsePromise = this.page.waitForResponse(
      (response) =>
        response.url().includes(TRANSFERS_ENDPOINT) && response.request().method() === "POST",
    );
    await this.submitButton.click();
    return responsePromise;
  }

  /** Envía el formulario ya relleno esperando el fallo de red (requestfailed). */
  async clickSubmitExpectingNetworkFailure(): Promise<void> {
    const failurePromise = this.page.waitForEvent(
      "requestfailed",
      (request) => request.url().includes(TRANSFERS_ENDPOINT) && request.method() === "POST",
    );
    await this.submitButton.click();
    await failurePromise;
  }

  async expectErrorToast(messagePart: string): Promise<void> {
    await expect(this.errorToasts.filter({ hasText: messagePart }).first()).toBeVisible();
  }

  async expectSuccessToast(messagePart: string): Promise<void> {
    await expect(this.successToasts.filter({ hasText: messagePart }).first()).toBeVisible();
  }

  async expectNoSuccessToast(): Promise<void> {
    await expect(this.successToasts).toHaveCount(0);
  }
}
