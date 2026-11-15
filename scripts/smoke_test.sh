#!/usr/bin/env bash
# smoke_test.sh: call the API a few times and show what came back and how long it took.
#
#   scripts/smoke_test.sh <api-key>              tests your deployment on AWS
#   scripts/smoke_test.sh <address> <api-key>    tests any address, for example http://127.0.0.1:8080
#
# Parameters:
#   <api-key>            required. A client's key, created in the admin console.
#   <address>            optional. Without it, the address of your deployed API is looked up.
#   --aws-region NAME    AWS Region of the deployment, used for that lookup
#
# Run it twice on AWS: the first run includes a cold start, the second shows normal speed.
# Exit status: 0 when every call behaved as expected, 1 otherwise.
source "$(dirname "$0")/_common.sh"
want_help "$@"

ARGS=(); AWS_REGION_OPT=""
while [ $# -gt 0 ]; do
  case "$1" in
    --aws-region) AWS_REGION_OPT="$2"; shift 2 ;;
    -*) fail "Unknown option: $1   (see scripts/smoke_test.sh --help)" ;;
    *) ARGS+=("$1"); shift ;;
  esac
done
find_python
case ${#ARGS[@]} in
  1)
    load_project
    aws_env "${AWS_REGION_OPT}"
    ADDRESS=$(stack_output "${SLUG}-platform" ApiUrl)
    if [ -z "${ADDRESS}" ] || [ "${ADDRESS}" = "None" ]; then fail "No deployed API found for prefix '${SLUG}' in ${AWS_REGION_NAME}. Deploy first, or pass the address: scripts/smoke_test.sh <address> <api-key>"; fi
    KEY="${ARGS[0]}"
    ;;
  2) ADDRESS="${ARGS[0]}"; KEY="${ARGS[1]}" ;;
  *) usage; exit 1 ;;
esac
echo "Testing ${ADDRESS}"
exec "${PY}" scripts/smoke_test.py "${ADDRESS}" "${KEY}"
