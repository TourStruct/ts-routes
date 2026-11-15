#!/usr/bin/env bash
# status.sh: show what is deployed in your AWS account. Changes nothing.
#
#   scripts/status.sh [--aws-region NAME]
#
# Parameters:
#   --aws-region NAME    AWS Region to look in (default: your AWS CLI default)
#
# Shows: the regions, the public API and console addresses, whether the console login exists,
# and how many client API keys there are.
source "$(dirname "$0")/_common.sh"
want_help "$@"

AWS_REGION_OPT=""
while [ $# -gt 0 ]; do
  case "$1" in
    --aws-region) AWS_REGION_OPT="$2"; shift 2 ;;
    *) fail "Unknown option: $1   (see scripts/status.sh --help)" ;;
  esac
done
find_python
load_project
aws_env "${AWS_REGION_OPT}"

echo "${PROJECT_NAME}: prefix ${SLUG}, AWS account ${ACCOUNT}, Region ${AWS_REGION_NAME}"

step "Regions (private routing functions)"
REGIONS=$(deployed_regions | tr '\n' ' ')
if [ -z "${REGIONS// /}" ]; then
  echo "  none deployed. Start with: scripts/deploy_all.sh ad"
else
  for region in ${REGIONS}; do
    DETAIL=$(aws lambda get-function-configuration --function-name "${SLUG}-${region}" --query '[MemorySize, LastModified]' --output text 2>/dev/null || true)
    echo "  ${SLUG}-${region}   memory and last deploy: ${DETAIL:-unknown}"
  done
fi

step "Public side"
STATE=$(aws cloudformation describe-stacks --stack-name "${SLUG}-platform" --query 'Stacks[0].StackStatus' --output text 2>/dev/null || true)
if [ -z "${STATE}" ] || [ "${STATE}" = "None" ]; then
  echo "  not deployed. Run: scripts/deploy_platform.sh ${REGIONS:-<region-id>}"
else
  echo "  stack ${SLUG}-platform: ${STATE}"
  echo "  API for clients:  $(stack_output "${SLUG}-platform" ApiUrl)"
  echo "  Admin console:    $(stack_output "${SLUG}-platform" ConsoleUrl)"
  echo "  AWS address:      $(stack_output "${SLUG}-platform" AwsUrl)"
  SERVED=$(aws lambda get-function-configuration --function-name "${SLUG}-front" --query 'Environment.Variables.TSROUTES_REGIONS' --output text 2>/dev/null \
    | "${PY}" -c "import json,sys; print(' '.join(json.loads(sys.stdin.read() or '{}')))" 2>/dev/null || true)
  echo "  Serves regions:   ${SERVED:-unknown}"
fi

step "Access"
if aws ssm get-parameter --name "/${SLUG}/console-login" >/dev/null 2>&1; then
  echo "  console login:    stored at /${SLUG}/console-login   (new password: scripts/reset_password.sh)"
else
  echo "  console login:    not created yet"
fi
KEYS=$(aws apigateway get-api-keys --name-query "${SLUG}-" --query 'length(items)' --output text 2>/dev/null || true)
echo "  client API keys:  ${KEYS:-0}   (manage them in the admin console)"
