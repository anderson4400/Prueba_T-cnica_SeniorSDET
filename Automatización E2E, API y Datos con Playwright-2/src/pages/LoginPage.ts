import { expect, type Locator, type Page } from "@playwright/test";

/**
 * POM de la pantalla /login del mini-SUT.
 * Solo locators semánticos/estables (data-testid y roles); sin XPath.
 */
export class LoginPage {
  readonly page: Page;
  readonly usernameInput: Locator;
  readonly passwordInput: Locator;
  readonly submitButton: Locator;
  readonly errorToasts: Locator;

  constructor(page: Page) {
    this.page = page;
    this.usernameInput = page.getByTestId("login-username");
    this.passwordInput = page.getByTestId("login-password");
    this.submitButton = page.getByTestId("login-submit");
    this.errorToasts = page.getByRole("alert");
  }

  async goto(): Promise<void> {
    await this.page.goto("/login");
  }

  /** Login completo por UI; espera reactiva de la navegación real a /transfers. */
  async loginAs(username: string, password: string): Promise<void> {
    await this.goto();
    await this.usernameInput.fill(username);
    await this.passwordInput.fill(password);
    await this.submitButton.click();
    await this.page.waitForURL("**/transfers");
  }

  async expectErrorToast(messagePart: string): Promise<void> {
    await expect(this.errorToasts.filter({ hasText: messagePart }).first()).toBeVisible();
  }
}
