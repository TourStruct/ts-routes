#!/usr/bin/env bash
# add_region.sh: add one more country to a deployment that is already running.
#
#   scripts/add_region.sh <region-id> [options]
#
# For a country that has no settings file yet, create one first:
#   scripts/new_region.sh nz --country "New Zealand" --timezone Pacific/Auckland --currency NZD
#   scripts/add_region.sh nz
#
# What it does, in order:
#   1. Builds the region if it is not built yet
#   2. Deploys its routing function (scripts/deploy.sh)
#   3. Deploys the public side again with ALL deployed regions, old and new (scripts/deploy_platform.sh)
#
# Parameters:
#   <region-id>            required. Needs a file config/regions/<region-id>.json
#                          (included: ad, ie, au; make your own with scripts/new_region.sh).
#   --aws-region NAME      AWS Region (default: your AWS CLI default)
#   --memory MB            memory of the new routing function (default 2048)
#   --weather open-meteo   switch on weather for the new region
#   --transit-url URL      public-transport server for the new region
#   --contact TEXT         contact sent to those providers
#   --no-keep-warm         do not ping the new function every 5 minutes
#
# Clients keep the same address and the same keys. The public side keeps the options of its last
# deploy (budget alert, domain). The map data of the other regions must be on this computer too
# (in data/<id>/), because their outlines are read from there.
# It also works for the very first region, when nothing is deployed yet.
source "$(dirname "$0")/_common.sh"
want_help "$@"
[ $# -ge 1 ] || { usage; exit 1; }

NEW="$1"; shift
COMMON=(); REGION_OPTS=(); AWS_REGION_OPT=""
while [ $# -gt 0 ]; do
  case "$1" in
    --aws-region) [ $# -ge 2 ] || fail "$1 needs a value."; COMMON+=("$1" "$2"); AWS_REGION_OPT="$2"; shift 2 ;;
    --memory|--weather|--transit-url|--contact) [ $# -ge 2 ] || fail "$1 needs a value."; REGION_OPTS+=("$1" "$2"); shift 2 ;;
    --no-keep-warm) REGION_OPTS+=("$1"); shift ;;
    *) fail "Unknown option: $1   (see scripts/add_region.sh --help)" ;;
  esac
done
valid_region_id "${NEW}"
[ -f "config/regions/${NEW}.json" ] || fail "config/regions/${NEW}.json does not exist. Create it first: scripts/new_region.sh ${NEW} --country NAME --timezone ZONE --currency CODE"

find_python
load_project
aws_env "${AWS_REGION_OPT}"
EXISTING=$(deployed_regions | tr '\n' ' ')
for region in ${EXISTING}; do
  [ "${region}" = "${NEW}" ] || [ -f "data/${region}/manifest.json" ] || fail "data/${region}/manifest.json is missing on this computer. Region '${region}' is deployed and its outline is needed. Build it: scripts/build.sh ${region}"
done

if [ ! -f "data/${NEW}/tiles.tar" ]; then
  step "Region '${NEW}' is not built yet; building it now"
  scripts/build.sh "${NEW}"
fi
scripts/deploy.sh "${NEW}" ${COMMON[@]+"${COMMON[@]}"} ${REGION_OPTS[@]+"${REGION_OPTS[@]}"}

ALL=()
for region in ${EXISTING} "${NEW}"; do
  case " ${ALL[*]:-} " in *" ${region} "*) ;; *) ALL+=("${region}") ;; esac
done
step "Deploying the public side for: ${ALL[*]}"
scripts/deploy_platform.sh "${ALL[@]}" ${COMMON[@]+"${COMMON[@]}"}
