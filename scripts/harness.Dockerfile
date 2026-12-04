# AI Harness (Reto 5) + servidor MCP (Reto 6): gate, evals del clasificador y tests MCP.
# Contexto de build: raíz del repo (ver .dockerignore). Sin node_modules: la etapa `tsc`
# del gate queda "skipped" aquí; el typecheck TS lo cubre la imagen de Playwright.
FROM python:3.13-slim

WORKDIR /repo

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

COPY requirements.txt requirements-dev.txt ./
RUN pip install --no-cache-dir -r requirements-dev.txt

COPY . .

RUN useradd --uid 1000 --create-home harness \
    && mkdir -p /repo/reports \
    && chown -R harness:harness /repo
USER harness

# Gate primero (si falla, no se ejecutan las evals); el exit code se propaga al pipeline.
CMD ["sh", "-c", "python scripts/ai_harness_gate.py && python -m pytest tests/evals -q --junitxml=reports/evals/junit.xml && python -m pytest tests/mcp -q --junitxml=reports/mcp/junit.xml"]
