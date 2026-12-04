#!/usr/bin/env python3
"""AI Harness Gate (Reto 5, Parte A): feedback loop determinístico para humanos y agentes de IA.

Etapas (todas producen violaciones con archivo, línea, regla y cómo corregirla):
  1. ruff               linter de Python (config en pyproject.toml)
  2. python_rules       reglas AST con los anti-patrones del Reto 1 (AIH001..AIH009)
  3. typescript_rules   las mismas reglas sobre la suite Playwright TypeScript
  4. tsc                typecheck de la suite TypeScript (si node_modules está instalado)
  5. smoke              pytest rápido: tests del propio gate + unit del clasificador

Salida: JSON por stdout (y en --output); resumen legible por stderr.
Exit code: 0 = todo OK, 1 = alguna regla/etapa falló, 2 = uso inválido (p. ej. ruta fuera del repo).

Uso:
  python scripts/ai_harness_gate.py                     # todo el repositorio
  python scripts/ai_harness_gate.py --path app          # solo una ruta (dentro del repo)
  python scripts/ai_harness_gate.py --skip-smoke        # sin pytest (p. ej. desde un agente)
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ET  # noqa: S405 - solo parsea el JUnit que genera nuestro propio pytest
from dataclasses import asdict, dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
PLAYWRIGHT_DIR = REPO_ROOT / "Automatización E2E, API y Datos con Playwright-2"
DEFAULT_REPORT = REPO_ROOT / "reports" / "ai-harness" / "gate_report.json"

DEFAULT_PY_TARGETS = [REPO_ROOT / name for name in ("app", "performance", "scripts", "tests", "mcp_server")]
DEFAULT_TS_TARGETS = [PLAYWRIGHT_DIR / "src", PLAYWRIGHT_DIR / "tests", PLAYWRIGHT_DIR / "playwright.config.ts"]
SMOKE_TARGETS = ["tests/gate", "tests/unit"]
# Las reglas TS son para código de PRUEBAS (la suite Playwright); el .js del frontend del SUT
# usa legítimamente setTimeout para cerrar toasts, por eso no se incluye `.js`.
TS_SUFFIXES = (".ts", ".tsx")

EXCLUDED_DIR_NAMES = {
    "node_modules", ".venv", "venv", "__pycache__", ".git", ".opencode",
    "playwright-report", "test-results", "results", "reports", "data",
}
# Código malo a propósito: solo se analiza si se pide explícitamente con --path.
EXCLUDED_PATHS = [REPO_ROOT / "tests" / "gate" / "fixtures"]

# id -> (nombre, qué está mal, cómo corregirlo). Mismos IDs que AGENTS.md.
RULES: dict[str, tuple[str, str, str]] = {
    "AIH001": (
        "assert-always-true",
        "Aserción con `or` sobre un literal: siempre es verdadera (falso positivo en verde).",
        "Compara cada valor explícitamente: `assert status in (200, 201)` / `expect(x).toBe(201)`.",
    ),
    "AIH002": (
        "fixed-wait",
        "Espera fija (`wait_for_timeout`/`waitForTimeout`): lenta y flaky.",
        "Espera reactiva: `expect(locator).to_be_visible()`, `wait_for_response`, `waitForURL`.",
    ),
    "AIH003": (
        "sleep",
        "`time.sleep`/`setTimeout`/`sleep` en código de pruebas: oculta condiciones de carrera.",
        "Sincroniza con el evento real (respuesta de red, estado del DOM, polling con `expect.poll`).",
    ),
    "AIH004": (
        "tls-verification-disabled",
        "Verificación TLS desactivada (`verify=False`, `ignoreHTTPSErrors: true`, `rejectUnauthorized: false`).",
        "Usa el CA bundle del entorno; si es imprescindible en QA, actívalo SOLO vía variable de entorno.",
    ),
    "AIH005": (
        "float-money",
        "`float`/`parseFloat`/`Number` sobre dinero: errores de redondeo binario.",
        "Usa `Decimal` (Python) o `decimal.js` (TS) y compara strings/Decimal exactos.",
    ),
    "AIH006": (
        "absolute-xpath",
        "XPath absoluto (`/html/body/...`): se rompe con cualquier cambio de layout.",
        "Usa `get_by_test_id`/`getByTestId`, `get_by_role` o `get_by_label`.",
    ),
    "AIH007": (
        "hardcoded-credential",
        "Credencial/token/secreto hardcodeado en el código.",
        "Léelo de variables de entorno (`.env` fuera de git) o del gestor de secretos (OCI Vault).",
    ),
    "AIH008": (
        "swallowed-assert",
        "`try/except` que captura el fallo de un assert y solo hace pass/print/log: el test nunca falla.",
        "Elimina el try/except alrededor del assert; el cleanup va en fixtures/`finally` sin silenciar.",
    ),
    "AIH009": (
        "empty-except",
        "Bloque `except`/`catch` vacío: el error desaparece sin rastro.",
        "Maneja el error de forma explícita o deja que se propague.",
    ),
}

MONEY_WORDS = re.compile(r"amount|fee|balance|total|price|monto|saldo|comision|importe", re.IGNORECASE)
CREDENTIAL_NAMES = re.compile(r"(password|passwd|pwd|token|secret|api_?key|credential)", re.IGNORECASE)
JWT_LITERAL = re.compile(r"eyJ[\w-]{10,}\.[\w.-]{5,}")
ABSOLUTE_XPATH = re.compile(r"^\s*(xpath=)?/html(/|\[|$)", re.IGNORECASE)
SWALLOW_CALLS = {"print", "warn", "warning", "debug", "info", "log", "error", "exception"}
BROAD_EXCEPTIONS = {"Exception", "BaseException", "AssertionError"}


@dataclass
class Violation:
    rule: str
    name: str
    stage: str
    file: str
    line: int
    column: int
    message: str
    fix: str


def _rel(path: Path) -> str:
    try:
        return path.resolve().relative_to(REPO_ROOT).as_posix()
    except ValueError:
        return path.as_posix()


def _violation(rule: str, stage: str, path: Path, line: int, column: int = 0, detail: str = "") -> Violation:
    name, message, fix = RULES[rule]
    return Violation(rule, name, stage, _rel(path), line, column, f"{message}{f' [{detail}]' if detail else ''}", fix)


def _is_excluded(path: Path, explicit_root: Path | None) -> bool:
    resolved = path.resolve()
    if any(part in EXCLUDED_DIR_NAMES for part in resolved.relative_to(REPO_ROOT).parts):
        return True
    for excluded in EXCLUDED_PATHS:
        if resolved.is_relative_to(excluded) and not (explicit_root and explicit_root.is_relative_to(excluded)):
            return True
    return False


def _iter_files(targets: list[Path], suffixes: tuple[str, ...], explicit_root: Path | None) -> list[Path]:
    files: set[Path] = set()
    for target in targets:
        if target.is_file() and target.suffix in suffixes:
            files.add(target.resolve())
        elif target.is_dir():
            files.update(p.resolve() for p in target.rglob("*") if p.is_file() and p.suffix in suffixes)
    return sorted(f for f in files if not _is_excluded(f, explicit_root))


# ---------------------------------------------------------------------------
# Reglas Python (AST)
# ---------------------------------------------------------------------------


def _is_truthy_literal(node: ast.AST) -> bool:
    """`201`, `"Success"`, `True`... : un operando así hace que `a or <literal>` sea siempre verdadero."""
    return isinstance(node, ast.Constant) and bool(node.value)


def _call_name(node: ast.Call) -> str:
    func = node.func
    if isinstance(func, ast.Attribute):
        return func.attr
    if isinstance(func, ast.Name):
        return func.id
    return ""


def _is_swallowing_body(body: list[ast.stmt]) -> bool:
    """True si el handler solo hace pass/.../print/log (no re-lanza ni falla)."""
    for stmt in body:
        if isinstance(stmt, ast.Pass | ast.Continue):
            continue
        if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant):
            continue  # docstring o `...`
        if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call) and _call_name(stmt.value) in SWALLOW_CALLS:
            continue
        return False
    return True


def _catches_broadly(handler: ast.ExceptHandler) -> bool:
    if handler.type is None:
        return True
    names = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
    return any(isinstance(n, ast.Name) and n.id in BROAD_EXCEPTIONS for n in names)


class PythonRuleVisitor(ast.NodeVisitor):
    def __init__(self, path: Path) -> None:
        self.path = path
        self.violations: list[Violation] = []
        self.sleep_aliases: set[str] = set()

    def _add(self, rule: str, node: ast.AST, detail: str = "") -> None:
        self.violations.append(
            _violation(rule, "python_rules", self.path, getattr(node, "lineno", 0), getattr(node, "col_offset", 0),
                       detail)
        )

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        if node.module == "time":
            for alias in node.names:
                if alias.name == "sleep":
                    self.sleep_aliases.add(alias.asname or alias.name)
        self.generic_visit(node)

    def visit_Assert(self, node: ast.Assert) -> None:
        if isinstance(node.test, ast.BoolOp) and isinstance(node.test.op, ast.Or):
            literals = [v for v in node.test.values if _is_truthy_literal(v)]
            if literals:
                self._add("AIH001", node, f"`{ast.unparse(node.test)}`")
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        name = _call_name(node)
        func = node.func
        if name == "wait_for_timeout":
            self._add("AIH002", node)
        is_time_sleep = isinstance(func, ast.Attribute) and func.attr == "sleep" and \
            isinstance(func.value, ast.Name) and func.value.id == "time"
        if is_time_sleep or (isinstance(func, ast.Name) and func.id in self.sleep_aliases):
            self._add("AIH003", node)
        for keyword in node.keywords:
            if keyword.arg == "verify" and isinstance(keyword.value, ast.Constant) and keyword.value.value is False:
                self._add("AIH004", keyword.value, "verify=False")
            if keyword.arg and CREDENTIAL_NAMES.search(keyword.arg) and _is_secret_literal(keyword.value):
                self._add("AIH007", keyword.value, f"{keyword.arg}=<literal>")
        if isinstance(func, ast.Name) and func.id == "float" and node.args and \
                MONEY_WORDS.search(ast.unparse(node.args[0])):
            self._add("AIH005", node, f"`{ast.unparse(node)}`")
        self.generic_visit(node)

    def visit_Constant(self, node: ast.Constant) -> None:
        if isinstance(node.value, str):
            if ABSOLUTE_XPATH.search(node.value):
                self._add("AIH006", node, node.value)
            if JWT_LITERAL.search(node.value):
                self._add("AIH007", node, "literal con forma de JWT")

    def _check_credential_target(self, target: ast.AST, value: ast.AST | None) -> None:
        if isinstance(target, ast.Name) and CREDENTIAL_NAMES.search(target.id) and value is not None and \
                _is_secret_literal(value) and not JWT_LITERAL.search(str(getattr(value, "value", ""))):
            self._add("AIH007", target, f"{target.id} = <literal>")

    def visit_Assign(self, node: ast.Assign) -> None:
        for target in node.targets:
            self._check_credential_target(target, node.value)
        self.generic_visit(node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        self._check_credential_target(node.target, node.value)
        self.generic_visit(node)

    def visit_Try(self, node: ast.Try) -> None:
        guards_assert = any(isinstance(n, ast.Assert) for stmt in node.body for n in ast.walk(stmt))
        for handler in node.handlers:
            if not _is_swallowing_body(handler.body):
                continue
            if guards_assert and _catches_broadly(handler):
                self._add("AIH008", handler)
            elif all(isinstance(s, ast.Pass) or (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant))
                     for s in handler.body):
                self._add("AIH009", handler)
        self.generic_visit(node)


def _is_secret_literal(node: ast.AST) -> bool:
    return isinstance(node, ast.Constant) and isinstance(node.value, str) and len(node.value.strip()) >= 4


def check_python_file(path: Path) -> list[Violation]:
    source = path.read_text(encoding="utf-8")
    try:
        tree = ast.parse(source, filename=str(path))
    except SyntaxError as exc:  # ruff también lo reporta; aquí no se puede seguir con el AST
        return [Violation("AIH000", "syntax-error", "python_rules", _rel(path), exc.lineno or 0, exc.offset or 0,
                          f"Error de sintaxis: {exc.msg}", "Corrige la sintaxis.")]
    visitor = PythonRuleVisitor(path)
    visitor.visit(tree)
    return visitor.violations


# ---------------------------------------------------------------------------
# Reglas TypeScript (análisis estático por patrones, ignorando comentarios)
# ---------------------------------------------------------------------------

TS_LINE_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("AIH001", re.compile(r"\bexpect\s*\([^;]*\|\|")),
    ("AIH002", re.compile(r"\bwaitForTimeout\s*\(")),
    ("AIH003", re.compile(r"\b(setTimeout|sleep)\s*\(")),
    ("AIH004", re.compile(
        r"ignoreHTTPSErrors\s*:\s*true\b|rejectUnauthorized\s*:\s*false\b|NODE_TLS_REJECT_UNAUTHORIZED")),
    ("AIH005", re.compile(
        r"\bparseFloat\s*\(|\bNumber\s*\([^)]*(amount|fee|balance|total|saldo|monto)", re.IGNORECASE)),
    ("AIH006", re.compile(r"""["'`](xpath=)?/html[/\[]""", re.IGNORECASE)),
    ("AIH007", re.compile(r"""\b\w*(password|passwd|token|secret|api_?key)\w*\s*[:=]\s*["'][^"'\s]{4,}["']""",
                          re.IGNORECASE)),
    ("AIH007", JWT_LITERAL),
]
TS_EMPTY_CATCH = re.compile(r"catch\s*(\([^)]*\))?\s*\{\s*(console\.\w+\([^;]*\);?\s*)?\}")


