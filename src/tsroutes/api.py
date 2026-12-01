"""HTTP surface: routing table, validation, envelope, compact view."""

from __future__ import annotations

import json
import logging
import re
import time
import uuid

from pydantic import ValidationError

from . import models
from .errors import ApiError
from .http import decode_body
from .service import App

log = logging.getLogger("tsroutes")
ATTRIBUTION = "Map data (c) OpenStreetMap contributors, ODbL"

# (method, path template, operation, request model, summary)
ROUTES = [
    ("GET", "/v1/coverage", "get_coverage", None, "Regions, modes, features and data versions this deployment serves."),
    ("POST", "/v1/locations/resolve", "resolve_location", models.ResolveLocationRequest, "Turn a place name, address or point into location handles."),
    ("POST", "/v1/journeys/plan", "plan_journey", models.PlanJourneyRequest, "Ranked, costed door-to-door options across every available mode."),
    ("POST", "/v1/transport-options", "get_transport_options", models.TransportOptionsRequest, "Unranked best candidate per available mode."),
    ("POST", "/v1/routes", "get_route", models.GetRouteRequest, "Single-mode street route: walk, bicycle, car or taxi."),
    ("POST", "/v1/routes/multimodal", "get_multi_modal_route", models.MultiModalRequest, "Public-transport itineraries from the configured transit provider."),
    ("POST", "/v1/routes/optimize", "optimize_route_for_preferences", models.OptimizeRouteRequest, "Re-query the engine with parameters derived from preferences."),
    ("POST", "/v1/routes/rank", "rank_routes", models.RankRoutesRequest, "Order existing routes by generalized cost under a preference profile."),
    ("POST", "/v1/routes/validate", "validate_route", models.ValidateRouteRequest, "Check that a stored route is still current and meets constraints."),
    ("GET", "/v1/routes/{route_id}", "get_route_details", models.RouteDetailsRequest, "Legs, maneuvers, stops and geometry of one route."),
    ("POST", "/v1/costs/estimate", "estimate_trip_cost", models.EstimateCostRequest, "Cost existing routes and total them."),
    ("POST", "/v1/places/nearby", "get_nearby_places", models.NearbyPlacesRequest, "OpenStreetMap places near a point or along a route."),
    ("POST", "/v1/elevation/profile", "get_elevation_profile", models.ElevationProfileRequest, "Ascent, descent and steep sections of a route."),
    ("POST", "/v1/weather/route", "get_weather_along_route", models.WeatherRequest, "Forecast at the times and places of existing routes."),
    ("POST", "/v1/matrix", "get_travel_matrix", models.MatrixRequest, "Many-to-many street travel times and distances."),
]
_COMPILED = [(method, re.compile("^" + re.sub(r"\{(\w+)\}", r"(?P<\1>[^/]+)", template) + "$"), operation, model) for method, template, operation, model, _ in ROUTES]

RESPONSE_CACHE_SIZE = 256
_COMPACT_DROP = {"meta", "lat", "lon", "geometry", "osm_id", "expires_at", "coefficients", "bbox"}
_TIMESTAMP = re.compile(r"^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2}):\d{2}[+-]\d{2}:\d{2}$")


def compact(value, key: str | None = None):
    """Compact view for token-limited callers: display-ready units, no coordinates, no nulls."""
    if isinstance(value, dict):
        out = {}
        for name, item in value.items():
            if name in _COMPACT_DROP or item is None or item == [] or item == {}:
                continue
            new_name, new_item = name, compact(item, name)
            if isinstance(item, (int, float)) and not isinstance(item, bool):
                if name.endswith("_s"):
                    new_name, new_item = name[:-2] + "_min", round(item / 60)
                elif name.endswith("_m") and ("distance" in name or name == "along_m") and abs(item) >= 1000:
                    new_name, new_item = name[:-2] + "_km", round(item / 1000, 1)
            elif isinstance(item, str) and name.endswith("_at"):
                match = _TIMESTAMP.match(item)
                if match:
                    new_item = f"{match.group(1)} {match.group(2)}"
            elif name == "durations_s":
                new_name, new_item = "durations_min", [[None if cell is None else round(cell / 60) for cell in row] for row in item]
            out[new_name] = new_item
        return out
    if isinstance(value, list):
        return [compact(item, key) for item in value]
    return value


