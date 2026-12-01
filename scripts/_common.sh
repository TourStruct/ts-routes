# Shared helpers for the scripts in this folder. This file is sourced, not run.
#
# After sourcing, the working directory is the project root and these are available:
#   step, ok, warn, fail      messages
#   want_help "$@"            print the calling script's header and exit when -h or --help is given
#   find_python               sets PY: $PYTHON if set, else .venv/bin/python, else python3
#   load_project              sets SLUG, PROJECT_NAME, DOMAIN, SUBDOMAIN from config/project.json
#   aws_env [region]          sets and exports AWS_REGION, sets AWS_REGION_NAME and ACCOUNT;
#                             stops when ${STATE_DIR}/aws-account pins a different account
#   require_tool cmd hint     stop with a hint when a command is missing
#   python_has mod [mod ...]  true when those Python packages are installed (does not load them)
#   deployed_regions          prints the region ids that have a stack in this AWS account
#   stack_output stack key    prints one CloudFormation output value
#   platform_deployed         true when the public side has a stack in this AWS account
#   valid_region_id id        stop unless the id can be used as a region id
#   use_options name          sets OPTIONS from GIVEN, or from the last deploy when GIVEN is empty
#   remember_options name     saves OPTIONS for the next deploy

set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${ROOT}"
export JSII_SILENCE_WARNING_UNTESTED_NODE_VERSION=1
STATE_DIR="${TSROUTES_STATE_DIR:-.tsroutes}"

step() { printf '\n== %s\n' "$1"; }
ok()   { printf '  ok       %s\n' "$1"; }
warn() { printf '  warning  %s\n' "$1"; }
fail() { printf '\nERROR: %s\n' "$1" >&2; exit 1; }

usage() {
  # Prints the comment block at the top of the calling script.
  awk 'NR == 1 { next } /^#/ { sub(/^# ?/, ""); print; next } { exit }' "$0"
}

want_help() {
  local arg
  for arg in "$@"; do
    case "${arg}" in -h|--help) usage; exit 0 ;; esac
  done
}

find_python() {
  PY="${PYTHON:-}"
  if [ -z "${PY}" ]; then
    PY=python3
    if [ -x .venv/bin/python ]; then PY=.venv/bin/python; fi
  fi
}

