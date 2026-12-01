#!/usr/bin/env bash
# update_map.sh: refresh regions with the latest OpenStreetMap data.
#
#   scripts/update_map.sh <region-id> [<region-id> ...] [--aws-region NAME]
#   scripts/update_map.sh --all [--aws-region NAME]
#
# What it does, for each region in turn:
#   1. Downloads the map file again and rebuilds the region (scripts/build.sh --fresh)
#   2. Deploys the region again (scripts/deploy.sh), which also deletes the old image
#
# Parameters:
#   <region-id>          one or more regions that are already deployed
#   --all                every region that is deployed, instead of naming them
#   --aws-region NAME    AWS Region of the deployment (default: your AWS CLI default)
#
# Each region keeps the options of its last deploy (memory, weather, public transport).
# Once a month is plenty for most uses. Routes made before the update answer ROUTE_EXPIRED;
# callers simply ask again. The public side does not need deploying again.
# To update the code as well, use scripts/update_all.sh.
source "$(dirname "$0")/_common.sh"
want_help "$@"
[ $# -ge 1 ] || { usage; exit 1; }

REGIONS=(); ALL="no"; COMMON=(); AWS_REGION_OPT=""
while [ $# -gt 0 ]; do
  case "$1" in
    --all) ALL="yes"; shift ;;
    --aws-region) [ $# -ge 2 ] || fail "$1 needs a value."; COMMON+=("$1" "$2"); AWS_REGION_OPT="$2"; shift 2 ;;
    --memory|--weather|--transit-url|--contact|--no-keep-warm|--reserved-concurrency) fail "$1 is not an option of update_map.sh: a region keeps the options of its last deploy. To change them, run: scripts/deploy.sh <region-id> $1 ..." ;;
    -*) fail "Unknown option: $1   (see scripts/update_map.sh --help)" ;;
    *) REGIONS+=("$1"); shift ;;
  esac
done

if [ "${ALL}" = "yes" ]; then
  [ ${#REGIONS[@]} -eq 0 ] || fail "Give region ids or --all, not both."
  find_python
  load_project
  aws_env "${AWS_REGION_OPT}"
  for region in $(deployed_regions); do REGIONS+=("${region}"); done
  [ ${#REGIONS[@]} -ge 1 ] || fail "Nothing is deployed in ${AWS_REGION_NAME} yet. Start with: scripts/deploy_all.sh <region-id>"
  echo "Regions to update: ${REGIONS[*]}"
fi
[ ${#REGIONS[@]} -ge 1 ] || { usage; exit 1; }
for region in "${REGIONS[@]}"; do
  [ -f "config/regions/${region}.json" ] || fail "config/regions/${region}.json does not exist."
done

for region in "${REGIONS[@]}"; do
  step "Fresh map for '${region}'"
  scripts/build.sh "${region}" --fresh
  scripts/deploy.sh "${region}" ${COMMON[@]+"${COMMON[@]}"}
done

echo
echo "Map data updated for: ${REGIONS[*]}"
