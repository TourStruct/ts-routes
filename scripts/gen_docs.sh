#!/usr/bin/env bash
# gen_docs.sh: rebuild the API documentation from the code. For people who change the API.
#
#   scripts/gen_docs.sh
#
# Parameters:
#   none
#
# What it writes:
#   docs/api-reference.md   every endpoint with real requests and responses, made by calling the
#                           API on the small Andorra region
#   api/openapi.json        the machine-readable description of the API
#
# Run it after changing an endpoint, so the documents cannot drift from the code.
# Needs: scripts/setup.sh to have been run. No AWS account. Andorra is built first if needed.
source "$(dirname "$0")/_common.sh"
want_help "$@"
[ $# -eq 0 ] || fail "Unknown option: $1   (see scripts/gen_docs.sh --help)"
find_python

if [ ! -f data/ad/tiles.tar ]; then
  step "Building the test region (Andorra)"
  scripts/build.sh ad
fi
step "Writing docs/api-reference.md"
"${PY}" scripts/gen_api_reference.py
step "Writing api/openapi.json"
"${PY}" scripts/gen_openapi.py
