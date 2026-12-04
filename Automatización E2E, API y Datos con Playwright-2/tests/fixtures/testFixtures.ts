import { test as base, expect } from "@playwright/test";
import { randomBytes, randomUUID } from "node:crypto";
import { TransferApiClient } from "../../src/clients/TransferApiClient";
import { env } from "../../src/config/env";
import { SqliteClient, type TestDataRegistry } from "../../src/db/sqliteClient";
import { LoginPage } from "../../src/pages/LoginPage";
import { TransferPage } from "../../src/pages/TransferPage";

export interface AccountSpec {
  currency: string;
  /** Saldo inicial como cadena decimal exacta, p. ej. "10000.00". */
  balance: string;
}

export interface ProvisionedUser {
  username: string;
  /** Aleatoria en runtime (API) o tomada de `UI_TEST_PASSWORD` (UI); nunca hardcodeada. */
  password: string;
  userId: number;
  /** IDs de cuenta en el mismo orden que `AccountSpec[]`. */
  accounts: string[];
}

export interface TestDataFactory {
  provisionUser(accounts: AccountSpec[]): ProvisionedUser;
}

export interface AuthedUser extends ProvisionedUser {
  api: TransferApiClient;
}

/** Cuentas por defecto: [0] DOP origen, [1] DOP destino, [2] USD. */
export const DEFAULT_ACCOUNTS: AccountSpec[] = [
  { currency: "DOP", balance: "10000.00" },
  { currency: "DOP", balance: "5000.00" },
  { currency: "USD", balance: "1000.00" },
];

/** Cuentas del usuario UI de cada worker: [0] DOP origen, [1] DOP destino. */
export const UI_ACCOUNTS: AccountSpec[] = [
  { currency: "DOP", balance: "10000.00" },
  { currency: "DOP", balance: "5000.00" },
];

interface Fixtures {
  db: SqliteClient;
  testData: TestDataFactory;
  api: TransferApiClient;
  authedUser: AuthedUser;
  /** Usuario UI del worker, restablecido a su estado inicial antes de cada test. */
  uiUser: ProvisionedUser;
  loginPage: LoginPage;
  transferPage: TransferPage;
}

interface WorkerFixtures {
  workerDb: SqliteClient;
  /**
   * Un usuario UI fijo por worker: `qa_ui_w<parallelIndex>` con cuentas
   * `QA-UI-W<n>-1/2`. Nombres deterministas (sin datos aleatorios) y sin estado
   * compartido entre workers, así la suite UI corre en paralelo.
   */
  uiWorkerUser: ProvisionedUser;
}

export const test = base.extend<Fixtures, WorkerFixtures>({
  workerDb: [
    async ({}, use) => {
      const db = new SqliteClient();
      await use(db);
      db.close();
    },
    { scope: "worker" },
  ],

  uiWorkerUser: [
    async ({ workerDb }, use, workerInfo) => {
      const index = workerInfo.parallelIndex;
      const username = `qa_ui_w${index}`;
      const password = env.uiTestPassword;
      // Por si una ejecución anterior se interrumpió sin llegar al teardown.
      workerDb.deleteUserIfExists(username);
      const userId = workerDb.createUser(username, SqliteClient.hashPasswordForSut(password));
      const accounts = UI_ACCOUNTS.map((spec, i) => {
        const accountId = `QA-UI-W${index}-${i + 1}`;
        workerDb.createAccount(accountId, userId, spec.balance, spec.currency);
        return accountId;
      });
      await use({ username, password, userId, accounts });
      workerDb.cleanupTestData({ accountIds: accounts, userIds: [userId], idempotencyKeys: [] });
    },
    { scope: "worker" },
  ],

  uiUser: async ({ uiWorkerUser, workerDb }, use) => {
    workerDb.resetUserState(
      uiWorkerUser.userId,
      Object.fromEntries(uiWorkerUser.accounts.map((id, i) => [id, UI_ACCOUNTS[i].balance])),
    );
    await use(uiWorkerUser);
  },

  db: async ({}, use) => {
    const db = new SqliteClient();
    await use(db);
    db.close();
  },

  testData: async ({ db }, use) => {
    const registry: TestDataRegistry = { accountIds: [], userIds: [], idempotencyKeys: [] };
    const factory: TestDataFactory = {
      provisionUser(accounts) {
        const suffix = randomUUID().replace(/-/g, "").slice(0, 10).toUpperCase();
        const username = `qa_${suffix.toLowerCase()}`;
        const password = randomBytes(18).toString("base64url");
        const userId = db.createUser(username, SqliteClient.hashPasswordForSut(password));
        registry.userIds.push(userId);
        const accountIds = accounts.map((spec, index) => {
          const accountId = `QA-${suffix}-${index + 1}`;
          db.createAccount(accountId, userId, spec.balance, spec.currency);
          registry.accountIds.push(accountId);
          return accountId;
        });
        return { username, password, userId, accounts: accountIds };
      },
    };
    await use(factory);
    db.cleanupTestData(registry);
  },

  api: async ({ request }, use) => {
    await use(new TransferApiClient(request));
  },

  authedUser: async ({ testData, api }, use) => {
    const user = testData.provisionUser(DEFAULT_ACCOUNTS);
    await api.loginAndAuthenticate(user.username, user.password);
    await use({ ...user, api });
  },

  loginPage: async ({ page }, use) => {
    await use(new LoginPage(page));
  },

  transferPage: async ({ page }, use) => {
    await use(new TransferPage(page));
  },
});

/** Instantánea de saldos (strings exactos) para afirmar "sin cambios" en la DB. */
export function snapshotBalances(db: SqliteClient, accountIds: string[]): Record<string, string> {
  return Object.fromEntries(accountIds.map((id) => [id, db.getBalance(id).toFixed(2)]));
}

export { expect };
