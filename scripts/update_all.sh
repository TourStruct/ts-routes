#!/usr/bin/env bash
# update_all.sh: the whole update in one command: fresh maps and the current code, for everything deployed.
#
#   scripts/update_all.sh [--smoke-test KEY] [--aws-region NAME]
#
# What it does, in order:
#   1. scripts/check.sh            stops early if a tool or the AWS login is missing
#   2. Finds the regions that are deployed
#   3. scripts/build.sh --fresh    for each region: downloads the newest map and rebuilds
#   4. scripts/deploy.sh           for each region: new map and current code
#   5. scripts/deploy_platform.sh  the public side
#   6. scripts/smoke_test.sh       only with --smoke-test: checks that the API answers
#
# Parameters:
#   --smoke-test KEY     a client's API key. When given, the API is tested at the end and the
#                        script fails if a call does not behave as expected.
#   --aws-region NAME    AWS Region of the deployment (default: your AWS CLI default)
#
# Nothing is deployed until every map has been built, so a failed download changes nothing on AWS.
# Every stack keeps the options of its last deploy. Clients and their keys are kept.
# Routes made before the update answer ROUTE_EXPIRED; callers simply ask again.
# Once a month is plenty. To run it on a schedule, see "Run the update on a schedule" in docs/scripts.md.
source "$(dirname "$0")/_common.sh"
want_help "$@"

KEY=""; COMMON=(); AWS_REGION_OPT=""
while [ $# -gt 0 ]; do
  case "$1" in
    --smoke-test) [ $# -ge 2 ] || fail "$1 needs an API key."; KEY="$2"; shift 2 ;;
    --aws-region) [ $# -ge 2 ] || fail "$1 needs a value."; COMMON+=("$1" "$2"); AWS_REGION_OPT="$2"; shift 2 ;;
    *) fail "Unknown option: $1   (see scripts/update_all.sh --help)" ;;
  esac
done

scripts/check.sh ${COMMON[@]+"${COMMON[@]}"}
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
done

for region in "${REGIONS[@]}"; do
  step "Fresh map for '${region}'"
  scripts/build.sh "${region}" --fresh
done

scripts/update_code.sh ${COMMON[@]+"${COMMON[@]}"}

if [ -n "${KEY}" ]; then
  step "Testing the API"
  scripts/smoke_test.sh "${KEY}" ${COMMON[@]+"${COMMON[@]}"}
fi

echo
echo "Everything is up to date: ${REGIONS[*]}"
