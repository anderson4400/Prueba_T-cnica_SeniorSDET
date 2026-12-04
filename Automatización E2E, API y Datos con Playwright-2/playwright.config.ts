import { defineConfig, devices } from "@playwright/test";
import { env } from "./src/config/env";

/** Rutas de salida configurables: en CI, API y E2E corren en contenedores paralelos y
 *  cada uno escribe en su propia carpeta (ver oci/ci.sh). Los defaults son los de siempre. */
const VIDEO_MODES = ["off", "on", "retain-on-failure", "on-first-retry"] as const;
type VideoMode = (typeof VIDEO_MODES)[number];
const outputDir = process.env.PW_OUTPUT_DIR || "./test-results";
const htmlDir = process.env.PW_HTML_DIR || "playwright-report";
const junitFile = process.env.PW_JUNIT_FILE || "results/junit.xml";
const videoMode = (process.env.PW_VIDEO || "off") as VideoMode;
if (!VIDEO_MODES.includes(videoMode)) {
  throw new Error(`PW_VIDEO inválido: "${videoMode}". Valores: ${VIDEO_MODES.join(", ")}`);
}

/**
 * Configuración de Playwright — Reto 2.
 * - Proyectos separados: `e2e-ui` (chromium) y `api-db` (solo APIRequestContext + SQLite).
 * - Paralelismo total: cero estado compartido entre tests (fixtures aisladas).
 * - Evidencias solo en fallo: trace + screenshot (+ video con PW_VIDEO); reporters HTML y JUnit para CI/CD.
 * - El mini-SUT se arranca de forma externa (docker compose / uvicorn); ver README.
 */
export default defineConfig({
  testDir: "./tests",
  outputDir,
  fullyParallel: true,
  forbidOnly: Boolean(process.env.CI),
  retries: process.env.CI ? 1 : 0,
  workers: env.workers,
  timeout: env.testTimeoutMs,
  expect: { timeout: 10_000 },
  reporter: [
    ["list"],
    ["html", { outputFolder: htmlDir, open: "never" }],
    ["junit", { outputFile: junitFile }],
  ],
  use: {
    baseURL: env.baseUrl,
    ignoreHTTPSErrors: env.allowInsecureTls,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
    video: videoMode,
    actionTimeout: 15_000,
  },
  projects: [
    {
      name: "e2e-ui",
      testDir: "./tests/e2e",
      use: { ...devices["Desktop Chrome"] },
    },
    {
      name: "api-db",
      testDir: "./tests/api",
    },
  ],
});
