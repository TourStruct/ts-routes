#!/usr/bin/env bash
# invoke.sh: call one deployed region's routing function directly, without the public API.
# Use it to check a region right after a deploy, or when only the regions are deployed
# (for example when your own backend calls them).
#
#   scripts/invoke.sh <region-id>                               GET /v1/coverage
#   scripts/invoke.sh <region-id> <method> <path> [<json-body>]
#
#   scripts/invoke.sh lk POST /v1/routes '{"origin":{"lat":6.93,"lon":79.85},"destination":{"lat":7.29,"lon":80.63},"mode":"car","include":["geometry"]}'
#
# Parameters:
#   <region-id>          required. A region deployed with scripts/deploy.sh.
#   <method> <path>      optional, default GET /v1/coverage. A query may follow the path (?include=geometry).
#   <json-body>          optional. The request body, for POST.
#   --aws-region NAME    AWS Region of the deployment (default: your AWS CLI default)
#
# It prints the status, how long the call took and what the request used, then the answer.
# Exit status: 0 when the function answered with a status below 400, 1 otherwise.
source "$(dirname "$0")/_common.sh"
want_help "$@"
[ $# -ge 1 ] || { usage; exit 1; }

REGION_ID="$1"; shift
valid_region_id "${REGION_ID}"
AWS_REGION_OPT=""; ARGS=()
while [ $# -gt 0 ]; do
  case "$1" in
    --aws-region) [ $# -ge 2 ] || fail "$1 needs a value."; AWS_REGION_OPT="$2"; shift 2 ;;
    --*) fail "Unknown option: $1   (see scripts/invoke.sh --help)" ;;
    *) ARGS+=("$1"); shift ;;
  esac
done
METHOD="${ARGS[0]:-GET}"
URL_PATH="${ARGS[1]:-/v1/coverage}"
BODY="${ARGS[2]:-}"
[ ${#ARGS[@]} -le 3 ] || fail "Too many arguments. Put the JSON body in single quotes."
case "${METHOD}" in GET|POST) ;; *) fail "The method must be GET or POST, not '${METHOD}'." ;; esac

find_python
load_project
aws_env "${AWS_REGION_OPT}"
FUNCTION="${SLUG}-${REGION_ID}"

WORK=$(mktemp -d)
trap 'rm -rf "${WORK}"' EXIT
# The function takes the same event API Gateway would send it (HTTP API, payload version 2.0).
"${PY}" - "${METHOD}" "${URL_PATH}" "${BODY}" > "${WORK}/event.json" <<'PY' || fail "The body is not valid JSON."
import json, sys, urllib.parse
method, target, body = sys.argv[1], sys.argv[2], sys.argv[3]
path, _, query = target.partition("?")
if body:
    json.loads(body)
print(json.dumps({
    "version": "2.0",
    "rawPath": path,
    "queryStringParameters": dict(urllib.parse.parse_qsl(query)) or None,
    "requestContext": {"http": {"method": method}, "requestId": "invoke-sh"},
    "body": body or None,
    "isBase64Encoded": False,
}))
PY

echo "Calling ${FUNCTION} in ${AWS_REGION_NAME}: ${METHOD} ${URL_PATH}"
STARTED=$("${PY}" -c "import time; print(time.time())")
aws lambda invoke --function-name "${FUNCTION}" --cli-binary-format raw-in-base64-out \
  --payload "fileb://${WORK}/event.json" "${WORK}/answer.json" > "${WORK}/invoke.json" \
  || fail "Could not call ${FUNCTION}. Is the region deployed? Check with scripts/status.sh"

exec "${PY}" - "${WORK}/invoke.json" "${WORK}/answer.json" "${STARTED}" <<'PY'
import json, sys, time
invoke = json.load(open(sys.argv[1])) if open(sys.argv[1]).read().strip() else {}
answer = json.load(open(sys.argv[2]))
seconds = time.time() - float(sys.argv[3])
if invoke.get("FunctionError"):
    print(f"The function failed ({invoke['FunctionError']}) after {seconds:.1f} s:")
    print(json.dumps(answer, indent=2))
    sys.exit(1)
status = int(answer.get("statusCode", 500))
metrics = (answer.get("headers") or {}).get("x-tsroutes-metrics")
print(f"Status {status} in {seconds:.1f} s (including the AWS CLI)" + (f"; used: {metrics}" if metrics else ""))
try:
    print(json.dumps(json.loads(answer.get("body") or "null"), indent=2, ensure_ascii=False))
except ValueError:
    print(answer.get("body"))
sys.exit(0 if status < 400 else 1)
PY
