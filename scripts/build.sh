#!/usr/bin/env bash
# build.sh: build the map data of one region on this computer. Costs nothing.
#
#   scripts/build.sh <region-id> [--fresh]
#
# Parameters:
#   <region-id>   required. The name of a file in config/regions/, without .json.
#                 Included: ad (Andorra), ie (Ireland and Northern Ireland), au (Australia).
#                 For another country, create the file with scripts/new_region.sh.
#   --fresh       download the map file again instead of reusing the one already here.
#                 Use it to pick up recent OpenStreetMap changes.
#
# What it does: downloads the OpenStreetMap file, builds the road network (tiles.tar) and the
# place index (places.sqlite), and writes them to data/<region-id>/.
# Needs: scripts/setup.sh to have been run. No AWS account.
source "$(dirname "$0")/_common.sh"
want_help "$@"
find_python

REGION=""; FRESH="no"
while [ $# -gt 0 ]; do
  case "$1" in
    --fresh) FRESH="yes"; shift ;;
    -*) fail "Unknown option: $1   (see scripts/build.sh --help)" ;;
    *) [ -z "${REGION}" ] || fail "Give one region at a time."; REGION="$1"; shift ;;
  esac
done
[ -n "${REGION}" ] || { usage; exit 1; }
[ -f "config/regions/${REGION}.json" ] || fail "config/regions/${REGION}.json does not exist. Available: $(ls config/regions | sed 's/\.json//' | tr '\n' ' ')  For a new country: scripts/new_region.sh ${REGION} --country NAME --timezone ZONE --currency CODE"

if [ "${FRESH}" = "yes" ]; then
  rm -f "data/${REGION}/${REGION}.osm.pbf"
  echo "Removed the old map file; a new one will be downloaded."
fi
"${PY}" scripts/build_region.py "${REGION}"
