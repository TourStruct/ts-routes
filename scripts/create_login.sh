#!/usr/bin/env bash
# create_login.sh: create the login of the admin console (username and password) in your AWS account.
# Run it once, before the first deploy, so that you choose the login yourself.
#
#   scripts/create_login.sh [--username NAME] [--ask] [--aws-region NAME]
#
#   scripts/create_login.sh                          username "admin", a random password, printed once
#   scripts/create_login.sh --username root --ask    choose the username and type the password yourself
#
# Parameters:
#   --username NAME      console username (default admin). 3 to 32 letters, digits, dots, dashes
#                        or underscores.
#   --ask                type the password yourself, twice, at least 12 characters. It is not shown
#                        while you type. Without --ask a strong random password is made and printed once.
#   --aws-region NAME    AWS Region you will deploy into (default: your AWS CLI default)
#
# Where it is kept: AWS Systems Manager Parameter Store, at /<prefix>/console-login, encrypted
# (a SecureString). The username is stored with a salted hash of the password, never the password
# itself, so nobody can read the password back, not even you. Write it down when you create it.
#
# This is the login of this project's admin console. It has nothing to do with the root user of
# your AWS account. If a login already exists it is left as it is; to change the password use
# scripts/reset_password.sh. If you skip this script, the first deploy creates the login "admin"
# with a random password and prints it.
# Needs: scripts/setup.sh and scripts/configure.sh to have been run, and a working AWS login.
source "$(dirname "$0")/_common.sh"
want_help "$@"

ARGS=(); AWS_REGION_OPT=""
while [ $# -gt 0 ]; do
  case "$1" in
    --username) [ $# -ge 2 ] || fail "$1 needs a value."; ARGS+=("$1" "$2"); shift 2 ;;
    --ask) ARGS+=("$1"); shift ;;
    --aws-region) [ $# -ge 2 ] || fail "$1 needs a value."; AWS_REGION_OPT="$2"; shift 2 ;;
    *) fail "Unknown option: $1   (see scripts/create_login.sh --help)" ;;
  esac
done
find_python
python_has boto3 || fail "Python packages are missing. Run: scripts/setup.sh"
load_project
aws_env "${AWS_REGION_OPT}"
echo "AWS account ${ACCOUNT}, Region ${AWS_REGION_NAME}, parameter /${SLUG}/console-login"
"${PY}" scripts/console_login.py ${ARGS[@]+"${ARGS[@]}"}

cat <<MSG

Next:  scripts/deploy_all.sh <region-id>     the admin console will use this login
MSG