def _strip_ts_comments(source: str) -> str:
    """Reemplaza comentarios por espacios conservando los saltos de línea (y por tanto los números de línea)."""
    def blank(match: re.Match[str]) -> str:
        return re.sub(r"[^\n]", " ", match.group(0))
    return re.sub(r"/\*.*?\*/|//[^\n]*", blank, source, flags=re.DOTALL)


def check_typescript_file(path: Path) -> list[Violation]:
    code = _strip_ts_comments(path.read_text(encoding="utf-8"))
    violations: list[Violation] = []
    for number, line in enumerate(code.splitlines(), start=1):
        seen: set[str] = set()
        for rule, pattern in TS_LINE_RULES:
            match = pattern.search(line)
            if match and rule not in seen:
                seen.add(rule)
                violations.append(_violation(rule, "typescript_rules", path, number, match.start(),
                                             line.strip()[:120]))
    for match in TS_EMPTY_CATCH.finditer(code):
        line = code.count("\n", 0, match.start()) + 1
        violations.append(_violation("AIH009", "typescript_rules", path, line, 0, match.group(0)[:80]))
    return violations


# ---------------------------------------------------------------------------
# Etapas con herramientas externas (siempre sin shell=True)
# ---------------------------------------------------------------------------


def _stage(status: str, violations: int = 0, **extra: object) -> dict[str, object]:
    return {"status": status, "violations": violations, **extra}


