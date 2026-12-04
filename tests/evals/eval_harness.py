"""Núcleo del AI Evaluation Harness: dataset, esquema estricto y una ejecución única contra el
endpoint real (los fixtures de pytest que lo exponen están en conftest.py)."""

from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import httpx
from jsonschema import Draft202012Validator

EVALS_DIR = Path(__file__).parent
REPO_ROOT = EVALS_DIR.parent.parent
DATASET_PATH = EVALS_DIR / "dataset.json"
REPORT_PATH = Path(os.environ.get("EVAL_REPORT_DIR", REPO_ROOT / "reports" / "evals")) / "latest.json"

TARGET_URL = os.environ.get("EVAL_TARGET_URL", "http://localhost:8000").rstrip("/")
ENDPOINT = "/api/v1/ai/classify-transfer"
MAX_LATENCY_MS = float(os.environ.get("EVAL_MAX_LATENCY_MS", "300"))
MIN_ACCURACY = float(os.environ.get("EVAL_MIN_ACCURACY", "0.85"))

CATEGORIES = ["UTILITIES", "PAYROLL", "P2P", "MERCHANT", "SUSPICIOUS", "BLOCKED"]
RISK_LEVELS = ["LOW", "MEDIUM", "HIGH"]

# Contrato estricto de la respuesta: tipos, enums, rango de confidence y SIN campos extra.
RESPONSE_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "required": ["category", "risk_level", "confidence", "reason"],
    "properties": {
        "category": {"type": "string", "enum": CATEGORIES},
        "risk_level": {"type": "string", "enum": RISK_LEVELS},
        "confidence": {"type": "number", "minimum": 0.0, "maximum": 1.0},
        "reason": {"type": "string", "minLength": 1},
    },
}
SCHEMA_VALIDATOR = Draft202012Validator(RESPONSE_SCHEMA)


def load_dataset() -> dict:
    return json.loads(DATASET_PATH.read_text(encoding="utf-8"))


def schema_errors(body: object) -> list[str]:
    return [f"{'/'.join(map(str, e.path)) or '<root>'}: {e.message}" for e in SCHEMA_VALIDATOR.iter_errors(body)]


@dataclass
class EvalResult:
    id: str
    group: str
    expected: dict
    forbidden: dict | None
    status_code: int
    latency_ms: float
    response: object
    schema_errors: list[str] = field(default_factory=list)

    @property
    def correct(self) -> bool:
        return (
            self.status_code == 200
            and not self.schema_errors
            and isinstance(self.response, dict)
            and all(self.response.get(k) == v for k, v in self.expected.items())
        )


@dataclass
class EvalRun:
    results: dict[str, EvalResult]

    @property
    def accuracy(self) -> float:
        return sum(r.correct for r in self.results.values()) / len(self.results)

    def summary(self) -> dict:
        groups: dict[str, list[EvalResult]] = {}
        for result in self.results.values():
            groups.setdefault(result.group, []).append(result)
        latencies = sorted(r.latency_ms for r in self.results.values())
        return {
            "cases": len(self.results),
            "accuracy": round(self.accuracy, 4),
            "min_accuracy": MIN_ACCURACY,
            "accuracy_by_group": {g: round(sum(r.correct for r in rs) / len(rs), 4) for g, rs in groups.items()},
            "max_latency_ms": round(latencies[-1], 2),
            "latency_budget_ms": MAX_LATENCY_MS,
            "schema_violations": sum(bool(r.schema_errors) for r in self.results.values()),
            "misclassified": [r.id for r in self.results.values() if not r.correct],
        }


class TargetUnavailableError(RuntimeError):
    pass


def run_evaluation(dataset: dict) -> EvalRun:
    """Evalúa TODO el dataset una sola vez contra el SUT y deja el reporte en reports/evals/latest.json."""
    results: dict[str, EvalResult] = {}
    with httpx.Client(base_url=TARGET_URL, timeout=10.0) as client:
        try:
            client.get("/healthz").raise_for_status()  # también precalienta la conexión
        except httpx.HTTPError as exc:
            raise TargetUnavailableError(
                f"El SUT no responde en {TARGET_URL} ({exc}). Levántalo o ajusta EVAL_TARGET_URL."
            ) from exc
        for case in dataset["cases"]:
            started = time.perf_counter()
            response = client.post(ENDPOINT, json=case["input"])
            latency_ms = (time.perf_counter() - started) * 1000
            try:
                body: object = response.json()
                errors = schema_errors(body)
            except ValueError:
                body, errors = response.text, ["la respuesta no es JSON"]
            results[case["id"]] = EvalResult(
                id=case["id"], group=case["group"], expected=case["expected"], forbidden=case.get("forbidden"),
                status_code=response.status_code, latency_ms=round(latency_ms, 2), response=body,
                schema_errors=errors,
            )
    run = EvalRun(results)
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(json.dumps({
        "suite": "evals",
        "generated_at": datetime.now(UTC).isoformat(),
        "target": TARGET_URL + ENDPOINT,
        "dataset": {"name": dataset["name"], "version": dataset["version"]},
        "summary": run.summary(),
        "results": [{**asdict(r), "correct": r.correct} for r in results.values()],
    }, indent=2, ensure_ascii=False), encoding="utf-8")
    return run
