import crypto from "node:crypto";
import fs from "node:fs";
import Database from "better-sqlite3";
import { Decimal } from "decimal.js";
import { env } from "../config/env";

export interface AccountRow {
  account_id: string;
  owner_id: number;
  balance: string;
  currency: string;
}

export interface TransferRow {
  id: number;
  from_account: string;
  to_account: string;
  amount: string;
  fee: string;
  currency: string;
  idempotency_key: string;
  created_at: string;
}

export interface IdempotencyKeyRow {
  key: string;
  user_id: number;
  request_hash: string;
  response_code: number;
  response_body: string;
  created_at: string;
}

export interface TestDataRegistry {
  accountIds: string[];
  userIds: number[];
  idempotencyKeys: string[];
}

/**
 * Cliente SQLite de verificación de datos.
 * Todas las consultas son parametrizadas (prepared statements); el dinero se
 * expone SIEMPRE como string -> Decimal, jamás como float binario.
 */
export class SqliteClient {
  private readonly db: Database.Database;

  constructor(dbPath: string = env.dbPath) {
    if (!fs.existsSync(dbPath)) {
      throw new Error(
        `[db] No existe el archivo SQLite en "${dbPath}". Levanta el mini-SUT una vez (ver README) o ajusta DB_PATH en .env.`,
      );
    }
    this.db = new Database(dbPath, { timeout: 30_000 });
    this.db.pragma("journal_mode = WAL");
    this.db.pragma("foreign_keys = ON");
  }

  // ---------- Lecturas de verificación ----------

  getUserId(username: string): number {
    const row = this.db
      .prepare("SELECT id FROM users WHERE username = ?")
      .get(username) as { id: number } | undefined;
    if (row === undefined) {
      throw new Error(`[db] Usuario no encontrado: "${username}". Verifica TEST_USER en .env.`);
    }
    return row.id;
  }

  getAccount(accountId: string): AccountRow | undefined {
    return this.db
      .prepare("SELECT account_id, owner_id, balance, currency FROM accounts WHERE account_id = ?")
      .get(accountId) as AccountRow | undefined;
  }

  getBalance(accountId: string): Decimal {
    const row = this.getAccount(accountId);
    if (row === undefined) {
      throw new Error(`[db] Cuenta no encontrada: "${accountId}"`);
    }
    return new Decimal(row.balance);
  }

  getTransfer(transferId: number): TransferRow | undefined {
    return this.db
      .prepare(
        "SELECT id, from_account, to_account, amount, fee, currency, idempotency_key, created_at " +
          "FROM transfers WHERE id = ?",
      )
      .get(transferId) as TransferRow | undefined;
  }

  findTransfersByIdempotencyKey(idempotencyKey: string): TransferRow[] {
    return this.db
      .prepare(
        "SELECT id, from_account, to_account, amount, fee, currency, idempotency_key, created_at " +
          "FROM transfers WHERE idempotency_key = ? ORDER BY id",
      )
      .all(idempotencyKey) as TransferRow[];
  }

  countTransfersForAccounts(accountIds: string[]): number {
    if (accountIds.length === 0) return 0;
    const placeholders = accountIds.map(() => "?").join(", ");
    const row = this.db
      .prepare(
        `SELECT COUNT(*) AS n FROM transfers WHERE from_account IN (${placeholders}) OR to_account IN (${placeholders})`,
      )
      .get(...accountIds, ...accountIds) as { n: number };
    return row.n;
  }

  getIdempotencyKey(idempotencyKey: string): IdempotencyKeyRow | undefined {
    return this.db
      .prepare(
        "SELECT key, user_id, request_hash, response_code, response_body, created_at " +
          "FROM idempotency_keys WHERE key = ?",
      )
      .get(idempotencyKey) as IdempotencyKeyRow | undefined;
  }

  countIdempotencyKeys(idempotencyKey: string): number {
    const row = this.db
      .prepare("SELECT COUNT(*) AS n FROM idempotency_keys WHERE key = ?")
      .get(idempotencyKey) as { n: number };
    return row.n;
  }

