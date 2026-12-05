"""Valhalla adapter. The routing engine runs inside the Lambda process through its Python
bindings and memory-maps the tile archive, so there is no routing server to pay for.

Nothing in this module computes a path, distance or duration itself; it translates requests
and normalises what Valhalla returns.
"""

from __future__ import annotations

import time
from pathlib import Path

from .errors import ApiError
from .geo import decode_polyline6, haversine_m

COSTING = {"walk": "pedestrian", "bicycle": "bicycle", "car": "auto", "taxi": "taxi"}
WALKING_SPEED_KMH = {"slow": 3.6, "normal": 5.1, "fast": 6.2}
HILLS = {"low": 0.1, "medium": 0.5, "high": 0.9}
BICYCLE_TYPE = {"road": "Road", "hybrid": "Hybrid", "cross": "Cross", "mountain": "Mountain"}
MAX_STEP_PENALTY_S = 43200
UNPAVED_SURFACES = {"compacted", "dirt", "gravel", "path", "impassable"}
STEPS_MANEUVER = 40


def build_costing(mode: str, options: dict) -> tuple[str, dict]:
    """Translate API route options into Valhalla costing options for one mode."""
    costing = COSTING[mode]
    avoid = set(options.get("avoid") or ())
    opts: dict = {}
    if "tolls" in avoid and mode in ("car", "taxi"):
        opts["exclude_tolls"] = True
    if "ferries" in avoid:
        opts["exclude_ferries"] = True
        opts["use_ferry"] = 0.0
    if mode in ("car", "taxi"):
        if "motorways" in avoid:
            opts["exclude_highways"] = True
        if "unpaved" in avoid:
            opts["exclude_unpaved"] = True
        if options.get("quiet_roads"):
            opts["use_highways"] = 0.1
    elif mode == "bicycle":
        if options.get("bicycle_type"):
            opts["bicycle_type"] = BICYCLE_TYPE[options["bicycle_type"]]
        if options.get("hill_tolerance"):
            opts["use_hills"] = HILLS[options["hill_tolerance"]]
        if "unpaved" in avoid:
            opts["avoid_bad_surfaces"] = 1.0
        if options.get("quiet_roads"):
            opts["use_roads"] = 0.1
    elif mode == "walk":
        if options.get("wheelchair"):
            opts["type"] = "wheelchair"
        if options.get("walking_speed"):
            opts["walking_speed"] = WALKING_SPEED_KMH[options["walking_speed"]]
        if options.get("hill_tolerance"):
            opts["use_hills"] = HILLS[options["hill_tolerance"]]
        if "stairs" in avoid or options.get("wheelchair"):
            opts["step_penalty"] = MAX_STEP_PENALTY_S
        if options.get("quiet_roads"):
            opts["use_tracks"] = 0.8
            opts["walkway_factor"] = 0.8
    return costing, opts


def _map_error(exc: Exception) -> ApiError:
    message = str(exc)
    lowered = message.lower()
    if "no suitable edges" in lowered:
        return ApiError("NO_ROUTE_FOUND", "A location is not near any road or path usable by this mode.", {"engine_reason": "NO_EDGES_NEAR_LOCATION"})
    if "no path could be found" in lowered:
        return ApiError("NO_ROUTE_FOUND", "No route exists between the locations for this mode and these options.", {"engine_reason": "NO_PATH"})
    if "exceed" in lowered or "max distance" in lowered:
        return ApiError("LIMIT_EXCEEDED", "The request exceeds the routing engine's limits for this mode.", {"engine_reason": message[:200]})
    return ApiError("INTERNAL_ERROR", "The routing engine rejected the request.", {"engine_reason": message[:200]})


PRELOAD_CHUNK_BYTES = 16 * 1024 * 1024


