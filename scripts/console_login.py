#!/usr/bin/env python3
"""Create or reset the admin console login.

The login is stored in AWS Systems Manager Parameter Store as an encrypted SecureString, under
/<prefix>/console-login. Only a salted hash of the password is stored; the password itself is
printed once, here, and never again.

    python scripts/console_login.py                 create the login if there is none yet
    python scripts/console_login.py --username root --ask    choose the username and type the password
    python scripts/console_login.py --reset         set a new random password (signs everyone out)
    python scripts/console_login.py --reset --username alice
    python scripts/console_login.py --reset --ask   type the new password yourself
"""

from __future__ import annotations

import argparse
import getpass
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsroutes.platform import auth  # noqa: E402
from tsroutes.platform.project import load_project  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--reset", action="store_true", help="replace an existing login")
    parser.add_argument("--username", default="admin")
    parser.add_argument("--ask", action="store_true", help="prompt for the password instead of generating one")
    parser.add_argument("--aws-region")
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{2,31}", args.username):
        print("ERROR: the username must be 3 to 32 letters, digits, dots, dashes or underscores, starting with a letter or digit.", file=sys.stderr)
        return 1

    import boto3

    project = load_project(ROOT)
    ssm = boto3.client("ssm", region_name=args.aws_region) if args.aws_region else boto3.client("ssm")
    name = project.login_parameter
    try:
        ssm.get_parameter(Name=name)
        exists = True
    except ssm.exceptions.ParameterNotFound:
        exists = False
    if exists and not args.reset:
        print(f"Console login already exists in Parameter Store ({name}). It was left as it is.")
        print("To set a new password: scripts/reset_password.sh")
        return 0

    if args.ask:
        password = getpass.getpass("Console password (at least 12 characters; it is not shown while you type): ")
        if len(password) < 12 or password != getpass.getpass("Again: "):
            print("ERROR: passwords differ or are shorter than 12 characters.", file=sys.stderr)
            return 1
    else:
        password = auth.generate_password()
    record = auth.new_login_record(args.username, password)
    ssm.put_parameter(Name=name, Value=json.dumps(record), Type="SecureString", Overwrite=True, Description=f"{project.name}: admin console login (salted password hash and session secret)")

    print(f"Console login {'reset' if exists else 'created'} in Parameter Store: {name}")
    print(f"  Username: {args.username}")
    if not args.ask:
        print(f"  Password: {password}")
        print("  Save the password now. It is not stored anywhere and cannot be shown again.")
    if exists:
        print("  Everyone who was signed in has been signed out. The new password works within 5 minutes.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
