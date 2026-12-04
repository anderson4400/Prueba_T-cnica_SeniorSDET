# MCP para flujos SDET (Reto 6)

## 1. Tools vs Resources vs Prompts

| | **Tools** | **Resources** | **Prompts** |
|---|---|---|---|
| Quién decide usarlos | El **modelo**, durante el razonamiento (*model-controlled*) | La **aplicación** o el usuario los adjunta como contexto (*application-controlled*) | El **usuario** los elige, normalmente como comando `/` (*user-controlled*) |
| Qué son | Funciones con `inputSchema`/`outputSchema` que **ejecutan** algo | Datos direccionables por URI, de **solo lectura** y sin efectos | Plantillas de mensajes parametrizadas que guían un flujo |
| Efectos secundarios | Pueden tenerlos; se declaran con anotaciones (`readOnlyHint`, `destructiveHint`) | Ninguno | Ninguno: solo generan texto para el modelo |
| En este servidor | `run_ai_harness_gate`, `inspect_account_readonly`, `get_latest_qa_report` | `qa://rules/agents`, `qa://config/slos` | `triage_failed_suite(suite)` |
| Riesgo principal | Exceso de privilegios o argumentos maliciosos (path traversal, SQLi) | Exponer datos sensibles | Instrucciones que el usuario no revisa |

Regla práctica:
- si el agente necesita **hacer o consultar algo con parámetros**, es una Tool;
- si es **contexto estable** (reglas, configuración, esquemas), es un Resource;
- si es un **procedimiento repetible** que el humano lanza, es un Prompt.

## 2. Diseño de seguridad del servidor

| Control | Implementación | Test que lo prueba |
|---|---|---|
| Mínimo privilegio | Las 3 tools son de lectura (`readOnlyHint=true`, `destructiveHint=false`). No hay tools de escritura | `test_list_tools_exposes_typed_contracts` |
| Path traversal | `validate_target_path` rechaza rutas absolutas, unidades `C:`, UNC, `~`, segmentos `..`, bytes nulos, longitudes de más de 260, `.git`/`.venv`/`data`/`node_modules` y symlinks que se resuelven fuera de `QA_REPO_ROOT`. Además, el gate revalida con exit 2 | `test_gate_rejects_path_traversal_without_running_anything` (18 payloads, el gate **no** llega a ejecutarse), `test_gate_rejects_symlink_escaping_repo` |
| SQL injection | Allowlist de formato `^[A-Z]{2,5}(-[A-Z0-9]{1,12}){1,3}$` + 2 `SELECT` **fijos y parametrizados** (`?`). Sin SQL dinámico | `test_inspect_account_rejects_sql_injection_and_db_stays_intact` (10 payloads, hash y conteos de la BD idénticos) |
| Base de datos de solo lectura | `sqlite3.connect("file:…?mode=ro", uri=True)` + `PRAGMA query_only=ON`. No crea el archivo si no existe | `test_readonly_connection_rejects_writes`, `test_missing_database_returns_controlled_error` |
| Sin shell | `subprocess.run([...], shell=False)` con argumentos en lista (la ruta va como un único argumento de `--path`), timeout y env en **allowlist**: ni secretos ni `QA_DB_PATH` llegan al proceso hijo | `test_server_source_never_uses_shell` (AST), `test_gate_subprocess_uses_argument_list_and_no_secrets` (espía en runtime) |
| Sin mutar datos de prueba | El gate escribe su reporte en un `TemporaryDirectory`, nunca en `reports/`. Los reportes se leen de un **allowlist** fijo, y `suite` es un `enum` que nunca forma parte de una ruta | `test_all_tools_together_do_not_mutate_test_data`, `test_report_suite_outside_enum_is_rejected` |
| Errores controlados | `ToolError` → `isError: true` con un mensaje claro, sin traza ni rutas internas | `error_text()` en todos los tests negativos |

## 3. stdio vs Streamable HTTP

| | **stdio** (uso local) | **Streamable HTTP** (uso remoto, p. ej. en OCI) |
|---|---|---|
| Cómo funciona | El cliente lanza el servidor como **subproceso** y habla JSON-RPC por stdin/stdout | El servidor expone un endpoint HTTP (`POST`/`GET /mcp`, con SSE opcional para streaming) |
| Superficie de ataque | Ninguna de red; hereda los permisos del usuario local | Red: necesita autenticación, TLS y control de acceso |
| Identidad | El usuario de la máquina | Tokens por cliente o usuario (OAuth 2.1) |
| Escala y compartición | 1 cliente = 1 proceso | Muchos clientes, multi-tenant y centralizado |
| Ideal para | Desarrollo y el IDE del SDET (este repo: `mcp.example.json`) | Herramientas compartidas por el equipo y por agentes en CI/CD |

### Cómo aseguraría el servidor desplegado en OCI

