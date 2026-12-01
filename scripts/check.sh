#!/usr/bin/env bash
# check.sh: check that this computer has what is needed. Changes nothing.
#
#   scripts/check.sh            everything needed to deploy to AWS
#   scripts/check.sh --local    only what is needed to run on this computer
#
# Parameters:
#   --local              skip the AWS, Docker and CDK checks
#   --aws-region NAME    check against this AWS Region instead of your default
#
# Exit status: 0 when everything required is present, 1 otherwise.
source "$(dirname "$0")/_common.sh"
want_help "$@"

LOCAL="no"; REGION_OPT=""
while [ $# -gt 0 ]; do
  case "$1" in
    --local) LOCAL="yes"; shift ;;
    --aws-region) REGION_OPT="$2"; shift 2 ;;
    *) fail "Unknown option: $1   (see scripts/check.sh --help)" ;;
  esac
done

PROBLEMS=0
bad() { printf '  MISSING  %s\n           fix: %s\n' "$1" "$2"; PROBLEMS=$((PROBLEMS + 1)); }

step "On this computer"
find_python
if "${PY}" -c "import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)" 2>/dev/null; then
  ok "Python $("${PY}" -c 'import platform; print(platform.python_version())') (${PY})"
else
  bad "Python 3.12 or newer" "install it from https://www.python.org/"
fi
if python_has valhalla pydantic osmium; then
  ok "Python packages for routing and map building"
else
  bad "Python packages" "run scripts/setup.sh"
fi
if SETTINGS=$("${PY}" -c "
import sys; sys.path.insert(0, 'src')
from pathlib import Path
from tsroutes.platform.project import load_project
p = load_project(Path('.'))
print(f'{p.name}, prefix {p.slug}, ' + (f'address {p.hostname}' if p.hostname else 'no own domain'))" 2>&1); then
  ok "config/project.json: ${SETTINGS}"
else
  bad "config/project.json is not valid: ${SETTINGS}" "run scripts/configure.sh"
fi
BUILT=$(ls data/*/tiles.tar 2>/dev/null | sed 's|data/||; s|/tiles.tar||' | tr '\n' ' ' || true)
if [ -n "${BUILT}" ]; then ok "Regions built: ${BUILT}"; else warn "No region is built yet. Run: scripts/build.sh ad"; fi

if [ "${LOCAL}" = "no" ]; then
  step "For deploying to AWS"
  if python_has aws_cdk boto3; then ok "Python packages for deploying"; else bad "Python packages aws-cdk-lib and boto3" "run scripts/setup.sh"; fi
  if command -v docker >/dev/null 2>&1; then
    if docker info >/dev/null 2>&1; then ok "Docker is running"; else bad "Docker is installed but not running" "start Docker Desktop"; fi
  else
    bad "Docker" "install Docker Desktop from https://www.docker.com/products/docker-desktop/"
  fi
  if command -v node >/dev/null 2>&1; then ok "Node.js $(node --version 2>/dev/null)"; else bad "Node.js" "install it from https://nodejs.org/"; fi
  if command -v cdk >/dev/null 2>&1; then ok "AWS CDK $(cdk --version 2>/dev/null | head -1)"; else bad "AWS CDK" "run: npm install -g aws-cdk"; fi
  if command -v aws >/dev/null 2>&1; then
    [ -n "${REGION_OPT}" ] && export AWS_REGION="${REGION_OPT}" AWS_DEFAULT_REGION="${REGION_OPT}"
    REGION_NAME="${AWS_REGION:-${AWS_DEFAULT_REGION:-$(aws configure get region 2>/dev/null || true)}}"
    if ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text 2>/dev/null); then
      ok "AWS login works: account ${ACCOUNT_ID}"
      if [ -s "${STATE_DIR}/aws-account" ]; then
        PINNED=$(tr -d '[:space:]' < "${STATE_DIR}/aws-account")
        if [ "${ACCOUNT_ID}" = "${PINNED}" ]; then
          ok "Matches the pinned account in ${STATE_DIR}/aws-account"
        else
          bad "The active login is account ${ACCOUNT_ID}, but the project is pinned to ${PINNED}" "switch AWS_PROFILE or your credentials"
        fi
      fi
    else
      bad "AWS login" "run: aws configure"
    fi
    if [ -n "${REGION_NAME}" ]; then ok "AWS Region: ${REGION_NAME}"; else bad "No AWS Region chosen" "run: aws configure   (or pass --aws-region NAME)"; fi
    PREFIX=$( (load_project >/dev/null 2>&1 && printf '%s' "${SLUG}") || true)
    if [ -n "${ACCOUNT_ID:-}" ] && [ -n "${REGION_NAME}" ] && [ -n "${PREFIX}" ]; then
      if aws ssm get-parameter --name "/${PREFIX}/console-login" >/dev/null 2>&1; then
        ok "Console login exists in Parameter Store: /${PREFIX}/console-login"
      else
        warn "No console login yet. Choose one with scripts/create_login.sh, or the first deploy makes one for you."
      fi
    fi
  else
    bad "AWS CLI" "install it: https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html"
  fi
fi

echo
if [ "${PROBLEMS}" -eq 0 ]; then
  echo "Everything needed is here."
else
  echo "${PROBLEMS} thing(s) to fix before continuing."
  exit 1
fi
