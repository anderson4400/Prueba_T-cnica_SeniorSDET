import { randomUUID } from "node:crypto";
import { Decimal } from "decimal.js";
import {
  readErrorDetail,
  TransferApiClient,
  type TransferPayload,
  type TransferSuccessBody,
} from "../../src/clients/TransferApiClient";
import { env } from "../../src/config/env";
import { calculateFee, toMoneyString, totalDebited } from "../../src/utils/money";
import {
  DEFAULT_ACCOUNTS,
  expect,
  snapshotBalances,
  test,
  type AccountSpec,
} from "../fixtures/testFixtures";

test.describe("Transferencias — API + SQLite @api", () => {
  test("caso feliz: HTTP 201, comisión exacta y consistencia en SQLite", async ({
    authedUser,
    db,
  }) => {
    const [from, to] = authedUser.accounts;
    const amount = "1234.57";
    const idempotencyKey = TransferApiClient.newIdempotencyKey();
    const expectedFee = calculateFee(amount);
    const expectedTotal = totalDebited(amount);
    const fromBefore = db.getBalance(from);
    const toBefore = db.getBalance(to);

    const response = await authedUser.api.createTransfer(
      { from_account: from, to_account: to, amount, currency: "DOP" },
      { idempotencyKey },
    );

    expect(response.status()).toBe(201);
    const body = (await response.json()) as TransferSuccessBody;

    await test.step("contrato y cálculo decimal de la respuesta", async () => {
      expect(body.amount).toBe(amount);
      expect(body.fee).toBe(toMoneyString(expectedFee));
      expect(body.fee).toBe("1.85");
      expect(new Decimal(body.total_debited).equals(expectedTotal)).toBe(true);
      expect(body.from_balance).toBe(toMoneyString(fromBefore.minus(expectedTotal)));
      expect(body.to_balance).toBe(toMoneyString(toBefore.plus(amount)));
      expect(body.idempotency_key).toBe(idempotencyKey);
      expect(body.currency).toBe("DOP");
    });

    await test.step("SQLite: débito en origen y crédito en destino", async () => {
      expect(db.getBalance(from).equals(fromBefore.minus(expectedTotal))).toBe(true);
      expect(db.getBalance(to).equals(toBefore.plus(amount))).toBe(true);
      expect(db.getBalance(from).toFixed(2)).toBe("8763.58");
      expect(db.getBalance(to).toFixed(2)).toBe("6234.57");
    });

    await test.step("SQLite: registro en transfers e idempotency_keys", async () => {
      const row = db.getTransfer(body.transfer_id);
      expect(row).toMatchObject({
        id: body.transfer_id,
        from_account: from,
        to_account: to,
        amount,
        fee: toMoneyString(expectedFee),
        currency: "DOP",
        idempotency_key: idempotencyKey,
      });
      expect(db.findTransfersByIdempotencyKey(idempotencyKey)).toHaveLength(1);
      expect(db.countIdempotencyKeys(idempotencyKey)).toBe(1);
    });
  });

  interface NegativeCase {
    title: string;
    accounts: AccountSpec[];
    /** Índices de cuenta origen/destino dentro de `accounts`. */
    fromIndex: number;
    toIndex: number;
    amount: string;
    currency: string;
    status: number;
    errorCode: string;
  }

  const highBalanceAccounts: AccountSpec[] = [
    { currency: "DOP", balance: "100000.00" },
    { currency: "DOP", balance: "5000.00" },
  ];

  const negativeCases: NegativeCase[] = [
    { title: "monto 0.99 por debajo del mínimo", accounts: DEFAULT_ACCOUNTS, fromIndex: 0, toIndex: 1, amount: "0.99", currency: "DOP", status: 400, errorCode: "AMOUNT_BELOW_MINIMUM" },
    { title: "monto 50000.01 por encima del máximo", accounts: highBalanceAccounts, fromIndex: 0, toIndex: 1, amount: "50000.01", currency: "DOP", status: 400, errorCode: "AMOUNT_EXCEEDS_MAXIMUM" },
    { title: "misma cuenta origen y destino", accounts: DEFAULT_ACCOUNTS, fromIndex: 0, toIndex: 0, amount: "100.00", currency: "DOP", status: 400, errorCode: "SAME_ACCOUNT" },
    { title: "monedas distintas DOP -> USD", accounts: DEFAULT_ACCOUNTS, fromIndex: 0, toIndex: 2, amount: "100.00", currency: "DOP", status: 400, errorCode: "CURRENCY_MISMATCH" },
    { title: "monto con más de 2 decimales", accounts: DEFAULT_ACCOUNTS, fromIndex: 0, toIndex: 1, amount: "10.001", currency: "DOP", status: 422, errorCode: "INVALID_AMOUNT" },
  ];

  for (const testCase of negativeCases) {
    test(`rechazo parametrizado: ${testCase.title}`, async ({ testData, api, db }) => {
      const user = testData.provisionUser(testCase.accounts);
      await api.loginAndAuthenticate(user.username, user.password);
      const before = snapshotBalances(db, user.accounts);
      const idempotencyKey = TransferApiClient.newIdempotencyKey();
      const payload: TransferPayload = {
        from_account: user.accounts[testCase.fromIndex],
        to_account: user.accounts[testCase.toIndex],
        amount: testCase.amount,
        currency: testCase.currency,
      };

      const response = await test.step("enviar transferencia inválida", () =>
        api.createTransfer(payload, { idempotencyKey }),
      );

      await test.step(`HTTP ${testCase.status} ${testCase.errorCode}`, async () => {
        expect(response.status()).toBe(testCase.status);
        expect((await readErrorDetail(response)).error_code).toBe(testCase.errorCode);
      });

      await test.step("SQLite sin cambios", async () => {
        expect(snapshotBalances(db, user.accounts)).toEqual(before);
        expect(db.countTransfersForAccounts(user.accounts)).toBe(0);
        expect(db.countIdempotencyKeys(idempotencyKey)).toBe(0);
      });
    });
  }

  test("idempotencia: el mismo Idempotency-Key no duplica el débito", async ({
    authedUser,
    db,
  }) => {
    const [from, to] = authedUser.accounts;
    const amount = "500.00";
    const idempotencyKey = TransferApiClient.newIdempotencyKey();
    const payload: TransferPayload = { from_account: from, to_account: to, amount, currency: "DOP" };
    const fromBefore = db.getBalance(from);
    const toBefore = db.getBalance(to);

    const first = await authedUser.api.createTransfer(payload, { idempotencyKey });
    expect(first.status()).toBe(201);
    const firstBody = (await first.json()) as TransferSuccessBody;

    const second = await authedUser.api.createTransfer(payload, { idempotencyKey });
    expect(second.status()).toBe(201);
    const secondBody = (await second.json()) as TransferSuccessBody;

    await test.step("la segunda respuesta replica la original", async () => {
      expect(secondBody).toEqual(firstBody);
    });

    await test.step("SQLite: un único débito y un único registro", async () => {
      const transfers = db.findTransfersByIdempotencyKey(idempotencyKey);
      expect(transfers).toHaveLength(1);
      expect(transfers[0].id).toBe(firstBody.transfer_id);
      expect(db.countTransfersForAccounts([from, to])).toBe(1);
      expect(db.countIdempotencyKeys(idempotencyKey)).toBe(1);
      expect(db.getBalance(from).equals(fromBefore.minus(totalDebited(amount)))).toBe(true);
      expect(db.getBalance(to).equals(toBefore.plus(amount))).toBe(true);
    });

    await test.step("mismo key con payload distinto -> 409 sin cambios", async () => {
      const snapshot = snapshotBalances(db, authedUser.accounts);
      const conflict = await authedUser.api.createTransfer(
        { ...payload, amount: "501.00" },
        { idempotencyKey },
      );
      expect(conflict.status()).toBe(409);
      expect((await readErrorDetail(conflict)).error_code).toBe("IDEMPOTENCY_KEY_CONFLICT");
      expect(snapshotBalances(db, authedUser.accounts)).toEqual(snapshot);
      expect(db.findTransfersByIdempotencyKey(idempotencyKey)).toHaveLength(1);
    });
  });

  test("control de acceso: sin token, token inválido y cuenta ajena", async ({
    authedUser,
    request,
    db,
  }) => {
    const [from, to] = authedUser.accounts;
    const payload: TransferPayload = { from_account: from, to_account: to, amount: "100.00", currency: "DOP" };
    const before = snapshotBalances(db, authedUser.accounts);

    await test.step("sin token -> 401 MISSING_TOKEN", async () => {
      const anonymous = new TransferApiClient(request);
      const response = await anonymous.createTransfer(payload);
      expect(response.status()).toBe(401);
      expect((await readErrorDetail(response)).error_code).toBe("MISSING_TOKEN");
    });

    await test.step("token inválido -> 401 INVALID_TOKEN", async () => {
      const forged = new TransferApiClient(request);
      forged.setToken(`forged.${randomUUID()}.token`);
      const response = await forged.createTransfer(payload);
      expect(response.status()).toBe(401);
      expect((await readErrorDetail(response)).error_code).toBe("INVALID_TOKEN");
    });

    await test.step("usuario autenticado debitando cuenta ajena -> 403 ACCOUNT_FORBIDDEN", async () => {
      const otherUser = new TransferApiClient(request);
      await otherUser.loginAndAuthenticate(env.testUser, env.testPassword);
      const response = await otherUser.createTransfer(payload);
      expect(response.status()).toBe(403);
      expect((await readErrorDetail(response)).error_code).toBe("ACCOUNT_FORBIDDEN");
    });

    await test.step("SQLite sin cambios", async () => {
      expect(snapshotBalances(db, authedUser.accounts)).toEqual(before);
      expect(db.countTransfersForAccounts(authedUser.accounts)).toBe(0);
    });
  });
  test("concurrencia: dos débitos simultáneos sin fondos para ambos no dejan saldo negativo", async ({
    testData,
    api,
    db,
  }) => {
    // Saldo para UNA sola transferencia: 100.00 + comisión 0.15 = 100.15 <= 150.00 < 200.30.
    const user = testData.provisionUser([
      { currency: "DOP", balance: "150.00" },
      { currency: "DOP", balance: "0.00" },
    ]);
    await api.loginAndAuthenticate(user.username, user.password);
    const [from, to] = user.accounts;
    const amount = "100.00";
    const payload: TransferPayload = { from_account: from, to_account: to, amount, currency: "DOP" };

    const responses = await test.step("2 POST en paralelo con Idempotency-Key distintos", () =>
      Promise.all([
        api.createTransfer(payload, { idempotencyKey: TransferApiClient.newIdempotencyKey() }),
        api.createTransfer(payload, { idempotencyKey: TransferApiClient.newIdempotencyKey() }),
      ]),
    );

    await test.step("exactamente una aceptada (201) y una rechazada por fondos (400)", async () => {
      const statuses = responses.map((r) => r.status()).sort();
      expect(statuses).toEqual([201, 400]);
      const rejected = responses.find((r) => r.status() === 400);
      expect((await readErrorDetail(rejected!)).error_code).toBe("INSUFFICIENT_FUNDS");
    });

    await test.step("SQLite: un único débito, saldo nunca negativo y dinero conservado", async () => {
      const fromBalance = db.getBalance(from);
      const toBalance = db.getBalance(to);
      expect(fromBalance.isNegative()).toBe(false);
      expect(fromBalance.toFixed(2)).toBe(toMoneyString(new Decimal("150.00").minus(totalDebited(amount))));
      expect(toBalance.toFixed(2)).toBe("100.00");
      expect(db.countTransfersForAccounts(user.accounts)).toBe(1);
    });
  });
});
