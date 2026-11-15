#!/usr/bin/env bash
# test.sh: run the automated tests. Needs no AWS account and no Docker.
#
#   scripts/test.sh                 all tests
#   scripts/test.sh -k platform     only tests whose name contains "platform"
#
# Parameters: anything you add is passed to pytest.
#
# The tests use the small Andorra region; it is built first if it is not there (about 10 seconds).
source "$(dirname "$0")/_common.sh"
case "${1:-}" in -h|--help) usage; exit 0 ;; esac
find_python

if [ ! -f data/ad/tiles.tar ]; then
  step "Building the test region (Andorra)"
  scripts/build.sh ad
fi
exec "${PY}" -m pytest "$@"
