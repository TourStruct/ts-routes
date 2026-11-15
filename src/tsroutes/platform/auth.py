"""Console sign-in.

The login record lives in AWS Systems Manager Parameter Store as an encrypted SecureString.
It holds a username, a salted scrypt hash of the password (never the password itself) and a
secret used to sign session tokens. Changing the password also changes that secret, which
signs everybody out.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time

SESSION_SECONDS = 8 * 3600
SCRYPT = {"n": 2**14, "r": 8, "p": 1}


def _hash(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, dklen=32, **SCRYPT)


def new_login_record(username: str, password: str) -> dict:
    salt = secrets.token_bytes(16)
    return {
        "username": username,
        "salt": salt.hex(),
        "password_scrypt": _hash(password, salt).hex(),
        "session_secret": secrets.token_hex(32),
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }


def generate_password() -> str:
    return secrets.token_urlsafe(18)


def verify_password(record: dict, username: str, password: str) -> bool:
    expected = bytes.fromhex(record["password_scrypt"])
    actual = _hash(password, bytes.fromhex(record["salt"]))
    # Both comparisons always run, so timing does not reveal which one failed.
    user_ok = hmac.compare_digest(username.encode(), record["username"].encode())
    return hmac.compare_digest(actual, expected) and user_ok


def _sign(record: dict, payload: str) -> str:
    digest = hmac.new(bytes.fromhex(record["session_secret"]), payload.encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")


def issue_token(record: dict, now: float | None = None) -> tuple[str, int]:
    expires = int((now if now is not None else time.time()) + SESSION_SECONDS)
    payload = f"v1.{expires}"
    return f"{payload}.{_sign(record, payload)}", expires


def check_token(record: dict, token: str, now: float | None = None) -> bool:
    try:
        version, expires, signature = token.split(".")
        payload = f"{version}.{int(expires)}"
    except ValueError:
        return False
    if version != "v1" or not hmac.compare_digest(signature, _sign(record, payload)):
        return False
    return int(expires) > (now if now is not None else time.time())


class StaticLogin:
    """Login record held in memory: local development and tests."""

    def __init__(self, record: dict):
        self._record = record

    def load(self) -> dict:
        return self._record


class SsmLogin:
    """Login record read from Parameter Store, cached for a few minutes."""

    def __init__(self, parameter_name: str, client=None, cache_seconds: int = 300):
        self._name = parameter_name
        self._client = client
        self._cache_seconds = cache_seconds
        self._cached: tuple[float, dict] | None = None

    def load(self) -> dict:
        if self._cached and self._cached[0] > time.time():
            return self._cached[1]
        if self._client is None:
            import boto3

            self._client = boto3.client("ssm")
        value = self._client.get_parameter(Name=self._name, WithDecryption=True)["Parameter"]["Value"]
        record = json.loads(value)
        self._cached = (time.time() + self._cache_seconds, record)
        return record
