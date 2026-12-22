#!/usr/bin/env bash
# Safe end-to-end staging deployment wrapper ensuring SSM secrets, ARM64 build, and schema staging.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
STAGE="staging"
REGION="ap-south-1"
SKIP_SSM="false"
DRY_RUN="false"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --skip-ssm)
      SKIP_SSM="true"
      shift
      ;;
    --dry-run)
      DRY_RUN="true"
      shift
      ;;
    --stage)
      STAGE="$2"
      shift 2
      ;;
    --region)
      REGION="$2"
      shift 2
      ;;
    -h|--help)
      echo "Usage: $0 [--stage staging|prod] [--region ap-south-1] [--skip-ssm] [--dry-run]"
      exit 0
      ;;
    *)
      echo "Unknown argument: $1" >&2
      exit 1
      ;;
  esac
done

echo "=== Step 1: SSM SecureString bootstrap (stage=${STAGE}, region=${REGION}) ==="
if [[ "$SKIP_SSM" == "true" ]]; then
  echo "Skipping SSM bootstrap (--skip-ssm)."
else
  "${REPO_ROOT}/infra/scripts/bootstrap_ssm.sh" --stage "$STAGE" --region "$REGION"
fi

echo "=== Step 2: SAM build (ARM64 Python 3.12 container build) ==="
(cd "${REPO_ROOT}/infra" && sam build --template-file template.yaml --use-container --cached --parallel)

echo "=== Step 3: Stage shared schemas into pipeline build artifacts ==="
"${REPO_ROOT}/infra/scripts/stage_pipeline_schemas.sh"

echo "=== Step 4: Verify staged schemas inside all 4 pipeline functions ==="
BUILD_DIR="${REPO_ROOT}/infra/.aws-sam/build"
for fn in IntakeFn PlanFn GateFn CommitFn; do
  TARGET_DIR="${BUILD_DIR}/PipelineStack/${fn}"
  if [[ ! -d "$TARGET_DIR" ]]; then
    TARGET_DIR="${BUILD_DIR}/${fn}"
  fi
  test -f "${TARGET_DIR}/codec/taxonomy.json" || {
    echo "ERROR: Missing ${TARGET_DIR}/codec/taxonomy.json" >&2
    exit 1
  }
  test -f "${TARGET_DIR}/agents/events_schema.json" || {
    echo "ERROR: Missing ${TARGET_DIR}/agents/events_schema.json" >&2
    exit 1
  }
  echo "Verified schemas in ${TARGET_DIR}"
done

if [[ "$DRY_RUN" == "true" ]]; then
  echo "=== Step 5: Skipping sam deploy (--dry-run) ==="
  exit 0
fi

echo "=== Step 5: SAM deploy (region=${REGION}, stage=${STAGE}) ==="
(cd "${REPO_ROOT}/infra" && sam deploy --config-file samconfig.toml)