def run_ruff(targets: list[Path]) -> tuple[dict[str, object], list[Violation]]:
    cmd = [sys.executable, "-m", "ruff", "check", "--output-format", "json", "--no-cache", *map(str, targets)]
    try:
        proc = subprocess.run(cmd, cwd=REPO_ROOT, capture_output=True, text=True, timeout=300, check=False)
    except FileNotFoundError as exc:
        return _stage("error", 1, detail=str(exc)), []
    if proc.returncode not in (0, 1):
        return _stage("error", 1, detail=(proc.stderr or proc.stdout)[-2000:]), []
    violations = [
        Violation(
            rule=f"ruff:{item.get('code') or 'E'}", name=item.get("code") or "ruff", stage="ruff",
            file=_rel(Path(item["filename"])), line=item["location"]["row"], column=item["location"]["column"],
            message=item["message"],
            fix=(item.get("fix") or {}).get("message") or f"Ver {item.get('url') or 'docs de ruff'}",
        )
        for item in json.loads(proc.stdout or "[]")
    ]
    return _stage("passed" if not violations else "failed", len(violations)), violations


TSC_LINE = re.compile(r"^(?P<file>.+?)\((?P<line>\d+),(?P<col>\d+)\): error (?P<code>TS\d+): (?P<msg>.*)$")