load_project() {
  [ -n "${PY:-}" ] || find_python
  [ -f config/project.json ] || fail "config/project.json is missing."
  local values
  values=$("${PY}" -c "
import json
d = json.load(open('config/project.json'))
print('\t'.join([d.get('slug', ''), d.get('name', ''), d.get('domain', '') or '-', d.get('subdomain', '') or '-']))") || fail "config/project.json cannot be read."
  SLUG=$(printf '%s' "${values}" | cut -f1)
  PROJECT_NAME=$(printf '%s' "${values}" | cut -f2)
  DOMAIN=$(printf '%s' "${values}" | cut -f3); [ "${DOMAIN}" = "-" ] && DOMAIN=""
  SUBDOMAIN=$(printf '%s' "${values}" | cut -f4); [ "${SUBDOMAIN}" = "-" ] && SUBDOMAIN=""
  [ -n "${SLUG}" ] || fail "config/project.json has no 'slug'. Run: scripts/configure.sh"
}

require_tool() {
  command -v "$1" >/dev/null 2>&1 || fail "$2"
}

python_has() {
  [ -n "${PY:-}" ] || find_python
  "${PY}" -c "import importlib.util, sys; sys.exit(0 if all(importlib.util.find_spec(name) for name in sys.argv[1:]) else 1)" "$@" 2>/dev/null
}

aws_env() {
  require_tool aws "AWS CLI not found. Install it, then run: aws configure"
  if [ -n "${1:-}" ]; then export AWS_REGION="$1" AWS_DEFAULT_REGION="$1"; fi
  AWS_REGION_NAME="${AWS_REGION:-${AWS_DEFAULT_REGION:-$(aws configure get region 2>/dev/null || true)}}"
  [ -n "${AWS_REGION_NAME}" ] || fail "No AWS Region is set. Run: aws configure   (or pass --aws-region NAME)"
  export AWS_REGION="${AWS_REGION_NAME}" AWS_DEFAULT_REGION="${AWS_REGION_NAME}"
  ACCOUNT=$(aws sts get-caller-identity --query Account --output text 2>/dev/null) || fail "AWS credentials are not set up. Run: aws configure"
  check_pinned_account
}

# When ${STATE_DIR}/aws-account holds an account id, every AWS script refuses to run against another
# account, so a stray AWS_PROFILE or default login cannot deploy a second copy somewhere unintended.
check_pinned_account() {
  local file="${STATE_DIR}/aws-account" expected
  [ -s "${file}" ] || return 0
  expected=$(tr -d '[:space:]' < "${file}")
  [ "${ACCOUNT}" = "${expected}" ] || fail "This project is pinned to AWS account ${expected} (${file}), but the active login is account ${ACCOUNT}. Switch AWS_PROFILE or your credentials; edit that file only if the project really moves."
}

deployed_regions() {
  # Region stacks are named <slug>-<region>; the platform stack is <slug>-platform.
  local names name
  names=$(aws cloudformation list-stacks \
    --stack-status-filter CREATE_COMPLETE UPDATE_COMPLETE UPDATE_ROLLBACK_COMPLETE \
    --query "StackSummaries[?starts_with(StackName, '${SLUG}-')].StackName" --output text 2>/dev/null || true)
  for name in ${names}; do
    # Be strict: only "<slug>-<region id>" counts, so stacks of other projects are never picked up.
    case "${name}" in "${SLUG}-"*) name="${name#${SLUG}-}" ;; *) continue ;; esac
    [ "${name}" != "platform" ] || continue
    printf '%s' "${name}" | grep -Eq '^[a-z0-9]{2,8}$' || continue
    printf '%s\n' "${name}"
  done
}

platform_deployed() {
  local state
  state=$(aws cloudformation describe-stacks --stack-name "${SLUG}-platform" --query 'Stacks[0].StackStatus' --output text 2>/dev/null || true)
  [ -n "${state}" ] && [ "${state}" != "None" ]
}

valid_region_id() {
  printf '%s' "$1" | grep -Eq '^[a-z0-9]{2,8}$' || fail "'$1' cannot be a region id. Use 2 to 8 lowercase letters or digits, for example nz."
  case "$1" in platform|front|admin) fail "'$1' cannot be a region id: the name is used by the public side." ;; esac
}

# Deploy options are remembered per stack in ${STATE_DIR}/options-<name>, one word per line, so that
# an update keeps what was chosen before. The caller fills the array GIVEN and sets FORGET to yes or no.
use_options() {
  local file="${STATE_DIR}/options-$1" line
  OPTIONS=()
  if [ "${FORGET:-no}" = "yes" ]; then rm -f "${file}"; fi
  if [ ${#GIVEN[@]} -gt 0 ]; then
    OPTIONS=("${GIVEN[@]}")
  elif [ -s "${file}" ]; then
    while IFS= read -r line; do OPTIONS+=("${line}"); done < "${file}"
    echo "Using the options of the last deploy: ${OPTIONS[*]}"
  fi
}

remember_options() {
  local file="${STATE_DIR}/options-$1"
  mkdir -p "${STATE_DIR}"
  if [ ${#OPTIONS[@]} -gt 0 ]; then printf '%s\n' "${OPTIONS[@]}" > "${file}"; else rm -f "${file}"; fi
}

stack_output() {
  aws cloudformation describe-stacks --stack-name "$1" \
    --query "Stacks[0].Outputs[?OutputKey=='$2'].OutputValue | [0]" --output text 2>/dev/null || true
}

ensure_bootstrapped() {
  step "Preparing the account for CDK (first time only)"
  if aws cloudformation describe-stacks --stack-name CDKToolkit >/dev/null 2>&1; then
    echo "Already prepared."
  else
    cdk bootstrap "aws://${ACCOUNT}/${AWS_REGION_NAME}"
  fi
}