class Engine:
    def __init__(self, tiles_tar: Path):
        self._tiles_tar = Path(tiles_tar)
        self._actor = None
        self.engine_ms = 0.0
        self._preload_offset = 0

    def preload(self, budget_s: float) -> dict:
        """Read the next part of the tile archive, for at most `budget_s` seconds.

        Valhalla memory-maps the archive, so a tile is read from the deployment image the first
        time a route touches it, which makes the first long route in a new copy slow. Reading the
        archive ahead of time puts it in the page cache that the memory map shares. Each call
        carries on where the last one stopped, so a few keep-warm pings load the whole archive.
        """
        if not self._tiles_tar.exists():
            return {"done": False, "read_mb": 0, "total_mb": 0}
        total = self._tiles_tar.stat().st_size
        started = time.perf_counter()
        read = 0
        if self._preload_offset < total and budget_s > 0:
            with open(self._tiles_tar, "rb", buffering=0) as handle:
                handle.seek(self._preload_offset)
                while self._preload_offset < total and time.perf_counter() - started < budget_s:
                    chunk = handle.read(PRELOAD_CHUNK_BYTES)
                    if not chunk:
                        break
                    self._preload_offset += len(chunk)
                    read += len(chunk)
        return {
            "done": self._preload_offset >= total,
            "read_mb": round(read / 1e6, 1),
            "loaded_mb": round(self._preload_offset / 1e6, 1),
            "total_mb": round(total / 1e6, 1),
            "seconds": round(time.perf_counter() - started, 2),
        }

    def _get_actor(self):
        if self._actor is None:
            from valhalla import Actor, get_config

            if not self._tiles_tar.exists():
                raise ApiError("UPSTREAM_UNAVAILABLE", "Routing tiles are missing from this deployment.")
            self._actor = Actor(get_config(tile_extract=str(self._tiles_tar), tile_dir=""))
        return self._actor

    def _call(self, action: str, request: dict) -> dict:
        actor = self._get_actor()
        started = time.perf_counter()
        try:
            return getattr(actor, action)(request)
        except ApiError:
            raise
        except Exception as exc:
            raise _map_error(exc) from None
        finally:
            self.engine_ms += (time.perf_counter() - started) * 1000

    def route_request(self, locations: list[tuple[float, float]], mode: str, options: dict, alternatives: int = 0, language: str | None = None) -> dict:
        """Build the Valhalla request. It is stored with the route so the route can be recomputed."""
        costing, costing_options = build_costing(mode, options)
        request: dict = {
            "locations": [{"lat": lat, "lon": lon} for lat, lon in locations],
            "costing": costing,
            "units": "kilometers",
        }
        if costing_options:
            request["costing_options"] = {costing: costing_options}
        if alternatives:
            request["alternates"] = alternatives
        if language:
            request["language"] = language
        return request

    def route(self, request: dict, elevation: bool = False) -> list[dict]:
        """Run a route request and return normalised routes (the main route first, then alternatives)."""
        if elevation:
            request = dict(request, elevation_interval=30)
        response = self._call("route", request)
        trips = [response["trip"]] + [alt["trip"] for alt in response.get("alternates", [])]
        requested = [(loc["lat"], loc["lon"]) for loc in request["locations"]]
        return [self._normalise(trip, requested) for trip in trips]

    @staticmethod
    def _normalise(trip: dict, requested: list[tuple[float, float]]) -> dict:
        summary = trip["summary"]
        legs = []
        for leg in trip["legs"]:
            maneuvers = [
                {
                    "instruction": m["instruction"],
                    "distance_m": round(m["length"] * 1000),
                    "duration_s": round(m["time"]),
                    "street_names": m.get("street_names", []),
                    "type": m["type"],
                    "toll": bool(m.get("toll", False)),
                    "ferry": bool(m.get("ferry", False)),
                }
                for m in leg["maneuvers"]
            ]
            item = {
                "distance_m": round(leg["summary"]["length"] * 1000),
                "duration_s": round(leg["summary"]["time"]),
                "shape": leg["shape"],
                "maneuvers": maneuvers,
            }
            if "elevation" in leg:
                item["elevation"] = leg["elevation"]
                item["elevation_interval_m"] = leg.get("elevation_interval", 30)
            legs.append(item)
        first = decode_polyline6(legs[0]["shape"])[0]
        last = decode_polyline6(legs[-1]["shape"])[-1]
        return {
            "distance_m": round(summary["length"] * 1000),
            "duration_s": round(summary["time"]),
            "attributes": {
                "has_toll": bool(summary.get("has_toll")),
                "has_ferry": bool(summary.get("has_ferry")),
                "has_motorway": bool(summary.get("has_highway")),
            },
            "legs": legs,
            "snap_m": [
                round(haversine_m(requested[0][0], requested[0][1], first[0], first[1])),
                round(haversine_m(requested[-1][0], requested[-1][1], last[0], last[1])),
            ],
        }

    def matrix(self, sources: list[tuple[float, float]], targets: list[tuple[float, float]], mode: str) -> tuple[list[list[int | None]], list[list[int | None]]]:
        response = self._call(
            "matrix",
            {
                "sources": [{"lat": lat, "lon": lon} for lat, lon in sources],
                "targets": [{"lat": lat, "lon": lon} for lat, lon in targets],
                "costing": COSTING[mode],
                "units": "kilometers",
            },
        )
        durations, distances = [], []
        for row in response["sources_to_targets"]:
            durations.append([None if cell.get("time") is None else round(cell["time"]) for cell in row])
            distances.append([None if cell.get("distance") is None else round(cell["distance"] * 1000) for cell in row])
        return durations, distances

    def surface_profile(self, shapes: list[str], mode: str) -> dict | None:
        """Metres of stairs and unpaved surface along a computed route, from Valhalla's edge attributes.

        Returns None when the engine cannot attribute the shape; callers must then report "unknown".
        """
        stairs_km = unpaved_km = 0.0
        try:
            for shape in shapes:
                response = self._call(
                    "trace_attributes",
                    {
                        "encoded_polyline": shape,
                        "costing": COSTING[mode],
                        "shape_match": "edge_walk",
                        "filters": {"attributes": ["edge.use", "edge.length", "edge.surface"], "action": "include"},
                    },
                )
                for edge in response.get("edges", []):
                    if edge.get("use") == "steps":
                        stairs_km += edge.get("length", 0.0)
                    if edge.get("surface") in UNPAVED_SURFACES:
                        unpaved_km += edge.get("length", 0.0)
        except ApiError:
            return None
        return {"stairs_m": round(stairs_km * 1000), "unpaved_m": round(unpaved_km * 1000)}
