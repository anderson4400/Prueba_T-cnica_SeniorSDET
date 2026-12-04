import { existsSync } from "node:fs";
import path from "node:path";
import dotenv from "dotenv";

export const PROJECT_ROOT = path.resolve(__dirname, "..", "..");

dotenv.config({ path: path.join(PROJECT_ROOT, ".env") });

function requiredString(name: string): string {
  const value = process.env[name]?.trim();
  if (value === undefined || value === "") {
    throw new Error(
      `[env] Variable obligatoria ausente: ${name}. Copia .env.example a .env y configura el entorno.`,
    );
  }
  return value;
}

function requiredUrl(name: string): string {
  const raw = requiredString(name);
  let parsed: URL;
  try {
    parsed = new URL(raw);
  } catch {
    throw new Error(`[env] ${name} debe ser una URL válida, recibido: "${raw}"`);
  }
  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
    throw new Error(`[env] ${name} debe usar protocolo http/https, recibido: "${parsed.protocol}"`);
  }
  return raw.replace(/\/+$/, "");
}

function requiredDbPath(name: string): string {
  const raw = requiredString(name);
  const resolved = path.isAbsolute(raw) ? raw : path.resolve(PROJECT_ROOT, raw);
  if (!existsSync(resolved)) {
    throw new Error(
      `[env] ${name} no apunta a un archivo existente: "${resolved}". ` +
        "Levanta el mini-SUT una vez (ver README) o corrige la ruta en .env.",
    );
  }
  return resolved;
}

function booleanFlag(name: string, fallback: boolean): boolean {
  const raw = process.env[name]?.trim().toLowerCase();
  if (raw === undefined || raw === "") return fallback;
  if (raw === "true" || raw === "1") return true;
  if (raw === "false" || raw === "0") return false;
  throw new Error(`[env] ${name} debe ser "true" o "false", recibido: "${raw}"`);
}

function optionalPositiveInt(name: string, fallback?: number): number | undefined {
  const raw = process.env[name]?.trim();
  if (raw === undefined || raw === "") return fallback;
  const parsed = Number.parseInt(raw, 10);
  if (Number.isNaN(parsed) || parsed <= 0) {
    throw new Error(`[env] ${name} debe ser un entero positivo, recibido: "${raw}"`);
  }
  return parsed;
}

export interface Env {
  readonly baseUrl: string;
  readonly apiBaseUrl: string;
  readonly dbPath: string;
  readonly testUser: string;
  readonly testPassword: string;
  /** Password de los usuarios UI por worker (qa_ui_w0, qa_ui_w1, ...). */
  readonly uiTestPassword: string;
  readonly allowInsecureTls: boolean;
  readonly workers: number | undefined;
  readonly testTimeoutMs: number;
}

export const env: Env = {
  baseUrl: requiredUrl("BASE_URL"),
  apiBaseUrl: requiredUrl("API_BASE_URL"),
  dbPath: requiredDbPath("DB_PATH"),
  testUser: requiredString("TEST_USER"),
  testPassword: requiredString("TEST_PASSWORD"),
  uiTestPassword: requiredString("UI_TEST_PASSWORD"),
  allowInsecureTls: booleanFlag("ALLOW_INSECURE_TLS", false),
  workers: optionalPositiveInt("WORKERS"),
  testTimeoutMs: optionalPositiveInt("TEST_TIMEOUT_MS", 30_000) ?? 30_000,
};
