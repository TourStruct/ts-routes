#!/usr/bin/env bash
# configure.sh: give the project your own name. Run it before the first deploy.
#
#   scripts/configure.sh                                              asks you each question
#   scripts/configure.sh --name "Acme Routes" --slug acmeroutes --no-domain
#   scripts/configure.sh --name "Acme Routes" --slug acmeroutes --domain example.com --subdomain routes
#
# Parameters (all optional; anything you leave out is asked for, or kept as it is):
#   --name TEXT        project name, shown in the admin console
#   --slug TEXT        prefix for every AWS resource: 3 to 16 lowercase letters or digits,
#                      starting with a letter. Do not change it after deploying.
#   --domain NAME      your own domain, for example example.com. Its DNS zone must be in
#                      Route 53 in the same AWS account for the address to be set up for you.
#   --subdomain NAME   the API is then served at https://<subdomain>.<domain>
#   --no-domain        use the address AWS assigns
#
# What it changes: only "name", "slug", "domain" and "subdomain" in config/project.json.
# Plans and prices in that file are left alone.
source "$(dirname "$0")/_common.sh"
want_help "$@"
find_python
load_project

NEW_NAME=""; NEW_SLUG=""; NEW_DOMAIN="${DOMAIN}"; NEW_SUBDOMAIN="${SUBDOMAIN}"; ASK="yes"
while [ $# -gt 0 ]; do
  ASK="no"
  case "$1" in
    --name) NEW_NAME="$2"; shift 2 ;;
    --slug) NEW_SLUG="$2"; shift 2 ;;
    --domain) NEW_DOMAIN="$2"; shift 2 ;;
    --subdomain) NEW_SUBDOMAIN="$2"; shift 2 ;;
    --no-domain) NEW_DOMAIN=""; NEW_SUBDOMAIN=""; shift ;;
    *) fail "Unknown option: $1   (see scripts/configure.sh --help)" ;;
  esac
done

if [ "${ASK}" = "yes" ]; then
  echo "Press Enter to keep the value shown in brackets."
  read -r -p "Project name [${PROJECT_NAME}]: " NEW_NAME
  read -r -p "Prefix for AWS resources, lowercase letters and digits [${SLUG}]: " NEW_SLUG
  read -r -p "Your own domain, or 'none' [${DOMAIN:-none}]: " ANSWER
  case "${ANSWER}" in
    "") ;;
    none|NONE|-) NEW_DOMAIN=""; NEW_SUBDOMAIN="" ;;
    *) NEW_DOMAIN="${ANSWER}" ;;
  esac
  if [ -n "${NEW_DOMAIN}" ]; then
    read -r -p "Subdomain for the API [${SUBDOMAIN:-routes}]: " ANSWER
    NEW_SUBDOMAIN="${ANSWER:-${SUBDOMAIN:-routes}}"
  fi
fi
[ -n "${NEW_NAME}" ] || NEW_NAME="${PROJECT_NAME}"
[ -n "${NEW_SLUG}" ] || NEW_SLUG="${SLUG}"
if [ -n "${NEW_DOMAIN}" ] && [ -z "${NEW_SUBDOMAIN}" ]; then NEW_SUBDOMAIN="routes"; fi

cp config/project.json config/project.json.bak
if ! RESULT=$("${PY}" - "${NEW_NAME}" "${NEW_SLUG}" "${NEW_DOMAIN}" "${NEW_SUBDOMAIN}" <<'PY' 2>&1
import json, sys
from pathlib import Path
sys.path.insert(0, "src")
from tsroutes.platform.project import load_project
path = Path("config/project.json")
data = json.loads(path.read_text())
data["name"], data["slug"], data["domain"], data["subdomain"] = sys.argv[1], sys.argv[2], sys.argv[3].lower(), sys.argv[4].lower()
path.write_text(json.dumps(data, indent=2) + "\n")
project = load_project(Path("."))
print(f"name:      {project.name}")
print(f"prefix:    {project.slug}   (stacks {project.slug}-<region> and {project.slug}-platform, login at {project.login_parameter})")
print(f"address:   {'https://' + project.hostname if project.hostname else 'the address AWS assigns'}")
PY
); then
  mv config/project.json.bak config/project.json
  fail "$(printf '%s' "${RESULT}" | tail -1)   Nothing was changed."
fi
rm -f config/project.json.bak

step "config/project.json updated"
echo "${RESULT}"
if [ "${NEW_SLUG}" != "${SLUG}" ]; then
  warn "The prefix changed from '${SLUG}' to '${NEW_SLUG}'. Anything already deployed under '${SLUG}' is not renamed; remove it first with scripts/destroy_all.sh (run before changing the prefix)."
fi
