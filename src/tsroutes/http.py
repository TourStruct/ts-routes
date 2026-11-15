"""One small JSON-over-HTTP helper for the optional external providers (transit, weather)."""

from __future__ import annotations

import json
import socket
import urllib.error
import urllib.parse
import urllib.request

from . import __version__
from .errors import ApiError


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
