#!/usr/bin/env bash
# deploy_platform.sh: deploy the public side (step 2 of 2): one API for all your regions,
# per-client API keys with plans, usage metering, and the admin console.
# Most people should use scripts/deploy_all.sh, which runs step 1 and this for you.
#
#   scripts/deploy_platform.sh <region-id> [<region-id> ...] [options]
#
# Parameters:
#   <region-id>              required, one or more. EVERY region the API should serve.
#                            Each must already be deployed with scripts/deploy.sh.
#   --aws-region NAME        AWS Region (default: your AWS CLI default). Same one as the regions.
#   --no-domain              use only the address AWS assigns, not your own domain
#   --subdomain NAME         overrides "subdomain" in config/project.json
#   --hosted-zone-id ID      Route 53 zone of your domain (default: looked up by name)
#   --budget-email ADDR      e-mail that is alerted when your monthly AWS bill passes the budget
#   --budget-usd N           monthly budget for that alert (default 5)
#   --no-keep-warm           do not ping the front door every 5 minutes
#   --defaults               forget the remembered options and use the defaults
#
# Options are remembered. Run it again with no options and it uses the options of the last deploy
# (so the budget alert and the domain choice are kept). Give any option and the options you give
# replace the remembered ones. The list of regions is never remembered: always give it.
#
# What it creates: API Gateway, two small Lambda functions, one DynamoDB table, the console login
# in Parameter Store (only if scripts/create_login.sh has not made one already), and with a domain
# a certificate and one DNS record.
# No ECS, no EC2. Docker is not needed for this step.
source "$(dirname "$0")/_common.sh"
want_help "$@"

REGIONS=""; AWS_REGION_OPT=""; FORGET="no"
GIVEN=()
while [ $# -gt 0 ]; do
  case "$1" in
    --aws-region) [ $# -ge 2 ] || fail "$1 needs a value."; AWS_REGION_OPT="$2"; shift 2 ;;
    --subdomain|--hosted-zone-id|--budget-email|--budget-usd) [ $# -ge 2 ] || fail "$1 needs a value."; GIVEN+=("$1" "$2"); shift 2 ;;
    --no-domain|--no-keep-warm) GIVEN+=("$1"); shift ;;
    --defaults) FORGET="yes"; shift ;;
    -*) fail "Unknown option: $1   (see scripts/deploy_platform.sh --help)" ;;
    *) REGIONS="${REGIONS:+${REGIONS},}$1"; shift ;;
  esac
done
[ -n "${REGIONS}" ] || { usage; exit 1; }

use_options platform
USE_DOMAIN="yes"; SUBDOMAIN_OPT=""; ZONE_ID=""
CONTEXT=()
set -- ${OPTIONS[@]+"${OPTIONS[@]}"}
while [ $# -gt 0 ]; do
  case "$1" in
    --no-domain) USE_DOMAIN="no"; shift ;;
    --subdomain) SUBDOMAIN_OPT="$2"; shift 2 ;;
    --hosted-zone-id) ZONE_ID="$2"; shift 2 ;;
    --budget-email) CONTEXT+=(-c "budgetEmail=$2"); shift 2 ;;
    --budget-usd) CONTEXT+=(-c "budgetUsd=$2"); shift 2 ;;
    --no-keep-warm) CONTEXT+=(-c "keepWarm=false"); shift ;;
    *) fail "${STATE_DIR}/options-platform has an option that is not known: $1   (delete that file, or deploy with --defaults)" ;;
  esac
done

step "Checking tools"
find_python
require_tool cdk "AWS CDK CLI not found. Install Node.js, then run: npm install -g aws-cdk"
python_has aws_cdk boto3 || fail "Python packages are missing. Run: scripts/setup.sh"
load_project
[ -z "${SUBDOMAIN_OPT}" ] || SUBDOMAIN="${SUBDOMAIN_OPT}"
aws_env "${AWS_REGION_OPT}"
STACK="${SLUG}-platform"
echo "AWS account ${ACCOUNT}, Region ${AWS_REGION_NAME}, project prefix ${SLUG}"

step "Checking that every region is deployed"
for region in ${REGIONS//,/ }; do
  aws lambda get-function --function-name "${SLUG}-${region}" >/dev/null 2>&1 || fail "Function ${SLUG}-${region} does not exist. Deploy the region first: scripts/deploy.sh ${region}"
  [ -f "data/${region}/manifest.json" ] || fail "data/${region}/manifest.json is missing on this computer. Build the region: scripts/build.sh ${region}"
  echo "${SLUG}-${region}: found"
done

ensure_bootstrapped

step "Looking for your domain"
DOMAIN_NOTE=""
if [ "${USE_DOMAIN}" = "no" ] || [ -z "${DOMAIN}" ] || [ -z "${SUBDOMAIN}" ]; then
  echo "No custom domain: the address AWS assigns will be used."
else
  if [ -z "${ZONE_ID}" ]; then
    ZONE_ID=$(aws route53 list-hosted-zones-by-name --dns-name "${DOMAIN}." --query "HostedZones[?Name=='${DOMAIN}.'].Id | [0]" --output text 2>/dev/null | sed 's|/hostedzone/||' || true)
  fi
  if [ -n "${ZONE_ID}" ] && [ "${ZONE_ID}" != "None" ]; then
    echo "Found the DNS zone of ${DOMAIN} (${ZONE_ID}). The API will be served at https://${SUBDOMAIN}.${DOMAIN}"
    CONTEXT+=(-c "hostedZoneId=${ZONE_ID}" -c "subdomain=${SUBDOMAIN}")
  else
    DOMAIN_NOTE="The DNS zone of ${DOMAIN} is not in Route 53 of this AWS account, so ${SUBDOMAIN}.${DOMAIN} was not set up. See docs/deploy-aws.md, 'Your own domain'."
    echo "${DOMAIN_NOTE}"
  fi
fi

step "Console login in Parameter Store"
LOGIN_OUTPUT=$("${PY}" scripts/console_login.py)
echo "${LOGIN_OUTPUT}"

step "Deploying stack ${STACK}"
mkdir -p .build
OUTPUTS=".build/outputs-platform.json"
cdk deploy "${STACK}" \
  --app "${PY} infra/app.py" \
  -c "platform=${REGIONS}" \
  ${CONTEXT[@]+"${CONTEXT[@]}"} \
  --require-approval never \
  --outputs-file "${OUTPUTS}"
remember_options platform

output() { "${PY}" -c "import json,sys; print(json.load(open(sys.argv[1]))[sys.argv[2]][sys.argv[3]])" "${OUTPUTS}" "${STACK}" "$1"; }

cat <<MSG

Platform deployed for regions: ${REGIONS}

  API for clients:  $(output ApiUrl)
  Admin console:    $(output ConsoleUrl)
  AWS address:      $(output AwsUrl)

${LOGIN_OUTPUT}
${DOMAIN_NOTE}

What to do now:
  1. Open the admin console and sign in.
  2. Create a client. Its API key is shown once; copy it.
  3. Test:   scripts/smoke_test.sh <the API key>

Forgot the console password?   scripts/reset_password.sh
See what is deployed:          scripts/status.sh
Remove everything again:       scripts/destroy_all.sh
MSG