class _Served(Exception):
    """Raised internally when the answer came from the in-memory cache."""


def _validation_fields(exc: ValidationError) -> list[dict]:
    return [{"field": ".".join(str(part) for part in error["loc"]) or "(body)", "problem": error["msg"]} for error in exc.errors()]


def handle(app: App, method: str, path: str, query: dict | None, body: str | None, request_id: str | None = None, is_base64: bool = False) -> tuple[int, dict]:
    request_id = request_id or str(uuid.uuid4())
    query = query or {}
    started = time.perf_counter()
    app.engine.engine_ms = 0.0
    app.store.reads = app.store.writes = 0
    meta = {"request_id": request_id, "region": app.settings.region_id, "data_version": app.settings.data_version, "attribution": ATTRIBUTION}
    operation = None
    cache_state = "off"
    cache_key = None
    if app.settings.response_cache:
        # Identical requests in the same clock minute get the same answer, so "depart now" never goes stale.
        cache_key = (method, path, tuple(sorted(query.items())), body or "", int(app.now().timestamp() // 60))
        cached = app.response_cache.get(cache_key)
        cache_state = "hit" if cached else "miss"
    else:
        cached = None
    try:
        if cached:
            operation, status, stored = cached
            app.response_cache.move_to_end(cache_key)
            response = dict(stored)
            raise _Served()
        index = path.find("/v1/")
        path = path[index:] if index > 0 else path
        match = operation = model = None
        for route_method, pattern, route_operation, route_model in _COMPILED:
            match = pattern.match(path.rstrip("/") or "/")
            if match and route_method == method:
                operation, model = route_operation, route_model
                break
            match = None
        if operation is None:
            raise ApiError("NOT_FOUND", f"No endpoint for {method} {path}.")

        if method == "GET":
            payload: dict = dict(match.groupdict())
            if query.get("include"):
                payload["include"] = [item for item in query["include"].split(",") if item]
        else:
            body = decode_body(body, is_base64)
            try:
                payload = json.loads(body) if body else {}
            except json.JSONDecodeError as exc:
                raise ApiError("INVALID_INPUT", "The request body is not valid JSON.", {"fields": [{"field": "(body)", "problem": str(exc)}]}) from None
            if not isinstance(payload, dict):
                raise ApiError("INVALID_INPUT", "The request body must be a JSON object.", {"fields": [{"field": "(body)", "problem": "not an object"}]})
        if model is not None:
            try:
                payload = model.model_validate(payload).model_dump()
            except ValidationError as exc:
                raise ApiError("INVALID_INPUT", "The request failed validation.", {"fields": _validation_fields(exc)}) from None

        result = getattr(app, operation)(payload)
        response = {"ok": True, **result, "warnings": result.get("warnings", [])}
        status = 200
        if cache_key is not None:
            app.response_cache[cache_key] = (operation, status, dict(response))
            while len(app.response_cache) > RESPONSE_CACHE_SIZE:
                app.response_cache.popitem(last=False)
    except _Served:
        pass
    except ApiError as exc:
        response, status = exc.to_body(), exc.status
    except Exception:
        log.exception("unhandled error, request_id=%s", request_id)
        error = ApiError("INTERNAL_ERROR", "Unexpected error.")
        response, status = error.to_body(), error.status
    meta["engine_ms"] = round(app.engine.engine_ms, 1)
    meta["cache"] = cache_state
    app.last_metrics = {
        "op": operation or "unknown",
        "region": app.settings.region_id,
        "status": status,
        "cache": cache_state,
        "engine_ms": round(app.engine.engine_ms, 1),
        "ddb_reads": app.store.reads,
        "ddb_writes": app.store.writes,
        "duration_ms": round((time.perf_counter() - started) * 1000, 1),
    }
    if query.get("view") == "compact":
        return status, compact(response)
    response["meta"] = meta
    return status, response