def run_tsc(require: bool) -> tuple[dict[str, object], list[Violation]]:
    tsc = PLAYWRIGHT_DIR / "node_modules" / "typescript" / "bin" / "tsc"
    node = shutil.which("node")
    if node is None or not tsc.exists():
        status = "error" if require else "skipped"
        return _stage(status, 1 if require else 0, detail="node o node_modules/typescript no disponibles"), []
    proc = subprocess.run([node, str(tsc), "--noEmit", "-p", str(PLAYWRIGHT_DIR)], cwd=PLAYWRIGHT_DIR,
                          capture_output=True, text=True, timeout=300, check=False)
    violations = []
    for raw in proc.stdout.splitlines():
        match = TSC_LINE.match(raw.strip())
        if match:
            violations.append(Violation(
                rule=f"tsc:{match['code']}", name=match["code"], stage="tsc",
                file=_rel(PLAYWRIGHT_DIR / match["file"]), line=int(match["line"]), column=int(match["col"]),
                message=match["msg"], fix="Corrige el error de tipos indicado por TypeScript.",
            ))
    if proc.returncode != 0 and not violations:
        return _stage("error", 1, detail=proc.stdout[-2000:] + proc.stderr[-2000:]), []
    return _stage("passed" if proc.returncode == 0 else "failed", len(violations)), violations


