#!/usr/bin/env bash
# Pipeline de calidad (Reto 4): fuente única de verdad para OCI DevOps (oci/build_spec.yaml),
# runners self-hosted en OCI Compute y ejecución local.
#
#   bash oci/ci.sh all                         # pipeline completo (exit != 0 si alguna etapa falla)
#   bash oci/ci.sh <etapa>                     # lint | build-sut | playwright | locust | harness | publish | upload | down
#
# Variables (todas opcionales):
#   BUILD_ID             id del build (default: OCI_BUILD_RUN_ID saneado, o "local")
#   OCIR_REPO, IMAGE_TAG nombre de las imágenes (<region>.ocir.io/<namespace>/apap-qa, <commit>)
#   SUT_PUBLISH          mapeo de puerto del SUT (default CI: 127.0.0.1::8000 = puerto libre aleatorio)
#   LOCUST_USERS, LOCUST_SPAWN_RATE, LOCUST_RUN_TIME   smoke de carga (default 10 / 5 / 30s)
#   OCI_ARTIFACT_BUCKET  bucket de Object Storage para `upload` (si falta, upload se omite)
#   OCI_CLI_AUTH         resource_principal (OCI DevOps) | instance_principal (runner en Compute)
#   Secretos (JWT_SECRET, SEED_PASSWORD, UI_TEST_PASSWORD, PERF_USER_PASSWORD): llegan como variables
#   de entorno desde OCI Vault (vaultVariables); nunca se escriben en este repositorio.
set -euo pipefail

export MSYS_NO_PATHCONV=1   # Git Bash en Windows: no reescribir rutas tipo /healthz
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

raw_id="${BUILD_ID:-${OCI_BUILD_RUN_ID:-local}}"
BUILD_ID="$(printf '%s' "$raw_id" | tr '[:upper:]' '[:lower:]' | tr -c 'a-z0-9' '-' | tail -c 24 | sed 's/^-*//;s/-*$//')"
export BUILD_ID
export COMPOSE_PROJECT_NAME="qa-${BUILD_ID}"
if [[ -n "${OCI_BUILD_RUN_ID:-}" && -z "${IMAGE_TAG:-}" ]]; then
  # En OCI DevOps las imágenes se etiquetan con el commit (coincide con outputArtifacts de build_spec.yaml).
  IMAGE_TAG="$(git rev-parse --short=12 HEAD 2>/dev/null || echo "$BUILD_ID")"
  export IMAGE_TAG
fi
export SUT_PUBLISH="${SUT_PUBLISH:-127.0.0.1::8000}"
export LOCUST_USERS="${LOCUST_USERS:-10}" LOCUST_SPAWN_RATE="${LOCUST_SPAWN_RATE:-5}" LOCUST_RUN_TIME="${LOCUST_RUN_TIME:-30s}"

PW_DIR="Automatización E2E, API y Datos con Playwright-2"
PW_CI_DIR="$PW_DIR/results/ci"           # montado en el contenedor como /tests/results/ci
ARTIFACTS_ROOT="$REPO_ROOT/ci-artifacts"
ARTIFACTS="$ARTIFACTS_ROOT/$BUILD_ID"
STATUS_FILE="$ARTIFACTS_ROOT/.status-$BUILD_ID"

compose() { docker compose --profile tests "$@"; }
log() { printf '\n\033[1;34m[ci:%s] %s\033[0m\n' "${STAGE:-ci}" "$*"; }

prepare_dirs() {
  # Los contenedores corren como uid 1000: en un runner Linux (root u otro uid) necesitan poder
  # escribir en las carpetas montadas.
  mkdir -p "$PW_CI_DIR" "$PW_DIR/playwright-report" "$PW_DIR/test-results" performance/reports reports "$ARTIFACTS_ROOT"
  chmod a+rwx "$PW_DIR/results" "$PW_CI_DIR" "$PW_DIR/playwright-report" "$PW_DIR/test-results" \
    performance/reports reports 2>/dev/null || true
}

