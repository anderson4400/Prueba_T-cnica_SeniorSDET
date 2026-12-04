"""Smoke/unit del clasificador (sin servidor): la lógica en proceso coincide con el golden dataset.
Corre en el gate en milisegundos; la suite de evals valida además el contrato HTTP y la latencia."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.routers.ai import ClassifyResponse, classify

DATASET = json.loads((Path(__file__).parents[1] / "evals" / "dataset.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", DATASET["cases"], ids=[c["id"] for c in DATASET["cases"]])
def test_classifier_matches_golden_label(case: dict) -> None:
    result = classify(case["input"]["description"], case["input"]["amount"])
    assert isinstance(result, ClassifyResponse)
    assert {"category": result.category.value, "risk_level": result.risk_level.value} == case["expected"]
    assert 0.0 <= result.confidence <= 1.0
    assert result.reason.startswith("rule=")