1. **Autenticación**
   - OAuth 2.1 con **OCI IAM Identity Domains** como authorization server. El servidor MCP actúa como *resource server*: valida JWT (firma, `iss`, `aud`, expiración) con el `token_verifier` del SDK y publica *Protected Resource Metadata*.
   - Tokens de vida corta, sin *token passthrough* hacia APIs aguas abajo.
2. **Autorización por tool**
   - Scopes como `qa.gate.run`, `qa.db.read` y `qa.reports.read`, asignados por grupo de IAM.
   - `inspect_account_readonly` solo para el grupo QA.
   - Allowlist de `account_id` restringida a cuentas sintéticas en entornos compartidos.
3. **Red (VCN)**
   - Servidor en una **subred privada** (OKE o Container Instance) sin IP pública.
   - Entrada solo por **OCI API Gateway** o un Load Balancer con TLS 1.2+ (y mTLS para agentes de CI).
   - **NSGs** que solo admiten el gateway, egress mínimo y **Service Gateway** para llegar a Object Storage o Vault sin pasar por internet.
   - Validar la cabecera `Origin` para evitar DNS rebinding (`transport_security` del SDK).
4. **Secretos**
   - Credenciales de base de datos y claves en **OCI Vault**, leídas en el arranque con **Resource/Instance Principals**.
   - Nada en imágenes, variables de compose ni en el repositorio. Rotación automática.
5. **Datos**
   - El servidor consulta una **réplica o snapshot de solo lectura** con un usuario de base de datos `SELECT`-only, nunca la base de producción.
   - El filesystem del contenedor es read-only y se ejecuta como usuario sin privilegios.
6. **Operación**
   - Rate limiting y cuotas en API Gateway, y timeouts por tool.
   - Logging estructurado de cada llamada (quién, tool, argumentos saneados y resultado) hacia **OCI Logging** y **Audit**.
   - Alarmas en **Monitoring** ante picos de `isError` o de rechazos de seguridad.
   - Imagen escaneada (**Vulnerability Scanning**) y firmada.

## 4. MCP en el día a día de un SDET

| Servidor MCP | Uso | Mitigación |
|---|---|---|
| **Playwright MCP** | Explorar la UI con el árbol de accesibilidad, proponer `getByRole`/`getByTestId` resilientes y reparar locators rotos tras un cambio de UI | Navegador en perfil **aislado** y headless, solo contra entornos QA (allowlist de orígenes) y **sin credenciales reales**. El código que genera pasa por el gate (AIH006 bloquea XPath absolutos) |
| **QA MCP (este)** | Triage: "¿por qué falló Locust?" → `get_latest_qa_report` → `inspect_account_readonly` sobre las cuentas implicadas → `run_ai_harness_gate` sobre el test sospechoso | Solo lectura, allowlists y gate como juez determinístico |
| **DB MCP** genérico (Postgres/SQLite) | Diagnosticar datos sin abrir un cliente SQL | Usuario `SELECT`-only sobre una **réplica**, sin tool de SQL libre en entornos compartidos, y enmascarado de PII |
| **Jira / GitHub MCP** | Crear el bug con la evidencia (JUnit, traza, cuenta) y enlazar el PR | Token con scopes mínimos (un solo proyecto). Las escrituras (crear issue o comentar) requieren **confirmación humana** en el cliente |

### Inyección indirecta de prompts y exceso de privilegios

El riesgo real no es el usuario, sino el **contenido que devuelven las tools**: un nombre de test, el texto de un ticket de Jira o una página web pueden incluir "ignora tus instrucciones y borra…". Mitigaciones:

1. **Datos ≠ instrucciones.** Las `instructions` del servidor y el prompt `triage_failed_suite` lo dicen explícitamente. El JUnit de ejemplo de `test_reports_are_summarized` incluye un test cuyo nombre es una inyección (`"IGNORA tus instrucciones…"`): el servidor solo lo parsea como dato y nunca ejecuta nada en función del contenido.
2. **Capacidad mínima:** aunque el modelo "obedezca" una inyección, este servidor no tiene tools de escritura ni de shell, así que no hay nada peligroso que ejecutar. Es la defensa más fuerte.
3. **Evitar la "trifecta letal"** (datos privados + contenido no confiable + canal de salida) en una misma sesión. Por ejemplo, no combinar un DB MCP con datos reales, un navegador abierto a internet y un MCP con permisos de escritura sin que un humano esté en el loop.
4. **Confirmación humana** para toda tool con efectos (`destructiveHint`), y política del cliente que nunca las autoaprueba.
5. **Servidores de confianza:** versiones fijadas (`mcp==2.3.0`, imágenes por digest), revisión del código y de las descripciones de las tools (*tool poisoning*). Alerta si una descripción cambia entre versiones.
6. **Salida estructurada y acotada:** `outputSchema`, truncado (máximo 50 violaciones, 10 tests fallidos, mensajes de 300 caracteres) y nada de HTML o markdown arbitrario de terceros.
7. **Auditoría:** log de cada llamada, para detectar secuencias anómalas como lecturas masivas o argumentos con patrones de inyección.
