"""Small HTTP helpers: decoding API Gateway bodies, and JSON over HTTP for the optional external providers (transit, weather)."""

from __future__ import annotations

import base64
import json
import socket
import urllib.error
import urllib.parse
import urllib.request

from . import __version__
from .errors import ApiError


def decode_body(body: str | None, is_base64: bool) -> str | None:
    """Request body as text. API Gateway base64-encodes some bodies; bad encoding is the caller's fault."""
    if not body or not is_base64:
        return body
    try:
        return base64.b64decode(body).decode("utf-8")
    except ValueError:
        raise ApiError("INVALID_INPUT", "The request body is not valid base64-encoded UTF-8.", {"fields": [{"field": "(body)", "problem": "bad encoding"}]}) from None


def get_json(url: str, params: dict, timeout_s: float, contact: str = "") -> dict:
    query = urllib.parse.urlencode({key: value for key, value in params.items() if value is not None})
    agent = f"tourstruct-routes/{__version__}" + (f" ({contact})" if contact else "")
    request = urllib.request.Request(f"{url}?{query}", headers={"User-Agent": agent, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout_s) as response:
            return json.loads(response.read())
    except urllib.error.HTTPError as exc:
        if exc.code in (429, 500, 502, 503, 504):
            raise ApiError("UPSTREAM_UNAVAILABLE", f"The provider answered HTTP {exc.code}.", {"provider": urllib.parse.urlsplit(url).netloc}) from None
        raise ApiError("NO_ROUTE_FOUND", f"The provider rejected the request (HTTP {exc.code}).", {"provider": urllib.parse.urlsplit(url).netloc}) from None
    except (TimeoutError, socket.timeout):
        raise ApiError("UPSTREAM_TIMEOUT", "The provider did not answer in time.", {"provider": urllib.parse.urlsplit(url).netloc}) from None
    except (urllib.error.URLError, ValueError) as exc:
        raise ApiError("UPSTREAM_UNAVAILABLE", "The provider could not be reached.", {"provider": urllib.parse.urlsplit(url).netloc, "reason": str(exc)[:120]}) from None
