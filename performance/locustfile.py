"""Reto 3 — Pruebas de carga y rendimiento del mini-SUT con Locust.

Perfil de tráfico (pesos de @task):
  65 % GET  /api/v1/accounts/{id}          consulta de saldo e historial
  25 % POST /api/v1/transfers              transferencia válida, Idempotency-Key único
   5 % POST /api/v1/transfers [retry]      reintento con un Idempotency-Key ya usado
   5 % POST /api/v1/ai/classify-transfer   clasificador

Al terminar (events.quitting) se validan los SLOs y la integridad financiera en
SQLite; si algo falla, el proceso sale con código != 0 para bloquear el pipeline.

Configuración por entorno (ver README.md y .env.example):
  TARGET_HOST, LOCUST_USERS, LOCUST_SPAWN_RATE, LOCUST_RUN_TIME (las tres últimas
  las lee Locust de forma nativa), DB_PATH, PERF_USER_POOL, PERF_USER_PASSWORD,
  SLO_P95_MS, SLO_MAX_ERROR_RATE, REPORT_DIR.
"""

from __future__ import annotations

import itertools
import json
import logging
import os
import random
import uuid
from collections import deque
from datetime import UTC, datetime
from decimal import ROUND_HALF_EVEN, Decimal
from pathlib import Path

import perf_data
from locust import HttpUser, between, events, task
from locust.runners import WorkerRunner
from locust.stats import StatsEntry

log = logging.getLogger("perf")


def _required(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"[perf] Variable obligatoria ausente: {name}. Ver performance/.env.example")
    return value


TARGET_HOST = os.environ.get("TARGET_HOST", "http://localhost:8000").rstrip("/")
DB_PATH = os.environ.get("DB_PATH", str(Path(__file__).resolve().parent.parent / "data" / "sut.db"))
PERF_USER_POOL = int(os.environ.get("PERF_USER_POOL", "10"))
SLO_P95_MS = float(os.environ.get("SLO_P95_MS", "500"))
SLO_MAX_ERROR_RATE = float(os.environ.get("SLO_MAX_ERROR_RATE", "0.01"))
REPORT_DIR = Path(os.environ.get("REPORT_DIR", "reports"))
REQUEST_TIMEOUT_S = float(os.environ.get("REQUEST_TIMEOUT_S", "10"))

FEE_RATE = Decimal("0.0015")
TWO_PLACES = Decimal("0.01")

LOGIN_NAME = "POST /api/v1/auth/login"
ACCOUNT_NAME = "GET /api/v1/accounts/[id]"
TRANSFER_NAME = "POST /api/v1/transfers"
RETRY_NAME = "POST /api/v1/transfers [retry]"
AI_NAME = "POST /api/v1/ai/classify-transfer"
# El login (PBKDF2 200k) es setup de cada usuario virtual, no tráfico de negocio:
# cuenta para la tasa de error pero no para el p95.
BUSINESS_ENDPOINTS = {ACCOUNT_NAME, TRANSFER_NAME, RETRY_NAME, AI_NAME}

SERVER_ERROR = "SERVER_ERROR"  # 5xx, timeouts y errores de conexión
UNEXPECTED = "UNEXPECTED"  # 4xx o respuesta inválida en tráfico que debía ser válido

AI_DESCRIPTIONS = [
    "Pago factura de luz",
    "Pago de nómina quincena",
    "Compra en supermercado",
    "Transferencia a amigo por almuerzo",
    "Pago de renta",
    "Reembolso a familiar",
    "Pago servicio de internet",
]
AI_CATEGORIES = {"UTILITIES", "PAYROLL", "P2P", "MERCHANT", "SUSPICIOUS", "BLOCKED"}

_user_sequence = itertools.count()
_setup_error: str | None = None


def _fee(amount: Decimal) -> Decimal:
    return (amount * FEE_RATE).quantize(TWO_PLACES, rounding=ROUND_HALF_EVEN)


def _fail(response, kind: str, detail: str) -> None:
    response.failure(f"{kind}: HTTP {response.status_code} {detail}")