clean_outputs() {
  # Determinismo: nunca publicar reportes de una ejecución anterior.
  rm -rf "$PW_CI_DIR"/* reports/ai-harness reports/evals reports/mcp "$ARTIFACTS" 2>/dev/null || true
  rm -f performance/reports/locust* performance/reports/slo_report.json 2>/dev/null || true
}

# --------------------------------------------------------------------------- etapas

stage_lint() {
  log "Lint & Static Checks: ruff + reglas AIH + smoke (harness) y tsc (playwright)"
  compose build harness playwright
  compose run --rm --no-deps harness python scripts/ai_harness_gate.py
  compose run --rm --no-deps playwright npx tsc --noEmit
}

stage_build_sut() {
  log "Build & Start SUT ($OCIR_REPO_DISPLAY)"
  compose build
  if ! compose up -d --wait --wait-timeout 120 sut; then
    compose logs sut || true
    return 1
  fi
  # Verificación explícita del healthcheck desde dentro de la red de compose (sin depender del host).
  compose exec -T sut python -c \
    "import json,urllib.request; print('healthz:', json.load(urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=3)))"
}

run_playwright_project() {
  local project="$1" out="$2"
  compose run --rm --no-deps \
    -e PW_OUTPUT_DIR="results/ci/$out/test-results" \
    -e PW_HTML_DIR="results/ci/$out/html" \
    -e PW_JUNIT_FILE="results/ci/$out/junit.xml" \
    playwright npx playwright test --project="$project" > "$PW_CI_DIR/$out.log" 2>&1
}

stage_playwright() {
  log "Playwright API + E2E headless en paralelo (contenedores independientes)"
  run_playwright_project api-db api & local api_pid=$!
  run_playwright_project e2e-ui e2e & local e2e_pid=$!
  local api_rc=0 e2e_rc=0
  wait "$api_pid" || api_rc=$?
  wait "$e2e_pid" || e2e_rc=$?
  for out in api e2e; do printf '\n--- %s ---\n' "$out"; tail -n 6 "$PW_CI_DIR/$out.log"; done
  log "api-db exit=$api_rc | e2e-ui exit=$e2e_rc"
  [[ $api_rc -eq 0 && $e2e_rc -eq 0 ]]
}

stage_locust() {
  log "Locust smoke ($LOCUST_USERS usuarios, $LOCUST_RUN_TIME) + SLO gate"
  compose run --rm --no-deps locust
}

stage_harness() {
  log "AI Harness evals + MCP contract gate"
  local evals_rc=0 mcp_rc=0
  compose run --rm --no-deps harness \
    python -m pytest tests/evals -q --junitxml=reports/evals/junit.xml || evals_rc=$?
  compose run --rm --no-deps harness \
    python -m pytest tests/mcp -q --junitxml=reports/mcp/junit.xml || mcp_rc=$?
  log "evals exit=$evals_rc | mcp exit=$mcp_rc"
  [[ $evals_rc -eq 0 && $mcp_rc -eq 0 ]]
}

copy_if_exists() { # origen destino
  if [[ -e "$1" ]]; then mkdir -p "$2" && cp -R "$1" "$2"/; fi
}

stage_publish() {
  log "Publish Artifacts → $ARTIFACTS"
  mkdir -p "$ARTIFACTS"
  copy_if_exists "$PW_CI_DIR/api" "$ARTIFACTS/playwright"
  copy_if_exists "$PW_CI_DIR/e2e" "$ARTIFACTS/playwright"
  for f in "$PW_CI_DIR"/*.log; do copy_if_exists "$f" "$ARTIFACTS/playwright/logs"; done
  for f in performance/reports/locust* performance/reports/slo_report.json; do
    copy_if_exists "$f" "$ARTIFACTS/locust"
  done
  copy_if_exists reports/ai-harness "$ARTIFACTS/harness"
  copy_if_exists reports/evals "$ARTIFACTS/harness"
  copy_if_exists reports/mcp "$ARTIFACTS/harness"
  mkdir -p "$ARTIFACTS/logs"
  compose logs --no-color sut > "$ARTIFACTS/logs/sut.log" 2>&1 || true

  # summary.json: estado de cada etapa (escrito por `all`) + inventario de JUnit.
  {
    printf '{\n  "build_id": "%s",\n  "generated_at": "%s",\n  "stages": {' "$BUILD_ID" "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
    local first=1
    if [[ -f "$STATUS_FILE" ]]; then
      while read -r name status; do
        [[ $first -eq 1 ]] || printf ','
        printf '\n    "%s": "%s"' "$name" "$status"; first=0
      done < "$STATUS_FILE"
    fi
    printf '\n  },\n  "junit": ['
    first=1
    while IFS= read -r junit; do
      [[ $first -eq 1 ]] || printf ','
      printf '\n    "%s"' "${junit#"$ARTIFACTS"/}"; first=0
    done < <(find "$ARTIFACTS" -name 'junit*.xml' | sort)
    printf '\n  ]\n}\n'
  } > "$ARTIFACTS/summary.json"

  tar -czf "$ARTIFACTS_ROOT/qa-reports-$BUILD_ID.tar.gz" -C "$ARTIFACTS_ROOT" "$BUILD_ID"
  cp "$ARTIFACTS_ROOT/qa-reports-$BUILD_ID.tar.gz" "$ARTIFACTS_ROOT/qa-reports.tar.gz"   # nombre fijo para outputArtifacts
  log "Artefactos: $(find "$ARTIFACTS" -type f | wc -l | tr -d ' ') archivos → ci-artifacts/qa-reports-$BUILD_ID.tar.gz"
}

stage_upload() {
  if [[ -z "${OCI_ARTIFACT_BUCKET:-}" ]]; then
    log "OCI_ARTIFACT_BUCKET no definido: upload omitido (ejecución local)"
    return 0
  fi
  log "Subiendo a Object Storage: oci://$OCI_ARTIFACT_BUCKET/qa/$BUILD_ID/"
  # Sin credenciales estáticas: resource principal (OCI DevOps) o instance principal (runner Compute).
  oci os object bulk-upload --auth "${OCI_CLI_AUTH:-resource_principal}" \
    --bucket-name "$OCI_ARTIFACT_BUCKET" --src-dir "$ARTIFACTS" --object-prefix "qa/$BUILD_ID/" --overwrite
}

stage_down() {
  log "Limpieza: contenedores, red y volumen del proyecto $COMPOSE_PROJECT_NAME"
  compose down -v --remove-orphans
}

# --------------------------------------------------------------------------- orquestación

run_stage() { # nombre -> exit code de la etapa (subproceso: `set -e` se respeta dentro de la etapa)
  local name="$1" rc=0
  STAGE="$name" bash "$0" "$name" || rc=$?
  printf '%s %s\n' "$name" "$([[ $rc -eq 0 ]] && echo passed || echo "failed(exit=$rc)")" >> "$STATUS_FILE"
  return "$rc"
}

stage_all() {
  prepare_dirs
  clean_outputs
  : > "$STATUS_FILE"
  local failed=()
  run_stage lint || failed+=(lint)
  if run_stage build-sut; then
    run_stage playwright || failed+=(playwright)
    run_stage locust || failed+=(locust)
    run_stage harness || failed+=(harness)
  else
    failed+=(build-sut)
    printf 'playwright skipped\nlocust skipped\nharness skipped\n' >> "$STATUS_FILE"
  fi
  # Publicar y limpiar SIEMPRE, también cuando algo falló.
  STAGE=publish stage_publish || failed+=(publish)
  STAGE=upload stage_upload || failed+=(upload)
  STAGE=down stage_down || true
  rm -f "$STATUS_FILE"

  if [[ ${#failed[@]} -gt 0 ]]; then
    log "PIPELINE FALLIDO: ${failed[*]}"
    return 1
  fi
  log "PIPELINE OK"
}

OCIR_REPO_DISPLAY="${OCIR_REPO:-apap-qa}:${IMAGE_TAG:-local}"
STAGE="${1:-}"
case "$STAGE" in
  all) stage_all ;;
  lint) prepare_dirs; stage_lint ;;
  build-sut) stage_build_sut ;;
  playwright) prepare_dirs; stage_playwright ;;
  locust) prepare_dirs; stage_locust ;;
  harness) prepare_dirs; stage_harness ;;
  publish) stage_publish ;;
  upload) stage_upload ;;
  down) stage_down ;;
  *) echo "uso: bash oci/ci.sh {all|lint|build-sut|playwright|locust|harness|publish|upload|down}" >&2; exit 2 ;;
esac
