#!/usr/bin/env bash
# deploy_all.sh: put everything in your AWS account with one command.
#
#   scripts/deploy_all.sh <region-id> [<region-id> ...] [options]
#
#   scripts/deploy_all.sh ad
#   scripts/deploy_all.sh ie ad --budget-email you@example.com
#
# What it does, in order:
#   1. scripts/check.sh          stops early if a tool or the AWS login is missing
#   2. scripts/build.sh          for each region that is not built yet
#   3. scripts/deploy.sh         for each region: the private routing function
#   4. scripts/deploy_platform.sh  the public API, client keys and the admin console
#
# Parameters:
#   <region-id>              required, one or more. Every region the API should serve.
#   --aws-region NAME        AWS Region for everything (default: your AWS CLI default)
#   --budget-email ADDR      e-mail that is alerted when your monthly AWS bill passes the budget
#   --budget-usd N           monthly budget for that alert (default 5)
#   --no-domain              use only the address AWS assigns
#   --subdomain NAME         overrides "subdomain" in config/project.json
#   --hosted-zone-id ID      Route 53 zone of your domain (default: looked up by name)
#   --memory MB              memory of the routing functions (default 2048)
#   --no-keep-warm           do not ping the functions every 5 minutes
#   --weather open-meteo     switch on weather
#   --transit-url URL        MOTIS 2 compatible public-transport server
#   --contact TEXT           e-mail or website sent to the weather and transit providers
#   --defaults               forget the remembered options and use the defaults
#
# To choose the admin console's username and password yourself, run scripts/create_login.sh first.
# Otherwise the login "admin" with a random password is created and printed at the end.
# Safe to run again: it updates what is there. Clients and their keys are kept.
# Options are remembered: run it again with no options and the options of the last deploy are used.
# At the end it prints the API address, the console address and, the first time, the console password.
source "$(dirname "$0")/_common.sh"
want_help "$@"

REGIONS=(); COMMON=(); REGION_OPTS=(); PLATFORM_OPTS=(); CHECK_OPTS=()
while [ $# -gt 0 ]; do
  case "$1" in
    --aws-region) COMMON+=("$1" "$2"); CHECK_OPTS+=("$1" "$2"); shift 2 ;;
    --budget-email|--budget-usd|--subdomain|--hosted-zone-id) PLATFORM_OPTS+=("$1" "$2"); shift 2 ;;
    --no-domain) PLATFORM_OPTS+=("$1"); shift ;;
    --memory|--weather|--transit-url|--contact) REGION_OPTS+=("$1" "$2"); shift 2 ;;
    --no-keep-warm|--defaults) REGION_OPTS+=("$1"); PLATFORM_OPTS+=("$1"); shift ;;
    -*) fail "Unknown option: $1   (see scripts/deploy_all.sh --help)" ;;
    *) REGIONS+=("$1"); shift ;;
  esac
done
[ ${#REGIONS[@]} -ge 1 ] || { usage; exit 1; }

scripts/check.sh ${CHECK_OPTS[@]+"${CHECK_OPTS[@]}"}

for region in "${REGIONS[@]}"; do
  if [ ! -f "data/${region}/tiles.tar" ]; then
    step "Region '${region}' is not built yet; building it now"
    scripts/build.sh "${region}"
  fi
done

for region in "${REGIONS[@]}"; do
  step "Deploying region '${region}'"
  scripts/deploy.sh "${region}" ${COMMON[@]+"${COMMON[@]}"} ${REGION_OPTS[@]+"${REGION_OPTS[@]}"}
done

scripts/deploy_platform.sh "${REGIONS[@]}" ${COMMON[@]+"${COMMON[@]}"} ${PLATFORM_OPTS[@]+"${PLATFORM_OPTS[@]}"}
