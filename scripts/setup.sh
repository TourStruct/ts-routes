#!/usr/bin/env bash
# setup.sh: get the project ready on this computer. Run it once after cloning.
#
#   scripts/setup.sh
#
# What it does:
#   1. Creates a private Python environment in .venv/
#   2. Installs the project's Python packages into it
#   3. Runs scripts/check.sh --local to confirm everything needed to run locally is there
#
# Parameters: none.
# Needs: Python 3.12 or newer. No AWS account.
source "$(dirname "$0")/_common.sh"
want_help "$@"

step "Python environment"
BASE_PY="${PYTHON:-python3}"
require_tool "${BASE_PY}" "Python 3 not found. Install Python 3.12 or newer from https://www.python.org/"
"${BASE_PY}" -c "import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)" || fail "Python 3.12 or newer is needed. You have: $("${BASE_PY}" --version 2>&1)"
if [ -d .venv ]; then
  echo "Using the existing .venv/"
else
  "${BASE_PY}" -m venv .venv
  echo "Created .venv/"
fi

step "Installing Python packages (a few minutes the first time)"
.venv/bin/python -m pip install --quiet --upgrade pip
.venv/bin/python -m pip install --quiet -e '.[dev]'
echo "Installed."

PYTHON="" scripts/check.sh --local

cat <<MSG

Setup finished. Next:

  scripts/configure.sh              give the project your own name (before deploying)
  scripts/run_local.sh ad           try it on this computer
  scripts/deploy_all.sh ad          put it in your AWS account
MSG