  // ---------- Preparación de datos aislados por test ----------

  createAccount(accountId: string, ownerId: number, balance: string, currency: string): void {
    this.db
      .prepare(
        "INSERT INTO accounts (account_id, owner_id, balance, currency) VALUES (?, ?, ?, ?)",
      )
      .run(accountId, ownerId, balance, currency);
  }

  createUser(username: string, passwordHash: string): number {
    const info = this.db
      .prepare("INSERT INTO users (username, password_hash) VALUES (?, ?)")
      .run(username, passwordHash);
    return Number(info.lastInsertRowid);
  }

  /**
   * Replica exactamente `hash_password` de app/security.py del SUT
   * (PBKDF2-HMAC-SHA256, 200k iteraciones, formato "salt$derived" en hex),
   * permitiendo crear usuarios de prueba válidos sin tocar el código del SUT.
   */
  static hashPasswordForSut(password: string): string {
    const salt = crypto.randomBytes(16);
    const derived = crypto.pbkdf2Sync(password, salt, 200_000, 32, "sha256");
    return `${salt.toString("hex")}$${derived.toString("hex")}`;
  }

  /**
   * Restablece un usuario reutilizable (p. ej. el usuario UI de un worker) a su
   * estado inicial: borra sus transferencias e idempotency keys y fija los saldos.
   */
  resetUserState(userId: number, balances: Record<string, string>): void {
    const accountIds = Object.keys(balances);
    const deleteTransfers = this.db.prepare(
      "DELETE FROM transfers WHERE from_account = ? OR to_account = ?",
    );
    const deleteKeysByUser = this.db.prepare("DELETE FROM idempotency_keys WHERE user_id = ?");
    const setBalance = this.db.prepare("UPDATE accounts SET balance = ? WHERE account_id = ?");
    const reset = this.db.transaction(() => {
      for (const accountId of accountIds) {
        deleteTransfers.run(accountId, accountId);
        setBalance.run(balances[accountId], accountId);
      }
      deleteKeysByUser.run(userId);
    });
    reset();
  }

  /**
   * Elimina un usuario y todos sus datos si existe. Se usa antes de crear un
   * usuario con nombre fijo, por si una ejecución anterior se interrumpió sin teardown.
   */
  deleteUserIfExists(username: string): void {
    const row = this.db
      .prepare("SELECT id FROM users WHERE username = ?")
      .get(username) as { id: number } | undefined;
    if (row === undefined) return;
    const accountIds = (
      this.db.prepare("SELECT account_id FROM accounts WHERE owner_id = ?").all(row.id) as {
        account_id: string;
      }[]
    ).map((account) => account.account_id);
    this.cleanupTestData({ accountIds, userIds: [row.id], idempotencyKeys: [] });
  }

  // ---------- Limpieza garantizada (teardown de fixtures) ----------

  cleanupTestData(registry: TestDataRegistry): void {
    const deleteTransfers = this.db.prepare(
      "DELETE FROM transfers WHERE from_account = ? OR to_account = ?",
    );
    const deleteKeysByBody = this.db.prepare(
      "DELETE FROM idempotency_keys WHERE response_body LIKE ?",
    );
    const deleteAccount = this.db.prepare("DELETE FROM accounts WHERE account_id = ?");
    const deleteKey = this.db.prepare("DELETE FROM idempotency_keys WHERE key = ?");
    const deleteKeysByUser = this.db.prepare("DELETE FROM idempotency_keys WHERE user_id = ?");
    const deleteUser = this.db.prepare("DELETE FROM users WHERE id = ?");

    const cleanup = this.db.transaction(() => {
      for (const accountId of registry.accountIds) {
        deleteTransfers.run(accountId, accountId);
        deleteKeysByBody.run(`%${accountId}%`);
        deleteAccount.run(accountId);
      }
      for (const key of registry.idempotencyKeys) {
        deleteKey.run(key);
      }
      for (const userId of registry.userIds) {
        deleteKeysByUser.run(userId);
        deleteUser.run(userId);
      }
    });
    cleanup();
  }

  close(): void {
    this.db.close();
  }
}