def _check_status(response, expected: int) -> bool:
    """Marca el fallo clasificado; devuelve True si el status es el esperado."""
    if response.status_code == expected:
        return True
    if response.status_code == 0 or response.status_code >= 500:
        _fail(response, SERVER_ERROR, "(5xx, timeout o conexión)")
    else:
        _fail(response, UNEXPECTED, response.text[:200])
    return False


class TransfersUser(HttpUser):
    host = TARGET_HOST
    wait_time = between(0.5, 1.5)

    def on_start(self) -> None:
        perf_user = perf_data.perf_users(PERF_USER_POOL)[next(_user_sequence) % PERF_USER_POOL]
        self.accounts = perf_user.accounts
        self.completed: deque[tuple[str, dict, int]] = deque(maxlen=20)
        self.token = None
        with self.client.post(
            "/api/v1/auth/login",
            json={"username": perf_user.username, "password": _required("PERF_USER_PASSWORD")},
            name=LOGIN_NAME,
            timeout=REQUEST_TIMEOUT_S,
            catch_response=True,
        ) as response:
            if _check_status(response, 200):
                self.token = response.json()["access_token"]
                response.success()
        if self.token is None:
            self.stop()  # sin sesión no hay tráfico válido que generar

    @property
    def auth(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}

    @task(65)
    def get_account(self) -> None:
        account_id = random.choice(self.accounts)
        with self.client.get(
            f"/api/v1/accounts/{account_id}",
            headers=self.auth,
            name=ACCOUNT_NAME,
            timeout=REQUEST_TIMEOUT_S,
            catch_response=True,
        ) as response:
            if not _check_status(response, 200):
                return
            body = response.json()
            if body.get("account_id") != account_id or Decimal(body["balance"]) < 0:
                _fail(response, UNEXPECTED, f"cuerpo inválido: {response.text[:200]}")
                return
            response.success()

    @task(25)
    def transfer(self) -> None:
        self._transfer()

    @task(5)
    def retry_transfer(self) -> None:
        if not self.completed:
            self._transfer()  # aún no hay nada que reintentar: genera la primera transferencia
            return
        key, payload, transfer_id = random.choice(self.completed)
        with self.client.post(
            "/api/v1/transfers",
            json=payload,
            headers={**self.auth, "Idempotency-Key": key},
            name=RETRY_NAME,
            timeout=REQUEST_TIMEOUT_S,
            catch_response=True,
        ) as response:
            if not _check_status(response, 201):
                return
            if response.json().get("transfer_id") != transfer_id:
                _fail(response, UNEXPECTED, f"el reintento no devolvió la transferencia original #{transfer_id}")
                return
            response.success()

    @task(5)
    def classify(self) -> None:
        payload = {
            "description": random.choice(AI_DESCRIPTIONS),
            "amount": f"{random.randint(100, 900000) / 100:.2f}",
        }
        with self.client.post(
            "/api/v1/ai/classify-transfer",
            json=payload,
            name=AI_NAME,
            timeout=REQUEST_TIMEOUT_S,
            catch_response=True,
        ) as response:
            if not _check_status(response, 200):
                return
            if response.json().get("category") not in AI_CATEGORIES:
                _fail(response, UNEXPECTED, f"categoría inválida: {response.text[:200]}")
                return
            response.success()

    def _transfer(self) -> None:
        source, destination = random.sample(self.accounts, 2)
        amount = Decimal(random.randint(100, 50000)) / 100  # 1.00 .. 500.00
        payload = {
            "from_account": source,
            "to_account": destination,
            "amount": f"{amount:.2f}",
            "currency": perf_data.PERF_CURRENCY,
        }
        key = str(uuid.uuid4())
        with self.client.post(
            "/api/v1/transfers",
            json=payload,
            headers={**self.auth, "Idempotency-Key": key},
            name=TRANSFER_NAME,
            timeout=REQUEST_TIMEOUT_S,
            catch_response=True,
        ) as response:
            if not _check_status(response, 201):
                return
            body = response.json()
            if body.get("fee") != f"{_fee(amount):.2f}":
                _fail(response, UNEXPECTED, f"comisión incorrecta: {body.get('fee')} != {_fee(amount):.2f}")
                return
            self.completed.append((key, payload, body["transfer_id"]))
            response.success()


