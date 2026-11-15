#!/usr/bin/env bash
# reset_password.sh: set a new password for the admin console.
#
#   scripts/reset_password.sh [--username NAME] [--ask] [--aws-region NAME]
#
# Parameters:
#   --username NAME      console username (default admin)
#   --ask                type the new password yourself instead of getting a random one
#   --aws-region NAME    AWS Region of the deployment (default: your AWS CLI default)
#
# What it does: writes a new salted password hash to Parameter Store at /<prefix>/console-login
# and prints the new password once. Everyone who was signed in is signed out.
# The new password works within 5 minutes. To create the very first login, see scripts/create_login.sh.
source "$(dirname "$0")/_common.sh"
want_help "$@"
find_python
exec "${PY}" scripts/console_login.py --reset "$@"
