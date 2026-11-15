#!/usr/bin/env bash
# destroy_all.sh: remove this project from your AWS account: the public side and every region.
#
#   scripts/destroy_all.sh [--yes] [--delete-login] [--aws-region NAME]
#
# Parameters:
#   --yes                do not ask for confirmation
#   --delete-login       also delete the console login from Parameter Store
#   --aws-region NAME    AWS Region of the deployment (default: your AWS CLI default)
#
# What it deletes: the API, every client API key, usage data, the admin console, every region's
# function, images and route table. After it finishes nothing from this project is charged.
# Only resources that start with your project prefix are touched. Map data on this computer is kept.
source "$(dirname "$0")/_common.sh"
want_help "$@"

YES="no"; DELETE_LOGIN="no"; COMMON=(); AWS_REGION_OPT=""
while [ $# -gt 0 ]; do
  case "$1" in
    --yes) YES="yes"; shift ;;
    --delete-login) DELETE_LOGIN="yes"; shift ;;
    --aws-region) COMMON+=("$1" "$2"); AWS_REGION_OPT="$2"; shift 2 ;;
    *) fail "Unknown option: $1   (see scripts/destroy_all.sh --help)" ;;
  esac
done
find_python
load_project
aws_env "${AWS_REGION_OPT}"
REGIONS=$(deployed_regions | tr '\n' ' ')
PLATFORM=$(aws cloudformation describe-stacks --stack-name "${SLUG}-platform" --query 'Stacks[0].StackStatus' --output text 2>/dev/null || true)

echo "This removes '${PROJECT_NAME}' (prefix ${SLUG}) from AWS account ${ACCOUNT}, Region ${AWS_REGION_NAME}:"
[ -n "${PLATFORM}" ] && [ "${PLATFORM}" != "None" ] && echo "  - the public API, all client API keys, usage data and the admin console"
for region in ${REGIONS}; do echo "  - region ${region}"; done
if { [ -z "${PLATFORM}" ] || [ "${PLATFORM}" = "None" ]; } && [ -z "${REGIONS// /}" ]; then
  echo "  nothing is deployed."
  exit 0
fi
if [ "${YES}" != "yes" ]; then
  read -r -p "Type the prefix (${SLUG}) to confirm: " ANSWER
  [ "${ANSWER}" = "${SLUG}" ] || fail "Not confirmed. Nothing was deleted."
fi

if [ -n "${PLATFORM}" ] && [ "${PLATFORM}" != "None" ]; then
  scripts/destroy.sh platform ${COMMON[@]+"${COMMON[@]}"}
fi
for region in ${REGIONS}; do
  scripts/destroy.sh "${region}" ${COMMON[@]+"${COMMON[@]}"}
done
if [ "${DELETE_LOGIN}" = "yes" ]; then
  aws ssm delete-parameter --name "/${SLUG}/console-login" >/dev/null 2>&1 && echo "Deleted the console login." || echo "There was no console login to delete."
fi
echo
echo "Done. Nothing from this project is charged any more."
