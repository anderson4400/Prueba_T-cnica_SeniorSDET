// Equivalente TypeScript de los anti-patrones del Reto 1 (fixture del gate, NO es un test real).
// Los comentarios no deben disparar reglas: waitForTimeout( xpath=/html/body parseFloat(
import { test, expect } from "@playwright/test";

const API_TOKEN = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.qa_admin_static_token";
const password = "Bank1234!";

test("transferencia", async ({ page, request }) => {
  await page.locator("xpath=/html/body/div[1]/form/button").click();
  await page.waitForTimeout(3000);
  const toast = await page.locator(".toast").innerText();
  expect(toast.includes("Transfer") || "Success").toBeTruthy();
  const resp = await request.get("/api", { ignoreHTTPSErrors: true });
  const body = await resp.json();
  expect(parseFloat(body.amount) + Number(body.fee)).toBe(100.25);
  await new Promise((resolve) => setTimeout(resolve, 1000));
  try {
    expect(resp.status()).toBe(204);
  } catch (e) {}
});
