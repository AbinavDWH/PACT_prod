#!/usr/bin/env bash
# Copy shared contracts into SAM build artifacts for all 4 pipeline Lambdas without modifying services/pipeline/.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
BUILD_DIR="${REPO_ROOT}/infra/.aws-sam/build"

if [[ ! -d "$BUILD_DIR" ]]; then
  echo "ERROR: SAM build directory not found at $BUILD_DIR. Run 'sam build' inside infra/ first." >&2
  exit 1
fi

PIPELINE_FNS=(IntakeFn PlanFn GateFn CommitFn)
MISSING=0

for fn in "${PIPELINE_FNS[@]}"; do
  TARGET_DIR="${BUILD_DIR}/PipelineStack/${fn}"
  if [[ ! -d "$TARGET_DIR" ]]; then
    TARGET_DIR="${BUILD_DIR}/${fn}"
  fi
  if [[ ! -d "$TARGET_DIR" ]]; then
    echo "ERROR: Build directory missing for pipeline function ${fn}" >&2
    MISSING=$((MISSING + 1))
    continue
  fi
  mkdir -p "${TARGET_DIR}/codec" "${TARGET_DIR}/agents"
  cp "${REPO_ROOT}/shared/taxonomy.json" "${TARGET_DIR}/codec/taxonomy.json"
  cp "${REPO_ROOT}/shared/events_schema.json" "${TARGET_DIR}/agents/events_schema.json"
  echo "Staged taxonomy.json & events_schema.json into ${TARGET_DIR}"
done

if [[ "$MISSING" -gt 0 ]]; then
  echo "ERROR: Failed to stage schemas into ${MISSING} pipeline function(s)." >&2
  exit 1
fi
