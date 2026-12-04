# Servidor MCP de QA (Reto 6)

Servidor [Model Context Protocol](https://modelcontextprotocol.io) que da a un agente (Claude, Cursor,
Copilot…) acceso de **solo lectura** al ecosistema de calidad del repositorio. Usa el SDK oficial
`mcp` 2.3.0 (`MCPServer`, que en la v2 sustituye a `FastMCP`).

| Tipo | Nombre | Qué hace |
|---|---|---|
| Tool | `run_ai_harness_gate(target_path)` | Gate del Reto 5 (ruff + reglas AIH + tsc) sobre una ruta relativa validada del repo → violaciones con archivo, línea, regla y fix |
| Tool | `inspect_account_readonly(account_id, limit=10)` | Saldo (`Decimal` como string) y últimas transferencias desde SQLite en modo read-only |
| Tool | `get_latest_qa_report(suite)` | Resumen del último reporte de `playwright` \| `locust` \| `evals` \| `gate` |
| Resource | `qa://rules/agents` | Contrato `AGENTS.md` |
| Resource | `qa://config/slos` | SLOs y umbrales vigentes (JSON) |
| Prompt | `triage_failed_suite(suite)` | Guía de triage que combina las tools anteriores |

Las tres tools se declaran `readOnlyHint: true` y publican `inputSchema` y `outputSchema`.
Diseño, seguridad y uso en el día a día: [MCP.md](MCP.md).

## Instalación

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements-dev.txt   # incluye mcp==2.3.0
```

## Conectar un cliente (stdio)

1. Copia [`mcp.example.json`](mcp.example.json) a la configuración de tu cliente:
   - **Claude Code:** `.mcp.json` en la raíz del proyecto.
   - **Claude Desktop:** `claude_desktop_config.json`.
   - **Cursor:** `.cursor/mcp.json`.
2. Reemplaza `<RUTA_AL_REPO>` por la ruta absoluta del repositorio, con `/` también en Windows.
3. Usa como `command` el Python del `.venv`, por ejemplo `<RUTA_AL_REPO>/.venv/Scripts/python.exe`.

| Variable | Default | Uso |
|---|---|---|
| `QA_REPO_ROOT` | carpeta padre de `mcp_server/` | Límite para `target_path`; ninguna ruta puede salir de aquí |
| `QA_DB_PATH` | `<repo>/data/sut.db` | SQLite del SUT, abierto solo en modo `ro` |
| `QA_REPORTS_ROOT` | `<repo>` | Raíz desde la que se leen los reportes del allowlist |
| `QA_GATE_TIMEOUT_S` | `120` | Timeout del gate |

> **SUT en Docker:** la base vive en el volumen `app_sut-data`. Para inspeccionarla desde el host,
> apunta `QA_DB_PATH` a una copia, por ejemplo `docker compose cp sut:/app/data/sut.db data/sut-snapshot.db`.
> El servidor abre la base en modo solo lectura de todas formas.

Para probarlo de forma interactiva:

```powershell
npx @modelcontextprotocol/inspector .venv\Scripts\python mcp_server\qa_mcp_server.py
```

## Tests

```powershell
.venv\Scripts\python -m pytest tests/mcp -q                 # cliente MCP en memoria + 1 E2E por stdio
docker compose --profile tests run --rm --build harness      # gate + evals + MCP en el contenedor
```