# ---------------------------------------------------------------------------
# Setup de datos y validación post-carga (solo en el proceso master/local)
# ---------------------------------------------------------------------------


@events.test_start.add_listener
def provision_perf_users(environment, **_kwargs) -> None:
    global _setup_error
    if isinstance(environment.runner, WorkerRunner):
        return
    try:
        _required("PERF_USER_PASSWORD")
        perf_data.provision(DB_PATH, PERF_USER_POOL, os.environ["PERF_USER_PASSWORD"])
        log.info("[perf] %s usuarios de carga provisionados en %s", PERF_USER_POOL, DB_PATH)
    except Exception as exc:  # el error se reporta y hace fallar el proceso en quitting
        _setup_error = str(exc)
        log.error("[perf] No se pudo preparar la prueba: %s", exc)
        environment.runner.quit()


def _business_p95(stats) -> float:
    aggregate = StatsEntry(stats, "business", "", use_response_times_cache=False)
    for (name, _method), entry in stats.entries.items():
        if name in BUSINESS_ENDPOINTS:
            aggregate.extend(entry)
    if aggregate.num_requests == 0:
        return float("inf")
    return float(aggregate.get_response_time_percentile(0.95))


def _count_errors(stats, kind: str) -> int:
    return sum(error.occurrences for error in stats.errors.values() if str(error.error).startswith(kind))


@events.quitting.add_listener
def validate_slos(environment, **_kwargs) -> None:
    if isinstance(environment.runner, WorkerRunner):
        return
    stats = environment.stats
    total = stats.total.num_requests
    failures = stats.total.num_failures
    error_rate = failures / total if total else 1.0
    p95 = _business_p95(stats)

    checks: dict[str, bool] = {"setup_ok": _setup_error is None, "traffic_generated": total > 0}
    checks["p95_under_slo"] = p95 < SLO_P95_MS
    checks["error_rate_under_slo"] = error_rate < SLO_MAX_ERROR_RATE

    integrity = None
    if _setup_error is None:
        try:
            integrity = perf_data.verify_integrity(DB_PATH, PERF_USER_POOL)
            checks.update({f"integrity_{name}": ok for name, ok in integrity.checks.items()})
        except Exception as exc:
            checks["integrity_verifiable"] = False
            log.error("[perf] No se pudo verificar la integridad: %s", exc)

    passed = all(checks.values())
    report = {
        "generated_at": datetime.now(UTC).isoformat(),
        "target_host": TARGET_HOST,
        "passed": passed,
        "checks": checks,
        "slo": {"p95_ms_max": SLO_P95_MS, "error_rate_max": SLO_MAX_ERROR_RATE},
        "metrics": {
            "requests": total,
            "failures": failures,
            "error_rate": round(error_rate, 6),
            "server_errors_5xx_timeouts": _count_errors(stats, SERVER_ERROR),
            "unexpected_4xx_or_invalid": _count_errors(stats, UNEXPECTED),
            "business_p95_ms": p95,
            "per_endpoint": {
                name: {
                    "requests": entry.num_requests,
                    "failures": entry.num_failures,
                    "share": round(entry.num_requests / total, 4) if total else 0,
                    "p95_ms": entry.get_response_time_percentile(0.95),
                }
                for (name, _method), entry in sorted(stats.entries.items())
            },
        },
        "integrity": integrity.details if integrity else None,
        "setup_error": _setup_error,
    }
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    (REPORT_DIR / "slo_report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    for name, ok in checks.items():
        log.info("[SLO] %-36s %s", name, "OK" if ok else "FALLA")
    log.info("[SLO] p95 negocio=%.0f ms (máx %.0f) | error rate=%.4f%% (máx %.2f%%)",
             p95, SLO_P95_MS, error_rate * 100, SLO_MAX_ERROR_RATE * 100)
    if not passed:
        log.error("[SLO] Prueba de carga RECHAZADA: ver %s", REPORT_DIR / "slo_report.json")
        environment.process_exit_code = 1
    else:
        log.info("[SLO] Prueba de carga APROBADA")
        environment.process_exit_code = 0
