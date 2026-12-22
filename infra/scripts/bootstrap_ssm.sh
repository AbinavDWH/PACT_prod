#!/usr/bin/env bash
# Idempotently bootstrap PACT v2 SSM SecureString parameters without printing secret values.
set -euo pipefail

STAGE="staging"
REGION="ap-south-1"
ROTATE="false"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --stage)
      STAGE="$2"
      shift 2
      ;;
    --region)
      REGION="$2"
      shift 2
      ;;
    --rotate)
      ROTATE="true"
      shift
      ;;
    -h|--help)
      echo "Usage: $0 [--stage staging|prod] [--region ap-south-1] [--rotate]"
      exit 0
      ;;
    *)
      echo "Unknown argument: $1" >&2
      exit 1
      ;;
  esac
done

param_exists() {
  local name="$1"
  if aws ssm get-parameter --region "$REGION" --name "$name" --query 'Parameter.Name' --output text >/dev/null 2>&1; then
    return 0
  fi
  return 1
}

put_generated_secret() {
  local name="$1"
  if param_exists "$name" && [[ "$ROTATE" != "true" ]]; then
    echo "$name: already exists (skipped)"
    return 0
  fi
  local value
  value="$(openssl rand -base64 32)"
  if [[ "$ROTATE" == "true" ]]; then
    aws ssm put-parameter --region "$REGION" --name "$name" --type SecureString --value "$value" --overwrite >/dev/null
    echo "$name: rotated"
  else
    aws ssm put-parameter --region "$REGION" --name "$name" --type SecureString --value "$value" --no-overwrite >/dev/null
    echo "$name: created"
  fi
  unset value
}

put_generated_secret "/pact-v2/${STAGE}/HMAC_SECRET"
put_generated_secret "/pact-v2/${STAGE}/REPLY_ENC_KEY"

GROQ_PARAM="/pact-v2/${STAGE}/GROQ_API_KEY"
if param_exists "$GROQ_PARAM" && [[ "$ROTATE" != "true" ]]; then
  echo "$GROQ_PARAM: already exists (skipped)"
else
  GROQ_VAL="${GROQ_API_KEY:-}"
  if [[ -z "$GROQ_VAL" && -t 0 ]]; then
    read -r -s -p "Enter GROQ_API_KEY for ${STAGE} (leave blank to skip): " GROQ_VAL
    echo
  fi
  if [[ -n "$GROQ_VAL" ]]; then
    aws ssm put-parameter --region "$REGION" --name "$GROQ_PARAM" --type SecureString --value "$GROQ_VAL" --overwrite >/dev/null
    echo "$GROQ_PARAM: updated"
    unset GROQ_VAL
  else
    echo "WARNING: GROQ_API_KEY not provided; pipeline agents will use deterministic fallbacks until set at $GROQ_PARAM."
  fi
fi
