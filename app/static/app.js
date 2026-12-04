"use strict";

const TOKEN_KEY = "sut_jwt";
const ACCOUNTS_KEY = "sut_accounts";

function getToken() {
  return sessionStorage.getItem(TOKEN_KEY);
}

/**
 * UUID v4 para Idempotency-Key. `crypto.randomUUID` solo existe en contextos
 * seguros (HTTPS o localhost); por HTTP con hostname/IP (p. ej. http://sut:8000
 * en Docker) es undefined. `crypto.getRandomValues` sí está disponible siempre.
 */
function newIdempotencyKey() {
  if (typeof crypto.randomUUID === "function") return crypto.randomUUID();
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 0x0f) | 0x40; // versión 4
  bytes[8] = (bytes[8] & 0x3f) | 0x80; // variante RFC 4122
  const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}

function showToast(type, message) {
  const container = document.getElementById("toast-container");
  if (!container) return;
  const toast = document.createElement("div");
  toast.className = `toast toast-${type}`;
  toast.setAttribute("role", type === "error" ? "alert" : "status");
  toast.dataset.testid = "toast";
  toast.textContent = message;
  container.appendChild(toast);
  setTimeout(() => toast.remove(), 6000);
}

function errorDetail(data) {
  if (data && data.detail) {
    if (typeof data.detail === "string") return data.detail;
    if (data.detail.message) return data.detail.message;
    if (Array.isArray(data.detail) && data.detail[0] && data.detail[0].msg) {
      return data.detail[0].msg;
    }
  }
  return "Error inesperado";
}

async function apiFetch(url, options = {}) {
  const token = getToken();
  const headers = Object.assign({}, options.headers || {});
  if (token) headers["Authorization"] = `Bearer ${token}`;
  let response;
  try {
    response = await fetch(url, Object.assign({}, options, { headers }));
  } catch (err) {
    const failure = new Error("Error de conexión con el servidor");
    failure.network = true;
    throw failure;
  }
  let data = null;
  try {
    data = await response.json();
  } catch (err) {
    data = null;
  }
  if (!response.ok) {
    const failure = new Error(errorDetail(data));
    failure.status = response.status;
    failure.data = data;
    throw failure;
  }
  return data;
}

function initLoginPage() {
  const form = document.getElementById("login-form");
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = document.getElementById("login-submit");
    button.disabled = true;
    try {
      const data = await apiFetch("/api/v1/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          username: document.getElementById("username").value,
          password: document.getElementById("password").value,
        }),
      });
      sessionStorage.setItem(TOKEN_KEY, data.access_token);
      sessionStorage.setItem(ACCOUNTS_KEY, JSON.stringify(data.accounts || []));
      window.location.href = "/transfers";
    } catch (err) {
      showToast("error", err.message);
      button.disabled = false;
    }
  });
}

function getAccounts() {
  try {
    return JSON.parse(sessionStorage.getItem(ACCOUNTS_KEY) || "[]");
  } catch (err) {
    return [];
  }
}

async function refreshAccountPanel() {
  const fromSelect = document.getElementById("from-account");
  const accountId = fromSelect.value;
  const balanceEl = document.querySelector("[data-testid='balance-value']");
  const historyBody = document.getElementById("history-body");
  if (!accountId) return;
  try {
    const data = await apiFetch(`/api/v1/accounts/${encodeURIComponent(accountId)}`);
    balanceEl.textContent = `${data.balance} ${data.currency}`;
    historyBody.innerHTML = "";
    for (const tx of data.recent_transfers) {
      const row = document.createElement("tr");
      row.dataset.testid = "history-row";
      const cells = [tx.id, tx.from_account, tx.to_account, tx.amount, tx.fee, tx.currency, tx.created_at];
      for (const value of cells) {
        const cell = document.createElement("td");
        cell.textContent = value;
        row.appendChild(cell);
      }
      historyBody.appendChild(row);
    }
  } catch (err) {
    balanceEl.textContent = "—";
    showToast("error", err.message);
  }
}

function initTransfersPage() {
  if (!getToken()) {
    window.location.href = "/login";
    return;
  }
  const accounts = getAccounts();
  const fromSelect = document.getElementById("from-account");
  const currencyInput = document.getElementById("currency");

  fromSelect.innerHTML = "";
  for (const account of accounts) {
    const option = document.createElement("option");
    option.value = account.account_id;
    option.textContent = `${account.account_id} (${account.currency})`;
    fromSelect.appendChild(option);
  }

  function syncCurrency() {
    const selected = accounts.find((a) => a.account_id === fromSelect.value);
    currencyInput.value = selected ? selected.currency : "";
  }

  fromSelect.addEventListener("change", () => {
    syncCurrency();
    refreshAccountPanel();
  });
  syncCurrency();
  refreshAccountPanel();

  document.getElementById("logout").addEventListener("click", () => {
    sessionStorage.removeItem(TOKEN_KEY);
    sessionStorage.removeItem(ACCOUNTS_KEY);
    window.location.href = "/login";
  });

  const form = document.getElementById("transfer-form");
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = document.getElementById("transfer-submit");
    button.disabled = true;
    try {
      const data = await apiFetch("/api/v1/transfers", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "Idempotency-Key": newIdempotencyKey(),
        },
        body: JSON.stringify({
          from_account: fromSelect.value,
          to_account: document.getElementById("to-account").value.trim(),
          amount: document.getElementById("amount").value.trim(),
          currency: currencyInput.value,
        }),
      });
      showToast(
        "success",
        `Transferencia exitosa #${data.transfer_id}: ${data.amount} ${data.currency} (comisión ${data.fee})`
      );
      await refreshAccountPanel();
    } catch (err) {
      showToast("error", `Error: ${err.message}`);
    } finally {
      button.disabled = false;
    }
  });
}

document.addEventListener("DOMContentLoaded", () => {
  const page = document.body.dataset.page;
  if (page === "login") initLoginPage();
  if (page === "transfers") initTransfersPage();
});
