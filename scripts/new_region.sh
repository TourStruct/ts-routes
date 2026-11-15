#!/usr/bin/env bash
# new_region.sh: create the settings file of a new country, config/regions/<region-id>.json.
# This is the first step of adding a country. Nothing is downloaded, built or deployed.
#
#   scripts/new_region.sh <region-id> --country NAME --timezone ZONE --currency CODE [options]
#   scripts/new_region.sh <region-id>              asks you each question
#   scripts/new_region.sh --search TEXT            lists the map downloads whose name contains TEXT
#
#   scripts/new_region.sh nz --country "New Zealand" --timezone Pacific/Auckland --currency NZD
#
# Parameters:
#   <region-id>        required. Your short name for the region: 2 to 8 lowercase letters or digits (nz).
#   --country NAME     the country or area. Its map file is looked up on download.geofabrik.de.
#                      Give the name ("New Zealand") or the id that --search shows (us/texas).
#   --pbf-url URL      instead of --country: the address of any .osm.pbf map file
#   --timezone ZONE    required. The main timezone, for example Pacific/Auckland.
#   --currency CODE    required. Three-letter currency code, for example NZD.
#   --name TEXT        name shown by the API (default: the name of the download)
#   --countries CODES  two-letter country codes, comma-separated (default: from the download)
#   --no-elevation     leave out hill data: a faster first build for a large country
#   --force            replace the file if it already exists
#   --search TEXT      only list matching downloads; creates nothing
#
# Next: scripts/run_local.sh <region-id> to try it on this computer, then
# scripts/add_region.sh <region-id> to put it on AWS.
# Needs: scripts/setup.sh to have been run, and an internet connection for --country and --search.
source "$(dirname "$0")/_common.sh"
want_help "$@"
[ $# -ge 1 ] || { usage; exit 1; }
find_python
exec "${PY}" scripts/new_region.py "$@"
