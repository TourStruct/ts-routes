"""Small geometry helpers. All distances in metres, coordinates in WGS84 degrees."""

from __future__ import annotations

import datetime as dt
import math
from zoneinfo import ZoneInfo

EARTH_RADIUS_M = 6_371_008.8


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(math.sqrt(a))


def decode_polyline6(encoded: str) -> list[tuple[float, float]]:
    """Decode a precision-6 polyline into (lat, lon) pairs."""
    points: list[tuple[float, float]] = []
    index = lat = lon = 0
    length = len(encoded)
    while index < length:
        for is_lon in (False, True):
            shift = result = 0
            while True:
                byte = ord(encoded[index]) - 63
                index += 1
                result |= (byte & 0x1F) << shift
                shift += 5
                if byte < 0x20:
                    break
            delta = ~(result >> 1) if result & 1 else result >> 1
            if is_lon:
                lon += delta
            else:
                lat += delta
        points.append((lat / 1e6, lon / 1e6))
    return points


def bbox_contains(bbox: list[float], lat: float, lon: float) -> bool:
    return bbox[0] <= lon <= bbox[2] and bbox[1] <= lat <= bbox[3]


def cumulative_m(points: list[tuple[float, float]]) -> list[float]:
    total, out = 0.0, [0.0]
    for (lat1, lon1), (lat2, lon2) in zip(points, points[1:]):
        total += haversine_m(lat1, lon1, lat2, lon2)
        out.append(total)
    return out


def densify(points: list[tuple[float, float]], spacing_m: float) -> list[tuple[float, float, float]]:
    """Points along a line at most spacing_m apart, as (lat, lon, metres_from_start)."""
    if not points:
        return []
    out = [(points[0][0], points[0][1], 0.0)]
    travelled = 0.0
    for (lat1, lon1), (lat2, lon2) in zip(points, points[1:]):
        segment = haversine_m(lat1, lon1, lat2, lon2)
        steps = max(1, math.ceil(segment / spacing_m))
        for step in range(1, steps + 1):
            fraction = step / steps
            out.append((lat1 + (lat2 - lat1) * fraction, lon1 + (lon2 - lon1) * fraction, travelled + segment * fraction))
        travelled += segment
    return out


def timezone_at(lat: float, lon: float, default: str) -> str:
    try:
        import tzfpy

        return tzfpy.get_tz(lon, lat) or default
    except Exception:
        return default


def resolve_time(time_spec: dict | None, tz_name: str, now: dt.datetime | None = None) -> tuple[str, dt.datetime]:
    """Return (type, timezone-aware datetime) for a request time; depart now when omitted."""
    zone = ZoneInfo(tz_name)
    if not time_spec:
        current = (now or dt.datetime.now(dt.timezone.utc)).astimezone(zone)
        return "depart_at", current.replace(second=0, microsecond=0)
    naive = dt.datetime.strptime(time_spec["local_datetime"], "%Y-%m-%dT%H:%M")
    return time_spec["type"], naive.replace(tzinfo=zone)


def iso(moment: dt.datetime) -> str:
    return moment.isoformat(timespec="seconds")