def run_smoke(report_dir: Path) -> tuple[dict[str, object], list[Violation]]:
    junit = report_dir / "smoke-junit.xml"
    cmd = [sys.executable, "-m", "pytest", *SMOKE_TARGETS, "-q", "-o", "junit_family=xunit1",
           f"--junitxml={junit}"]
    started = time.perf_counter()
    proc = subprocess.run(cmd, cwd=REPO_ROOT, capture_output=True, text=True, timeout=600, check=False)
    duration = round(time.perf_counter() - started, 2)
    violations: list[Violation] = []
    summary = (proc.stdout.strip().splitlines() or [""])[-1]
    if junit.exists():
        for case in ET.parse(junit).getroot().iter("testcase"):  # noqa: S314 - archivo propio
            failure = case.find("failure")
            if failure is None:
                failure = case.find("error")
            if failure is not None:
                violations.append(Violation(
                    rule="smoke", name=case.get("name", "test"), stage="smoke",
                    file=case.get("file", ""), line=int(case.get("line") or 0) + 1, column=0,
                    message=(failure.get("message") or "")[:500],
                    fix="Ejecuta el test indicado con `pytest -k <nombre>` y corrige la causa.",
                ))
    if proc.returncode != 0 and not violations:  # p. ej. error de colección o pytest no instalado
        violations.append(Violation("smoke", "pytest", "smoke", "", 0, 0, (proc.stdout + proc.stderr)[-1500:],
                                    "Revisa la salida de pytest."))
    status = "passed" if proc.returncode == 0 else "failed"
    return _stage(status, len(violations), summary=summary, duration_s=duration), violations


# ---------------------------------------------------------------------------
# Orquestación
# ---------------------------------------------------------------------------


def resolve_target(raw: str | None) -> Path | None:
    """Valida que la ruta exista y esté DENTRO del repositorio (sin path traversal)."""
    if raw is None:
        return None
    candidate = Path(raw)
    resolved = (candidate if candidate.is_absolute() else REPO_ROOT / candidate).resolve()
    if not resolved.is_relative_to(REPO_ROOT):
        raise ValueError(f"La ruta '{raw}' está fuera del repositorio")
    if not resolved.exists():
        raise ValueError(f"La ruta '{raw}' no existe")
    return resolved


