#!/usr/bin/env bash
# run_local.sh: run the whole platform on this computer: the API, client keys and the admin console.
#
#   scripts/run_local.sh <region-id> [<region-id> ...] [--port N] [--password TEXT]
#   scripts/run_local.sh <region-id> --no-keys [--port N]
#
# Parameters:
#   <region-id>        required, one or more. A region that is not built yet is built first.
#   --port N           port to listen on (default 8080)
#   --password TEXT    console password (default: a random one, printed when the server starts)
#   --no-keys          run only the routing API of ONE region: no API keys, no console, no metering.
#                      Handy for a quick look at a new region.
#
# Then open http://127.0.0.1:8080/admin, sign in as "admin", and create a client to get an API key.
# Everything is kept in memory and is gone when you press Ctrl+C. Needs no AWS account.
source "$(dirname "$0")/_common.sh"
want_help "$@"
find_python

REGIONS=(); EXTRA=(); KEYS="yes"; PASSWORD_GIVEN="no"
while [ $# -gt 0 ]; do
  case "$1" in
    --port) [ $# -ge 2 ] || fail "$1 needs a value."; EXTRA+=("$1" "$2"); shift 2 ;;
    --password) [ $# -ge 2 ] || fail "$1 needs a value."; EXTRA+=("$1" "$2"); PASSWORD_GIVEN="yes"; shift 2 ;;
    --no-keys) KEYS="no"; shift ;;
    -*) fail "Unknown option: $1   (see scripts/run_local.sh --help)" ;;
    *) REGIONS+=("$1"); shift ;;
  esac
done
[ ${#REGIONS[@]} -ge 1 ] || { usage; exit 1; }

for region in "${REGIONS[@]}"; do
  if [ ! -f "data/${region}/tiles.tar" ]; then
    step "Region '${region}' is not built yet; building it now"
    scripts/build.sh "${region}"
  fi
done
if [ "${KEYS}" = "no" ]; then
  [ ${#REGIONS[@]} -eq 1 ] || fail "--no-keys runs one region. Give one region id."
  [ "${PASSWORD_GIVEN}" = "no" ] || fail "--password has no meaning with --no-keys: there is no console."
  exec "${PY}" scripts/local_server.py "${REGIONS[0]}" ${EXTRA[@]+"${EXTRA[@]}"}
fi
exec "${PY}" scripts/local_platform.py "${REGIONS[@]}" ${EXTRA[@]+"${EXTRA[@]}"}
