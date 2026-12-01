#!/usr/bin/env bash
# run.sh: one entry point for every activity. Each command runs the script of the same name in scripts/.
#
#   ./run.sh                      list the commands
#   ./run.sh <command> --help     explain one command and its parameters
#   ./run.sh <command> [args]     run it
#
# Example:  ./run.sh deploy-all ad --budget-email you@example.com
set -euo pipefail
cd "$(dirname "$0")"

COMMANDS="
First time
  setup            get this computer ready (Python environment and packages)
  check            check tools and the AWS login; changes nothing
  configure        give the project your own name, prefix and domain
  create-login     choose the admin console's username and password (kept in Parameter Store)

On this computer
  build            build the map data of a region
  run-local        run the API, client keys and admin console locally
  test             run the automated tests
  verify           the check before calling a change done: docs, API docs, all tests
  gen-docs         rebuild the API reference and openapi.json from the code

Deploy to your AWS account
  deploy-all       build, deploy the regions and the public side: everything in one go
  deploy           deploy one region's routing function (step 1 of 2)
  deploy-platform  deploy the public API, client keys and admin console (step 2 of 2)

Countries
  new-region       create the settings file of a new country (finds its map download for you)
  list-regions     list the regions: which have settings, are built, are deployed
  add-region       put one more country on AWS, next to the ones already there
  remove-region    take one country off AWS; the others keep running

Keep it up to date
  update-all       fresh maps and the current code for everything deployed
  update-map       fresh map for one region, several, or --all
  update-code      the current code and settings for everything deployed; no map download

Look after it
  status           show what is deployed and at which addresses
  smoke-test       call the deployed API and time the answers
  logs             read a function's logs
  invoke           call one region's function directly, without the public API
  reset-password   set a new admin console password
  destroy          delete one region or the public side
  destroy-all      remove the whole project from your AWS account
"

if [ $# -eq 0 ] || [ "$1" = "help" ] || [ "$1" = "-h" ] || [ "$1" = "--help" ]; then
  echo "Usage: ./run.sh <command> [arguments]     (./run.sh <command> --help for details)"
  echo "${COMMANDS}"
  echo "Documentation: docs/scripts.md"
  exit 0
fi

COMMAND="$1"; shift
SCRIPT="scripts/$(printf '%s' "${COMMAND}" | tr '-' '_').sh"
if [ ! -f "${SCRIPT}" ] || [ "${SCRIPT}" = "scripts/_common.sh" ]; then
  echo "Unknown command: ${COMMAND}" >&2
  echo "Run ./run.sh to see the list." >&2
  exit 1
fi
exec "${SCRIPT}" "$@"
