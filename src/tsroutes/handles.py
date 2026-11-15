"""Opaque handles.

A location handle is self-contained: it carries the coordinates and a truncated HMAC, so no
storage is needed and a caller (or a language model) cannot make one up. A route handle is an
HMAC of the canonical request and the data version, so the same request always maps to the same
stored route.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import struct

from .errors import ApiError

LOCATION_RE = re.compile(r"^loc_([a-z0-9]{2,8})_([a-z2-7]{21})$")
ROUTE_RE = re.compile(r"^rt_([a-z0-9]{2,8})_([a-z2-7]{20})$")
LOCATION_PATTERN = LOCATION_RE.pattern
ROUTE_PATTERN = ROUTE_RE.pattern


def _b32(data: bytes) -> str:
    return base64.b32encode(data).decode().rstrip("=").lower()


def _unb32(text: str) -> bytes:
    return base64.b32decode(text.upper() + "=" * (-len(text) % 8))


def _mac(secret: str, region: str, payload: bytes) -> bytes:
    return hmac.new(secret.encode(), region.encode() + b"|" + payload, hashlib.sha256).digest()


def make_location_id(region: str, lat: float, lon: float, secret: str) -> str:
    payload = struct.pack(">ii", round(lat * 1e6), round(lon * 1e6))
    return f"loc_{region}_{_b32(payload + _mac(secret, region, payload)[:5])}"


def parse_location_id(handle: str, secret: str) -> tuple[str, float, float]:
    match = LOCATION_RE.match(handle or "")
    if not match:
        raise ApiError("UNKNOWN_HANDLE", "Malformed location_id.", {"location_id": handle})
    region, body = match.groups()
    try:
        raw = _unb32(body)
    except Exception:
        raise ApiError("UNKNOWN_HANDLE", "Malformed location_id.", {"location_id": handle}) from None
    payload, tag = raw[:8], raw[8:]
    if not hmac.compare_digest(tag, _mac(secret, region, payload)[:5]):
        raise ApiError("UNKNOWN_HANDLE", "This location_id was not issued by this API.", {"location_id": handle})
    lat_e6, lon_e6 = struct.unpack(">ii", payload)
    return region, lat_e6 / 1e6, lon_e6 / 1e6


def make_route_id(region: str, canonical_request: dict, data_version: dict, secret: str) -> str:
    payload = json.dumps([canonical_request, data_version], sort_keys=True, separators=(",", ":")).encode()
    return f"rt_{region}_{_b32(_mac(secret, region, payload)[:13])[:20]}"


def check_route_id(handle: str) -> str:
    """Validate the shape of a route handle and return its region."""
    match = ROUTE_RE.match(handle or "")
    if not match:
        raise ApiError("UNKNOWN_HANDLE", "Malformed route_id.", {"route_id": handle})
    return match.group(1)


def region_of(handle: str) -> str | None:
    match = LOCATION_RE.match(handle or "") or ROUTE_RE.match(handle or "")
    return match.group(1) if match else None
