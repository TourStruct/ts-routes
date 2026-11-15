#!/usr/bin/env bash
# update_code.sh: put the code and settings on this computer onto AWS, without downloading new maps.
# Use it after you pulled a new version of the project, or changed code, prices or plans.
#
#   scripts/update_code.sh [--only-platform] [--aws-region NAME]
#
# What it does, in order:
#   1. Finds the regions that are deployed
#   2. Deploys each region again with the map data already on this computer (scripts/deploy.sh)
#   3. Deploys the public side again for all of them (scripts/deploy_platform.sh)
#
# Parameters:
#   --only-platform      skip step 2. Enough when only plans, AWS prices, the console or the
#                        front door changed. Needs no Docker and takes a minute or two.
#   --aws-region NAME    AWS Region of the deployment (default: your AWS CLI default)
#
# Every stack keeps the options of its last deploy (memory, weather, budget alert, domain).
# Clients and their keys are kept. If the new version changed the Python packages, run
# scripts/setup.sh first. To get new maps as well, use scripts/update_all.sh.
source "$(dirname "$0")/_common.sh"
want_help "$@"

ONLY_PLATFORM="no"; COMMON=(); AWS_REGION_OPT=""
while [ $# -gt 0 ]; do
  case "$1" in
    --only-platform) ONLY_PLATFORM="yes"; shift ;;
    --aws-region) [ $# -ge 2 ] || fail "$1 needs a value."; COMMON+=("$1" "$2"); AWS_REGION_OPT="$2"; shift 2 ;;
    *) fail "Unknown option: $1   (see scripts/update_code.sh --help)" ;;
  esac
done
find_python
load_project
aws_env "${AWS_REGION_OPT}"

step "Finding what is deployed"
REGIONS=()
for region in $(deployed_regions); do REGIONS+=("${region}"); done
[ ${#REGIONS[@]} -ge 1 ] || fail "Nothing is deployed in ${AWS_REGION_NAME} yet. Start with: scripts/deploy_all.sh <region-id>"
echo "Regions: ${REGIONS[*]}"
for region in "${REGIONS[@]}"; do
  [ -f "config/regions/${region}.json" ] || fail "config/regions/${region}.json is missing on this computer, but region '${region}' is deployed."
  for file in tiles.tar places.sqlite manifest.json; do
    [ -f "data/${region}/${file}" ] || fail "data/${region}/${file} is missing on this computer. Build the region first: scripts/build.sh ${region}"
  done
done

if [ "${ONLY_PLATFORM}" = "no" ]; then
  for region in "${REGIONS[@]}"; do
    step "Updating region '${region}'"
    scripts/deploy.sh "${region}" ${COMMON[@]+"${COMMON[@]}"}
  done
fi

if platform_deployed || [ "${ONLY_PLATFORM}" = "yes" ]; then
  step "Updating the public side for: ${REGIONS[*]}"
  scripts/deploy_platform.sh "${REGIONS[@]}" ${COMMON[@]+"${COMMON[@]}"}
else
  warn "The public side is not deployed yet. Run: scripts/deploy_platform.sh ${REGIONS[*]}"
fi

echo
echo "Update finished. Check it with:  scripts/smoke_test.sh <an API key>"
