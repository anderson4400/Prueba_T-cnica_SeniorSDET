import type { APIRequestContext, APIResponse } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { env } from "../config/env";

export interface TransferPayload {
  from_account: string;
  to_account: string;
  amount: string;
  currency: string;
}

export interface LoginAccount {
  account_id: string;
  currency: string;
}

export interface LoginBody {
  access_token: string;
  token_type: string;
  accounts: LoginAccount[];
}

export interface RecentTransfer {
  id: number;
  from_account: string;
  to_account: string;
  amount: string;
  fee: string;
  currency: string;
  created_at: string;
}

export interface AccountBody {
  account_id: string;
  balance: string;
  currency: string;
  recent_transfers: RecentTransfer[];
}

export interface TransferSuccessBody {
  transfer_id: number;
  idempotency_key: string;
  from_account: string;
  to_account: string;
  amount: string;
  fee: string;
  total_debited: string;
  currency: string;
  from_balance: string;
  to_balance: string;
  created_at: string;
}

export interface ApiErrorDetail {
  error_code: string;
  message: string;
}

export interface CreateTransferOptions {
  /** UUID explícito para pruebas de idempotencia. */
  idempotencyKey?: string;
  /** Omite el header por completo (caso borde de contrato). */
  omitIdempotencyKey?: boolean;
}

/**
 * Cliente HTTP delgado sobre el `APIRequestContext` de Playwright
 * (queda integrado con trace/reportes). Soporta `Authorization: Bearer`
 * e `Idempotency-Key`. No oculta errores: devuelve la respuesta cruda
 * para que el test la asevere explícitamente.
 */
export class TransferApiClient {
  private token: string | undefined;

  constructor(private readonly request: APIRequestContext) {}

  static newIdempotencyKey(): string {
    return randomUUID();
  }

  setToken(token: string | undefined): void {
    this.token = token;
  }

  async login(username: string, password: string): Promise<APIResponse> {
    return this.request.post(`${env.apiBaseUrl}/api/v1/auth/login`, {
      data: { username, password },
    });
  }

  async loginAndAuthenticate(username: string, password: string): Promise<LoginBody> {
    const response = await this.login(username, password);
    const bodyText = await response.text();
    if (response.status() !== 200) {
      throw new Error(
        `[api] Login de "${username}" falló con HTTP ${response.status()}: ${bodyText}`,
      );
    }
    const body = JSON.parse(bodyText) as LoginBody;
    this.token = body.access_token;
    return body;
  }

  async createTransfer(
    payload: TransferPayload,
    options: CreateTransferOptions = {},
  ): Promise<APIResponse> {
    const headers: Record<string, string> = { ...this.authHeaders() };
    if (options.idempotencyKey !== undefined) {
      headers["Idempotency-Key"] = options.idempotencyKey;
    } else if (!options.omitIdempotencyKey) {
      headers["Idempotency-Key"] = TransferApiClient.newIdempotencyKey();
    }
    return this.request.post(`${env.apiBaseUrl}/api/v1/transfers`, {
      data: payload,
      headers,
    });
  }

  async getAccount(accountId: string): Promise<APIResponse> {
    return this.request.get(
      `${env.apiBaseUrl}/api/v1/accounts/${encodeURIComponent(accountId)}`,
      { headers: this.authHeaders() },
    );
  }

  private authHeaders(): Record<string, string> {
    return this.token === undefined ? {} : { Authorization: `Bearer ${this.token}` };
  }
}

/**
 * Extrae el `detail` estructurado `{error_code, message}` de las respuestas
 * de error del SUT. Si la forma no coincide, FALLA (throw) en lugar de
 * devolver un valor por defecto que pueda enmascarar el problema.
 */
export async function readErrorDetail(response: APIResponse): Promise<ApiErrorDetail> {
  const body = (await response.json()) as { detail?: unknown };
  const detail = body.detail;
  if (
    typeof detail === "object" &&
    detail !== null &&
    typeof (detail as ApiErrorDetail).error_code === "string" &&
    typeof (detail as ApiErrorDetail).message === "string"
  ) {
    return detail as ApiErrorDetail;
  }
  throw new Error(
    `[api] HTTP ${response.status()} sin detail {error_code,message}: ${JSON.stringify(body)}`,
  );
}
