#!/usr/bin/env bash
# verify.sh: the one check to run before calling a change done. Needs no AWS account.
#
#   scripts/verify.sh                 everything: API docs, all tests
#   scripts/verify.sh --no-tests      only the API documentation check
#   scripts/verify.sh -k platform     everything, with only the tests matching "platform"
#
# Parameters:
#   --no-tests       skip the test suite
#   --no-api-docs    do not regenerate docs/api-reference.md and api/openapi.json
#   anything else    passed on to pytest, for example -k platform or -x
#
# What it does, in order:
#   1. Runs verify.local.sh from the project root, if you have one: your own extra checks (not committed)
#   2. Regenerates the API reference and openapi.json from the code (scripts/gen_docs.sh). A change that
#      is only the measured timings is thrown away; a real change is kept for you to commit.
#   3. Runs the full test suite (scripts/test.sh)
# It ends with VERIFY PASSED, or stops at the first step that fails.
source "$(dirname "$0")/_common.sh"
want_help "$@"
find_python

TESTS="yes"; API_DOCS="yes"; PYTEST_ARGS=()
while [ $# -gt 0 ]; do
  case "$1" in
    --no-tests) TESTS="no"; shift ;;
    --no-api-docs) API_DOCS="no"; shift ;;
    *) PYTEST_ARGS+=("$1"); shift ;;
  esac
done

step "1/3 Your local checks"
if [ -x verify.local.sh ]; then
  PY="${PY}" ./verify.local.sh || fail "verify.local.sh failed."
else
  echo "None (no verify.local.sh)."
fi

step "2/3 API reference and openapi.json"
if [ "${API_DOCS}" = "no" ]; then
  echo "Skipped (--no-api-docs)."
else
  BEFORE=$(mktemp -d)
  trap 'rm -rf "${BEFORE}"' EXIT
  cp docs/api-reference.md api/openapi.json "${BEFORE}/"
  scripts/gen_docs.sh >/dev/null || fail "scripts/gen_docs.sh failed. Run it on its own to see why."
  # The reference quotes timings measured while it is generated; they differ on every run.
  without_timings() { grep -v 'Measured on a laptop for this example' "$1" || true; }
  if [ "$(without_timings docs/api-reference.md)" = "$(without_timings "${BEFORE}/api-reference.md")" ]; then
    cp "${BEFORE}/api-reference.md" docs/api-reference.md
  else
    warn "docs/api-reference.md changed: the API changed. Review it and commit it with the code."
  fi
  if cmp -s api/openapi.json "${BEFORE}/openapi.json"; then
    ok "api/openapi.json matches the code"
  else
    warn "api/openapi.json changed: the API changed. Review it and commit it with the code."
  fi
fi

step "3/3 Tests"
if [ "${TESTS}" = "no" ]; then
  echo "Skipped (--no-tests)."
else
  scripts/test.sh -q ${PYTEST_ARGS[@]+"${PYTEST_ARGS[@]}"} || fail "Tests failed."
fi

echo
if [ -t 1 ]; then printf '\033[1;32mVERIFY PASSED\033[0m\n'; else echo "VERIFY PASSED"; fi
