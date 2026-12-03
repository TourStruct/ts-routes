#!/usr/bin/env bash
# deploy.sh: deploy one region's routing function to your AWS account (step 1 of 2).
# Most people should use scripts/deploy_all.sh, which runs this and the next step for you.
#
#   scripts/deploy.sh <region-id> [options]
#
# Parameters:
#   <region-id>            required. A region you have built with scripts/build.sh.
#   --aws-region NAME      AWS Region to deploy into (default: your AWS CLI default)
#   --memory MB            memory of the function, 1024 to 10240 (default 2048). More is faster.
#   --no-keep-warm         do not ping the function every 5 minutes
#   --reserved-concurrency N  set aside N concurrent copies for this function, which also caps it at N
#                          (default: none). Free, but taken from the account's Lambda capacity: AWS
#                          refuses it when fewer than 10 would be left unreserved.
#   --transit-url URL      MOTIS 2 compatible public-transport server (optional)
#   --weather open-meteo   switch on weather (optional)
#   --contact TEXT         e-mail or website sent to the optional providers
#   --defaults             forget the remembered options and use the defaults
#
# Options are remembered. Run it again with no options and it uses the options of the last deploy
# of this region. Give any option and the options you give replace the remembered ones.
#
# What it creates: one private Lambda function (<prefix>-<region-id>) and one DynamoDB table.
# No ECS, no EC2. Nothing on the internet can reach the function until step 2,
# scripts/deploy_platform.sh, puts the public API in front of it.
# Needs: Docker running, AWS CLI set up, AWS CDK installed. Check with scripts/check.sh.
source "$(dirname "$0")/_common.sh"
want_help "$@"
[ $# -ge 1 ] || { usage; exit 1; }

REGION_ID="$1"; shift
valid_region_id "${REGION_ID}"
AWS_REGION_OPT=""; FORGET="no"
GIVEN=()
while [ $# -gt 0 ]; do
  case "$1" in
    --aws-region) [ $# -ge 2 ] || fail "$1 needs a value."; AWS_REGION_OPT="$2"; shift 2 ;;
    --memory|--transit-url|--weather|--contact) [ $# -ge 2 ] || fail "$1 needs a value."; GIVEN+=("$1" "$2"); shift 2 ;;
    --reserved-concurrency)
      [ $# -ge 2 ] || fail "$1 needs a value."
      printf '%s' "$2" | grep -Eq '^[1-9][0-9]{0,3}$' || fail "--reserved-concurrency needs a whole number from 1 to 9999, not '$2'."
      GIVEN+=("$1" "$2"); shift 2 ;;
    --no-keep-warm) GIVEN+=("$1"); shift ;;
    --defaults) FORGET="yes"; shift ;;
    *) fail "Unknown option: $1   (see scripts/deploy.sh --help)" ;;
  esac
done

step "Checking tools"
find_python
require_tool cdk "AWS CDK CLI not found. Install Node.js, then run: npm install -g aws-cdk"
require_tool docker "Docker not found. Install Docker Desktop and start it."
docker info >/dev/null 2>&1 || fail "Docker is installed but not running. Start Docker Desktop and try again."
python_has aws_cdk || fail "The Python package aws-cdk-lib is missing. Run: scripts/setup.sh"
load_project
aws_env "${AWS_REGION_OPT}"
STACK="${SLUG}-${REGION_ID}"
echo "AWS account ${ACCOUNT}, Region ${AWS_REGION_NAME}, project prefix ${SLUG}"

step "Checking region data"
[ -f "config/regions/${REGION_ID}.json" ] || fail "config/regions/${REGION_ID}.json does not exist."
for file in tiles.tar places.sqlite manifest.json; do
  [ -f "data/${REGION_ID}/${file}" ] || fail "data/${REGION_ID}/${file} is missing. Build the region first: scripts/build.sh ${REGION_ID}"
done

mkdir -p "${STATE_DIR}" .build
SECRET_FILE="${STATE_DIR}/handle-secret-${REGION_ID}"
if [ ! -f "${SECRET_FILE}" ]; then
  "${PY}" -c "import secrets; print(secrets.token_hex(24))" > "${SECRET_FILE}"
  chmod 600 "${SECRET_FILE}"
  echo "Created ${SECRET_FILE} (keep it; it is reused on every deploy)"
fi

step "Options for this region"
use_options "${REGION_ID}"
CONTEXT=()
set -- ${OPTIONS[@]+"${OPTIONS[@]}"}
while [ $# -gt 0 ]; do
  case "$1" in
    --memory) CONTEXT+=(-c "memory=$2"); shift 2 ;;
    --transit-url) CONTEXT+=(-c "transitUrl=$2"); shift 2 ;;
    --weather) CONTEXT+=(-c "weather=$2"); shift 2 ;;
    --contact) CONTEXT+=(-c "contact=$2"); shift 2 ;;
    --no-keep-warm) CONTEXT+=(-c "keepWarm=false"); shift ;;
    --reserved-concurrency) CONTEXT+=(-c "reservedConcurrency=$2"); shift 2 ;;
    *) fail "${STATE_DIR}/options-${REGION_ID} has an option that is not known: $1   (delete that file, or deploy with --defaults)" ;;
  esac
done
[ ${#OPTIONS[@]} -gt 0 ] || echo "Defaults: 2048 MB of memory, kept warm, no weather, no public transport."

ensure_bootstrapped

step "Building the image and deploying stack ${STACK}"
cdk deploy "${STACK}" \
  --app "${PY} infra/app.py" \
  -c "region=${REGION_ID}" \
  ${CONTEXT[@]+"${CONTEXT[@]}"} \
  --parameters "${STACK}:HandleSecret=$(cat "${SECRET_FILE}")" \
  --require-approval never
remember_options "${REGION_ID}"

step "Removing older images of this region (they would keep costing storage)"
REPO="cdk-hnb659fds-container-assets-${ACCOUNT}-${AWS_REGION_NAME}"
CURRENT_TAG=$(aws lambda get-function --function-name "${STACK}" --query 'Code.ImageUri' --output text 2>/dev/null | sed 's/.*://' || true)
case "${CURRENT_TAG}" in
  "${STACK}-"*)
    OLD_TAGS=$(aws ecr list-images --repository-name "${REPO}" --filter tagStatus=TAGGED \
      --query "imageIds[?starts_with(imageTag, '${STACK}-') && imageTag != '${CURRENT_TAG}'].imageTag" --output text 2>/dev/null || true)
    COUNT=0
    for tag in ${OLD_TAGS}; do
      aws ecr batch-delete-image --repository-name "${REPO}" --image-ids "imageTag=${tag}" >/dev/null 2>&1 && COUNT=$((COUNT + 1))
    done
    echo "Removed ${COUNT} older image(s)."
    ;;
  *) echo "Skipped: could not read the tag of the image in use." ;;
esac

cat <<MSG

Region '${REGION_ID}' is deployed as the private function ${STACK}.

Next, put the public API, client API keys and the admin console in front of it
(list every region you have deployed):

  scripts/deploy_platform.sh ${REGION_ID}

Or call it from your own backend, with no public API: docs/use-the-engine.md
Check it now with:  scripts/invoke.sh ${REGION_ID}
MSG
