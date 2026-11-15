#!/usr/bin/env bash
# destroy.sh: delete one part of the deployment. To delete everything, use scripts/destroy_all.sh.
#
#   scripts/destroy.sh <region-id> [--aws-region NAME]    one region: function, images, route table
#   scripts/destroy.sh platform   [--aws-region NAME]     public API, every client API key, usage data, console
#
# Parameters:
#   <region-id> | platform   required. What to delete.
#   --aws-region NAME        AWS Region of the deployment (default: your AWS CLI default)
#
# Does not ask for confirmation. To take a region out of a running API, use
# scripts/remove_region.sh instead: it also tells the public side that the region is gone.
source "$(dirname "$0")/_common.sh"
want_help "$@"
[ $# -ge 1 ] || { usage; exit 1; }

TARGET="$1"; shift
AWS_REGION_OPT=""
while [ $# -gt 0 ]; do
  case "$1" in
    --aws-region) AWS_REGION_OPT="$2"; shift 2 ;;
    *) fail "Unknown option: $1   (see scripts/destroy.sh --help)" ;;
  esac
done
find_python
load_project
aws_env "${AWS_REGION_OPT}"
STACK="${SLUG}-${TARGET}"

if [ "${TARGET}" = "platform" ]; then
  # Client keys are created from the console, not by CloudFormation, so they are removed here first.
  KEYS=$(aws apigateway get-api-keys --name-query "${SLUG}-" --query 'items[].id' --output text 2>/dev/null || true)
  COUNT=0
  for key in ${KEYS}; do
    aws apigateway delete-api-key --api-key "${key}" >/dev/null 2>&1 && COUNT=$((COUNT + 1))
  done
  echo "Deleted ${COUNT} client API key(s)."
fi

echo "Deleting stack ${STACK} in ${AWS_REGION_NAME} ..."
aws cloudformation delete-stack --stack-name "${STACK}"
aws cloudformation wait stack-delete-complete --stack-name "${STACK}"

if [ "${TARGET}" = "platform" ]; then
  echo "Deleted stack ${STACK}. The console login is still in Parameter Store (it costs nothing)."
  echo "To remove it too:  aws ssm delete-parameter --name /${SLUG}/console-login"
else
  REPO="cdk-hnb659fds-container-assets-${ACCOUNT}-${AWS_REGION_NAME}"
  TAGS=$(aws ecr list-images --repository-name "${REPO}" --filter tagStatus=TAGGED \
    --query "imageIds[?starts_with(imageTag, '${STACK}-')].imageTag" --output text 2>/dev/null || true)
  COUNT=0
  for tag in ${TAGS}; do
    aws ecr batch-delete-image --repository-name "${REPO}" --image-ids "imageTag=${tag}" >/dev/null 2>&1 && COUNT=$((COUNT + 1))
  done
  echo "Deleted stack ${STACK} and ${COUNT} image(s). Nothing from this region is charged any more."
fi
