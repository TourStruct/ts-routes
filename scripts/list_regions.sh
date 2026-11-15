#!/usr/bin/env bash
# list_regions.sh: list every region with its state: has a settings file, is built, is deployed.
# Changes nothing.
#
#   scripts/list_regions.sh [--local] [--aws-region NAME]
#
# Parameters:
#   --local              do not look in AWS; show only what is on this computer
#   --aws-region NAME    AWS Region to look in (default: your AWS CLI default)
#
# The map date is the date of the OpenStreetMap data in the build on this computer. It is also
# what runs on AWS when the region was deployed after that build.
source "$(dirname "$0")/_common.sh"
want_help "$@"

LOCAL="no"; AWS_REGION_OPT=""
while [ $# -gt 0 ]; do
  case "$1" in
    --local) LOCAL="yes"; shift ;;
    --aws-region) [ $# -ge 2 ] || fail "$1 needs a value."; AWS_REGION_OPT="$2"; shift 2 ;;
    *) fail "Unknown option: $1   (see scripts/list_regions.sh --help)" ;;
  esac
done
find_python
load_project

DEPLOYED="unknown"
if [ "${LOCAL}" = "no" ]; then
  aws_env "${AWS_REGION_OPT}"
  DEPLOYED=$(deployed_regions | tr '\n' ' ')
  echo "${PROJECT_NAME}: prefix ${SLUG}, AWS account ${ACCOUNT}, Region ${AWS_REGION_NAME}"
  echo
fi

"${PY}" - "${DEPLOYED}" <<'PYTHON'
import json, sys
from pathlib import Path

deployed = None if sys.argv[1] == "unknown" else set(sys.argv[1].split())
configs = {path.stem: path for path in sorted(Path("config/regions").glob("*.json"))}
rows = []
for region in sorted(set(configs) | (deployed or set())):
    name = "(no settings file on this computer)"
    if region in configs:
        try:
            name = json.loads(configs[region].read_text()).get("name", "")
        except ValueError:
            name = "(settings file cannot be read)"
    built, map_date, size = "no", "-", "-"
    manifest = Path("data") / region / "manifest.json"
    if manifest.exists() and (Path("data") / region / "tiles.tar").exists():
        built = "yes"
        try:
            data = json.loads(manifest.read_text())
            map_date = data.get("data_version", {}).get("osm", "-")
            sizes = data.get("sizes_mb", {})
            size = f"{sizes.get('tiles_tar', 0) + sizes.get('places_sqlite', 0):,.0f} MB"
        except ValueError:
            pass
    state = "?" if deployed is None else ("yes" if region in deployed else "no")
    rows.append((region, name, built, map_date, size, state))

print(f"{'id':<9} {'name':<36} {'built':<6} {'map date':<11} {'size':<10} deployed")
for row in rows:
    print(f"{row[0]:<9} {row[1][:36]:<36} {row[2]:<6} {row[3]:<11} {row[4]:<10} {row[5]}")
if not rows:
    print("(no regions)")
PYTHON

cat <<MSG

New country:        scripts/new_region.sh <region-id> --country NAME --timezone ZONE --currency CODE
Build one:          scripts/build.sh <region-id>
Put one on AWS:     scripts/add_region.sh <region-id>
Take one off AWS:   scripts/remove_region.sh <region-id>
MSG
