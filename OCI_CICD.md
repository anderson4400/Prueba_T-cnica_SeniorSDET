# Arquitectura CI/CD de calidad en OCI (Reto 4)

```
 Code Repository / GitHub ──trigger──► OCI DevOps Build Pipeline (runner en subred privada)
   1 Lint & Static ─► 2 Build & Start SUT (healthy) ─► 3 Playwright api ║ e2e ─► 4 Locust + SLO ─► 5 Evals + MCP
                                                                                                   │
   6 Publish ─► Object Storage (reportes, traces, videos)    Deliver Artifacts ─► OCIR (imágenes por commit)
```

Todas las etapas están en `oci/ci.sh`. `oci/build_spec.yaml` (OCI DevOps) y cualquier runner self-hosted en OCI Compute lo invocan igual, y en local es idéntico. Cada build crea su propio proyecto compose (red y SQLite efímeros) y lo destruye al terminar.

## 1. Secretos y autenticación (sin credenciales estáticas)

- **OCI Vault** guarda `JWT_SECRET`, las contraseñas de los usuarios de prueba y cualquier API key futura (p. ej. un LLM). El build los recibe con `vaultVariables` (OCIDs de secretos, nunca valores) y llegan a los contenedores como variables de entorno.
  - No existen en el repositorio, en `docker-compose.yml` (solo hay defaults de desarrollo) ni en los logs.
  - Rotación automática en Vault, sin redeploy del pipeline.
- **Dynamic Groups + principals:**
  - `qa-build-pipelines`: `ALL {resource.type='devopsbuildpipeline', resource.compartment.id='<qa>'}`. Se autentica con **resource principal**.
  - `qa-runners`: `ANY {instance.compartment.id='<qa-runners>'}`, para runners self-hosted. Se autentica con **instance principal** (`OCI_CLI_AUTH=instance_principal`).
- **Políticas de mínimo privilegio**, acotadas al compartimento QA:
  - `allow dynamic-group qa-build-pipelines to read secret-bundles in compartment qa where target.secret.name = /qa-*/`
  - `... to manage objects in compartment qa where target.bucket.name = 'qa-artifacts'`
  - `... to manage repos in compartment qa` (OCIR)
- **Sin `docker login` con usuario y token:** el stage *Deliver Artifacts* publica en OCIR con la identidad del pipeline. Los usuarios humanos entran con SSO de IAM Identity Domains y MFA.

## 2. Red y seguridad

- **VCN `qa-vcn`** con subredes **privadas**, sin IP pública:
  - `runners`: build runners y pool de Compute;
  - `qa-env`: ambientes QA y el SUT de staging;
  - `data`: bases de datos.
- **Salida controlada:**
  - **NAT Gateway** solo para descargar dependencias. Mejor aún: mirrors internos de PyPI/npm y las imágenes base replicadas en OCIR.
  - **Service Gateway** para Object Storage, OCIR, Vault y Logging, sin pasar por internet.
- **NSGs** en lugar de reglas amplias:
  - runners → `qa-env` solo en 443;
  - `qa-env` → `data` solo en el puerto de la base de datos;
  - nada entrante desde internet.
- **Acceso humano** por **OCI Bastion** (sesiones temporales y auditadas). Los reportes HTML se comparten con PARs de corta duración, nunca abriendo el ambiente.
- **TLS correcto:**
  - Certificados de **OCI Certificates** con una CA privada.
  - La CA se instala en el trust store del runner y de las imágenes: `NODE_EXTRA_CA_CERTS` para Playwright y `REQUESTS_CA_BUNDLE`/`SSL_CERT_FILE` para Python.
  - **Nunca `verify=False`.** El gate lo bloquea con AIH004, e `ignoreHTTPSErrors` solo se activa explícitamente con `ALLOW_INSECURE_TLS`, que en CI siempre está a `false`.
  - Load balancers con TLS 1.2+ y mTLS para tráfico de servicio a servicio.

## 3. Artefactos y observabilidad

- **Object Storage** `qa-artifacts/qa/<build>/…`. Contiene:
  - JUnit de todas las suites;
  - HTML de Playwright, traces y videos (`retain-on-failure`);
  - CSV y HTML de Locust y `slo_report.json`;
  - reportes del gate, las evals y el MCP;
  - log del SUT y `summary.json`.

  Los JUnit alimentan el reporte de tests del pipeline.
- **Ciclo de vida:**
  - *Lifecycle policy*: Standard 30 días → Infrequent Access → **Archive** a los 90 días → borrado a los 365 días. Las traces y los videos de builds verdes se borran a los 14 días.
  - **Retention rule** (WORM) para builds de release, por auditoría regulatoria.
  - Bucket privado, cifrado con una clave de Vault y con *versioning*.
- **Observabilidad:**
  - **OCI Logging** recibe los logs del build y del SUT.
  - **Custom metrics en Monitoring** (pass rate, tests flaky, p95 y error rate de Locust, accuracy de evals), con alarmas en **Notifications** a Slack o correo cuando el p95 se degrada más de un 20 % frente a la línea base.
  - **APM** sobre el SUT de staging para correlacionar un test lento con su traza de backend.

## 4. Flakiness y paralelización a escala (cientos de pruebas)

- **Escalar horizontalmente:**
  - Pool de runners en **OCI Compute** con *instance pool + autoscaling*, o nodos efímeros en **OKE**, con shapes **preemptible** para abaratar.
  - Cada shard ejecuta `npx playwright test --shard=i/N` con el *blob reporter*, y un paso final hace `playwright merge-reports` para un HTML y un JUnit únicos.
  - Shards balanceados por duración histórica.
- **Datos aislados por diseño (ya implementado):**
  - usuario de UI fijo por worker (`qa_ui_w<n>`); con sharding, el índice de shard se añadiría al sufijo;
  - cuentas de API únicas por test (`testData`);
  - cero estado global;
  - SUT y base de datos efímeros por build.
- **Determinismo:**
  - imágenes por **digest**;
  - lockfiles;
  - reloj y zona horaria fijos (UTC);
  - sin esperas fijas (AIH002/AIH003 en el gate);
  - locators por `data-testid` o roles (AIH006);
  - montos con `Decimal`.
- **Gestión del flaky:**
  - `retries: 1` solo en CI. Un test que pasa en el retry se reporta como **flaky**, no como verde silencioso.
  - Métrica por test en Monitoring. Por encima de un umbral (p. ej. 2 % en 7 días), el test pasa a cuarentena: un proyecto `@quarantine` que no bloquea, con un ticket automático y un plazo para arreglarlo.
  - Las traces y videos `retain-on-failure` permiten diagnosticar sin reproducir.
- **Orden de ejecución:**
  - *smoke* rápido por PR (lint + API + un subconjunto E2E + Locust de 30 s);
  - suite completa y carga larga en nightly o antes de un release;
  - Locust distribuido (master + workers en el pool) cuando la carga crezca;
  - Locust nunca en paralelo con E2E sobre el mismo SUT, para no contaminar los SLOs.
