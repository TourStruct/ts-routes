#!/usr/bin/env bash
# remove_region.sh: take one country out of a deployment that keeps running with the others.
#
#   scripts/remove_region.sh <region-id> [--yes] [--aws-region NAME]
#
# What it does, in order:
#   1. Deploys the public side again without the region (scripts/deploy_platform.sh),
#      so the API stops sending requests to it
#   2. Deletes the region's function, images and route table (scripts/destroy.sh)
#
# Parameters:
#   <region-id>          required. A region that is deployed.
#   --yes                do not ask for confirmation
#   --aws-region NAME    AWS Region of the deployment (default: your AWS CLI default)
#
# Clients, their API keys and the other regions are kept. The settings file and the map data
# on this computer are kept too, so the region can be added again with scripts/add_region.sh.
# To remove the last region, use scripts/destroy_all.sh: an API with no region serves nothing.
source "$(dirname "$0")/_common.sh"
want_help "$@"
[ $# -ge 1 ] || { usage; exit 1; }

TARGET="$1"; shift
YES="no"; COMMON=(); AWS_REGION_OPT=""
while [ $# -gt 0 ]; do
  case "$1" in
    --yes) YES="yes"; shift ;;
    --aws-region) [ $# -ge 2 ] || fail "$1 needs a value."; COMMON+=("$1" "$2"); AWS_REGION_OPT="$2"; shift 2 ;;
    *) fail "Unknown option: $1   (see scripts/remove_region.sh --help)" ;;
  esac
done
valid_region_id "${TARGET}"
find_python
load_project
aws_env "${AWS_REGION_OPT}"

DEPLOYED=$(deployed_regions | tr '\n' ' ')
REMAINING=()
FOUND="no"
for region in ${DEPLOYED}; do
  if [ "${region}" = "${TARGET}" ]; then FOUND="yes"; else REMAINING+=("${region}"); fi
done
[ "${FOUND}" = "yes" ] || fail "Region '${TARGET}' is not deployed in ${AWS_REGION_NAME}. Deployed: ${DEPLOYED:-none}"
[ ${#REMAINING[@]} -ge 1 ] || fail "'${TARGET}' is the only region. To remove the whole project use: scripts/destroy_all.sh"
for region in "${REMAINING[@]}"; do
  [ -f "data/${region}/manifest.json" ] || fail "data/${region}/manifest.json is missing on this computer. It is needed to deploy the public side again. Build the region: scripts/build.sh ${region}"
done

echo "This removes region '${TARGET}' from '${PROJECT_NAME}' in AWS account ${ACCOUNT}, Region ${AWS_REGION_NAME}."
echo "The API keeps serving: ${REMAINING[*]}"
if [ "${YES}" != "yes" ]; then
  read -r -p "Type the region id (${TARGET}) to confirm: " ANSWER
  [ "${ANSWER}" = "${TARGET}" ] || fail "Not confirmed. Nothing was changed."
fi

if platform_deployed; then
  step "Deploying the public side for: ${REMAINING[*]}"
  scripts/deploy_platform.sh "${REMAINING[@]}" ${COMMON[@]+"${COMMON[@]}"}
else
  echo "The public side is not deployed, so there is nothing to update there."
fi

step "Deleting region '${TARGET}'"
scripts/destroy.sh "${TARGET}" ${COMMON[@]+"${COMMON[@]}"}
rm -f "${STATE_DIR}/options-${TARGET}"

echo
echo "Region '${TARGET}' is removed. Still on this computer: config/regions/${TARGET}.json and data/${TARGET}/."