def run_gate(target: Path | None, *, skip_smoke: bool, require_tsc: bool, report_dir: Path) -> dict[str, object]:
    started = time.perf_counter()
    py_targets = [target] if target else [p for p in DEFAULT_PY_TARGETS if p.exists()]
    ts_targets = [target] if target else [p for p in DEFAULT_TS_TARGETS if p.exists()]

    stages: dict[str, dict[str, object]] = {}
    violations: list[Violation] = []

    py_files = _iter_files(py_targets, (".py",), target)
    stage, found = run_ruff([Path(f) for f in py_files]) if py_files else (_stage("skipped"), [])
    stages["ruff"] = stage
    violations += found

    found = [v for f in py_files for v in check_python_file(f)]
    stages["python_rules"] = _stage("passed" if not found else "failed", len(found), files=len(py_files))
    violations += found

    ts_files = _iter_files(ts_targets, TS_SUFFIXES, target)
    found = [v for f in ts_files for v in check_typescript_file(f)]
    stages["typescript_rules"] = _stage("passed" if not found else "failed", len(found), files=len(ts_files))
    violations += found

    if target is None or target.is_relative_to(PLAYWRIGHT_DIR):
        stage, found = run_tsc(require_tsc)
    else:
        stage, found = _stage("skipped", detail="la ruta no pertenece a la suite TypeScript"), []
    stages["tsc"] = stage
    violations += found

    if skip_smoke:
        stages["smoke"] = _stage("skipped", detail="--skip-smoke")
    else:
        stage, found = run_smoke(report_dir)
        stages["smoke"] = stage
        violations += found

    passed = not violations and all(s["status"] in ("passed", "skipped") for s in stages.values())
    by_rule: dict[str, int] = {}
    for violation in violations:
        by_rule[violation.rule] = by_rule.get(violation.rule, 0) + 1
    return {
        "tool": "ai_harness_gate",
        "version": 1,
        "passed": passed,
        "exit_code": 0 if passed else 1,
        "target": _rel(target) if target else ".",
        "duration_s": round(time.perf_counter() - started, 2),
        "stages": stages,
        "summary": {"violations": len(violations), "by_rule": dict(sorted(by_rule.items()))},
        "violations": [asdict(v) for v in sorted(violations, key=lambda v: (v.file, v.line, v.rule))],
        "rules": {rule: {"name": name, "fix": fix} for rule, (name, _msg, fix) in RULES.items()},
    }


def _print_human(report: dict[str, object]) -> None:
    out = sys.stderr
    print(f"\nAI Harness Gate — target: {report['target']}", file=out)
    for name, stage in report["stages"].items():  # type: ignore[union-attr]
        print(f"  {name:<18} {stage['status']:<8} violaciones={stage['violations']}", file=out)
    for v in report["violations"]:  # type: ignore[union-attr]
        print(f"  {v['file']}:{v['line']}:{v['column']}  {v['rule']} {v['message']}\n      -> {v['fix']}", file=out)
    print(f"  RESULTADO: {'PASSED' if report['passed'] else 'FAILED'} ({report['duration_s']}s)\n", file=out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--path", help="Ruta (dentro del repo) a analizar; por defecto todo el repositorio")
    parser.add_argument("--skip-smoke", action="store_true", help="No ejecutar el subconjunto pytest smoke/unit")
    parser.add_argument("--require-tsc", action="store_true", help="Fallar si no se puede ejecutar tsc")
    parser.add_argument("--output", default=str(DEFAULT_REPORT), help="Archivo JSON del reporte")
    parser.add_argument("--quiet", action="store_true", help="No imprimir el resumen legible por stderr")
    args = parser.parse_args(argv)
    # JSON en UTF-8 sea cual sea la consola (Windows usa cp1252): lo consumen agentes y el servidor MCP.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")

    try:
        target = resolve_target(args.path)
    except ValueError as exc:
        print(json.dumps({"tool": "ai_harness_gate", "passed": False, "exit_code": 2, "error": str(exc)}))
        return 2

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    report = run_gate(target, skip_smoke=args.skip_smoke, require_tsc=args.require_tsc, report_dir=output.parent)
    output.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False))
    if not args.quiet:
        _print_human(report)
    return int(report["exit_code"])  # type: ignore[arg-type]


if __name__ == "__main__":
    sys.exit(main())
