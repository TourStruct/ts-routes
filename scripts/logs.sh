#!/usr/bin/env bash
# logs.sh: read the logs of one function.
#
#   scripts/logs.sh <front | admin | region-id> [--since 30m] [--follow] [--aws-region NAME]
#
# Parameters:
#   front | admin | <region-id>   required. Which function: the front door, the admin console,
#                                 or a region's routing function (for example: ie).
#   --since TIME                  how far back to look, such as 10m, 2h or 1d (default 1h)
#   --follow                      keep showing new lines until you press Ctrl+C
#   --aws-region NAME             AWS Region of the deployment (default: your AWS CLI default)
source "$(dirname "$0")/_common.sh"
want_help "$@"
[ $# -ge 1 ] || { usage; exit 1; }

TARGET="$1"; shift
SINCE="1h"; FOLLOW=(); AWS_REGION_OPT=""
while [ $# -gt 0 ]; do
  case "$1" in
    --since) SINCE="$2"; shift 2 ;;
    --follow) FOLLOW=(--follow); shift ;;
    --aws-region) AWS_REGION_OPT="$2"; shift 2 ;;
    *) fail "Unknown option: $1   (see scripts/logs.sh --help)" ;;
  esac
done
find_python
load_project
aws_env "${AWS_REGION_OPT}"
exec aws logs tail "/aws/lambda/${SLUG}-${TARGET}" --since "${SINCE}" ${FOLLOW[@]+"${FOLLOW[@]}"}
