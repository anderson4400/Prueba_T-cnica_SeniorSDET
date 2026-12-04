"""Tests del propio AI Harness Gate: detecta cada anti-patrón del Reto 1 en la línea exacta,
no reporta falsos positivos sobre el código real del repositorio y respeta su contrato CLI."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import ai_harness_gate as gate
import pytest

FIXTURES = Path(__file__).parent / "fixtures"
RETO1 = FIXTURES / "reto1_bad_suite.py"
EXTRA = FIXTURES / "extra_antipatterns.py"
TS_BAD = FIXTURES / "bad_suite.spec.ts"
GATE_SCRIPT = gate.REPO_ROOT / "scripts" / "ai_harness_gate.py"


def line_of(path: Path, snippet: str, occurrence: int = 1) -> int:
    """Número de línea (1-based) de la n-ésima aparición de `snippet`, para no hardcodear líneas."""
    hits = [n for n, text in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1) if snippet in text]
    assert len(hits) >= occurrence, f"'{snippet}' no aparece {occurrence} vez/veces en {path.name}"
    return hits[occurrence - 1]


def found(violations: list[gate.Violation]) -> set[tuple[str, int]]:
    return {(v.rule, v.line) for v in violations}


# ---------- Reto 1 (código literal del enunciado) ----------

RETO1_EXPECTED = [
    ("AIH001", 'assert "Transfer" in toast or "Success"', 1),
    ("AIH001", "assert resp.status_code == 200 or 201", 1),
    ("AIH002", "page.wait_for_timeout(5000)", 1),
    ("AIH002", "page.wait_for_timeout(3000)", 1),
    ("AIH004", "verify=False", 1),
    ("AIH004", "verify=False", 2),
    ("AIH005", "float(latest", 1),
    # Fragmentos (no el literal completo) para que este archivo no contenga XPaths absolutos.
    ("AIH006", "form/input[1]", 1),
    ("AIH006", "form/input[2]", 1),
    ("AIH006", "form/button", 1),
    ("AIH007", "TOKEN = ", 1),
    ("AIH008", "except Exception as e:", 1),
]


@pytest.mark.parametrize(("rule", "snippet", "occurrence"), RETO1_EXPECTED,
                         ids=[f"{r}-{s[:30]}-{o}" for r, s, o in RETO1_EXPECTED])
def test_reto1_antipattern_detected_on_exact_line(rule: str, snippet: str, occurrence: int) -> None:
    violations = gate.check_python_file(RETO1)
    assert (rule, line_of(RETO1, snippet, occurrence)) in found(violations)


def test_reto1_every_violation_has_actionable_fields() -> None:
    for violation in gate.check_python_file(RETO1):
        assert violation.file.endswith("reto1_bad_suite.py")
        assert violation.line > 0
        assert violation.rule in gate.RULES
        assert violation.message and violation.fix


# ---------- Anti-patrones adicionales (Python) ----------

EXTRA_EXPECTED = [
    ("AIH007", 'API_PASSWORD = "Sup3rS3cret!"'),
    ("AIH003", "time.sleep(2)"),
    ("AIH003", "pause(1)"),
    ("AIH007", 'password="Bank1234!"'),
    ("AIH008", "except AssertionError:"),
    ("AIH009", "except ValueError:"),
]


@pytest.mark.parametrize(("rule", "snippet"), EXTRA_EXPECTED, ids=[r for r, _ in EXTRA_EXPECTED])
def test_extra_python_antipattern_detected(rule: str, snippet: str) -> None:
    assert (rule, line_of(EXTRA, snippet)) in found(gate.check_python_file(EXTRA))


# ---------- Equivalentes TypeScript ----------

TS_EXPECTED = [
    ("AIH007", "const API_TOKEN"),
    ("AIH007", 'const password = "Bank1234!"'),
    ("AIH006", 'locator("xpath=/html/body'),
    ("AIH002", "await page.waitForTimeout(3000)"),
    ("AIH001", '|| "Success"'),
    ("AIH004", "ignoreHTTPSErrors: true"),
    ("AIH005", "parseFloat(body.amount)"),
    ("AIH003", "setTimeout(resolve"),
    ("AIH009", "} catch (e) {}"),
]


@pytest.mark.parametrize(("rule", "snippet"), TS_EXPECTED, ids=[f"{r}-{s[:20]}" for r, s in TS_EXPECTED])
def test_typescript_antipattern_detected(rule: str, snippet: str) -> None:
    assert (rule, line_of(TS_BAD, snippet)) in found(gate.check_typescript_file(TS_BAD))


def test_typescript_comments_do_not_trigger_rules() -> None:
    comment_lines = {line_of(TS_BAD, "// Los comentarios no deben")}
    assert not {v.line for v in gate.check_typescript_file(TS_BAD)} & comment_lines


# ---------- Sin falsos positivos sobre el código real ----------


def test_repository_code_has_no_custom_rule_violations() -> None:
    py_files = gate._iter_files([p for p in gate.DEFAULT_PY_TARGETS if p.exists()], (".py",), None)
    ts_files = gate._iter_files([p for p in gate.DEFAULT_TS_TARGETS if p.exists()], gate.TS_SUFFIXES, None)
    assert py_files and ts_files, "el gate debe encontrar código Python y TypeScript que analizar"
    assert not any(f.is_relative_to(FIXTURES) for f in py_files + ts_files), "los fixtures deben excluirse"
    violations = [v for f in py_files for v in gate.check_python_file(f)]
    violations += [v for f in ts_files for v in gate.check_typescript_file(f)]
    assert violations == [], "\n".join(f"{v.file}:{v.line} {v.rule} {v.message}" for v in violations)


# ---------- Contrato CLI ----------


def run_cli(*args: str, tmp_path: Path) -> tuple[int, dict]:
    proc = subprocess.run(
        [sys.executable, str(GATE_SCRIPT), "--skip-smoke", "--quiet", "--output", str(tmp_path / "r.json"), *args],
        capture_output=True, text=True, encoding="utf-8", timeout=300, check=False, cwd=gate.REPO_ROOT,
    )
    return proc.returncode, json.loads(proc.stdout)


def test_cli_fails_with_structured_json_on_bad_code(tmp_path: Path) -> None:
    code, report = run_cli("--path", "tests/gate/fixtures", tmp_path=tmp_path)
    assert code == 1
    assert report["passed"] is False
    assert report["stages"]["python_rules"]["status"] == "failed"
    assert report["stages"]["typescript_rules"]["status"] == "failed"
    assert {"AIH001", "AIH002", "AIH004", "AIH006", "AIH008"} <= set(report["summary"]["by_rule"])
    first = report["violations"][0]
    assert {"rule", "file", "line", "column", "message", "fix", "stage"} <= set(first)
    assert json.loads((tmp_path / "r.json").read_text(encoding="utf-8")) == report


@pytest.mark.parametrize("bad_path", ["../../etc/passwd", "..", "/etc", "no/existe"])
def test_cli_rejects_paths_outside_repository(tmp_path: Path, bad_path: str) -> None:
    code, report = run_cli("--path", bad_path, tmp_path=tmp_path)
    assert code == 2
    assert report["passed"] is False and "error" in report


def test_cli_passes_on_clean_path(tmp_path: Path) -> None:
    code, report = run_cli("--path", "app", tmp_path=tmp_path)
    assert code == 0, report["violations"]
    assert report["passed"] is True
    assert report["stages"]["ruff"]["status"] == "passed"
