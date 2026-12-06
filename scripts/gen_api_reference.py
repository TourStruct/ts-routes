#!/usr/bin/env python3
"""Write docs/api-reference.md by calling the real API on the Andorra test region.

    python scripts/build_region.py ad      # once
    python scripts/gen_api_reference.py

Every example response in the reference is real output, so the document cannot drift from the code.
"""

from __future__ import annotations

import copy
import datetime as dt
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsroutes import models  # noqa: E402
from tsroutes.api import handle  # noqa: E402
from tsroutes.config import Settings  # noqa: E402
from tsroutes.errors import CATALOGUE  # noqa: E402
from tsroutes.service import App  # noqa: E402

NOW = dt.datetime(2026, 11, 16, 7, 0, tzinfo=dt.timezone.utc)
SAMPLE_TARIFFS = {
    "value_of_time_per_hour": 20.0,
    "fuel": {"petrol_per_litre": 1.5, "diesel_per_litre": 1.4, "electricity_per_kwh": 0.3},
    "consumption_per_100km": {"petrol": 7.5, "diesel": 6.0, "hybrid": 4.5, "electric": 17.0},
    "taxi": {"flag_fall": 3.0, "per_km": 1.2, "per_minute": 0.4, "minimum_fare": 6.0, "range_pct": 20, "as_of": "sample"},
}
TIME = {"type": "depart_at", "local_datetime": "2026-11-16T08:30"}


def make_app() -> App:
    data_dir = ROOT / "data" / "ad"
    if not (data_dir / "tiles.tar").exists():
        sys.exit("Build the test region first: python scripts/build_region.py ad")
    region = json.loads((ROOT / "config" / "regions" / "ad.json").read_text())
    region["tariffs"] = copy.deepcopy(SAMPLE_TARIFFS)
    return App(Settings(data_dir=data_dir, region=region, manifest=json.loads((data_dir / "manifest.json").read_text()), secret="docs-example-secret"), clock=lambda: NOW)


def shorten(value, keep: int = 2, depth: int = 0):
    """Shorten long lists so examples stay readable. Returns valid JSON data."""
    if isinstance(value, dict):
        return {key: shorten(item, keep, depth + 1) for key, item in value.items()}
    if isinstance(value, list):
        if value and all(isinstance(item, (int, float)) or item is None for item in value):
            return value
        if value and all(isinstance(item, list) for item in value):
            return [shorten(item, keep, depth + 1) for item in value[:6]]
        return [shorten(item, keep, depth + 1) for item in value[:keep]]
    if isinstance(value, str) and len(value) > 90 and " " not in value:
        return value[:60] + "..."
    return value


def type_name(schema: dict) -> str:
    if "$ref" in schema:
        return schema["$ref"].split("/")[-1]
    if "anyOf" in schema:
        parts = [type_name(option) for option in schema["anyOf"] if option.get("type") != "null"]
        return " or ".join(dict.fromkeys(parts))
    if "enum" in schema:
        return "one of: " + ", ".join(f"`{item}`" for item in schema["enum"])
    if "const" in schema:
        return f"`{schema['const']}`"
    if schema.get("type") == "array":
        inner = type_name(schema.get("items", {}))
        bounds = []
        if "minItems" in schema:
            bounds.append(f"min {schema['minItems']}")
        if "maxItems" in schema:
            bounds.append(f"max {schema['maxItems']}")
        return f"list of ({inner})" + (f", {', '.join(bounds)}" if bounds else "")
    if schema.get("type") in ("integer", "number"):
        bounds = []
        for low in ("minimum", "exclusiveMinimum"):
            if low in schema:
                bounds.append(f"from {schema[low]}")
        if "maximum" in schema:
            bounds.append(f"to {schema['maximum']}")
        return schema["type"] + (f" ({' '.join(bounds)})" if bounds else "")
    return schema.get("type", "object")


def field_table(model) -> str:
    schema = model.model_json_schema()
    required = set(schema.get("required", []))
    rows = ["| Field | Type | Required | Notes |", "|---|---|---|---|"]
    for name, prop in sorted(schema["properties"].items(), key=lambda item: item[0] not in required):
        notes = prop.get("description", "")
        if not notes and "$ref" in prop:
            notes = (schema.get("$defs", {}).get(prop["$ref"].split("/")[-1], {}).get("description") or "").split("\n")[0]
        if "default" in prop and prop["default"] not in (None, [], {}):
            notes = (notes + " " if notes else "") + f"Default `{json.dumps(prop['default'])}`."
        rows.append(f"| `{name}` | {type_name(prop)} | {'yes' if name in required else 'no'} | {notes} |")
    return "\n".join(rows)


class Recorder:
    def __init__(self, app: App):
        self.app = app

    def call(self, method: str, path: str, body: dict | None = None, query: dict | None = None) -> tuple[int, dict, float]:
        started = time.perf_counter()
        status, payload = handle(self.app, method, path, query or {}, json.dumps(body) if body is not None else None, "example-request-id")
        return status, payload, (time.perf_counter() - started) * 1000


def block(data) -> str:
    return "```json\n" + json.dumps(data, indent=2, ensure_ascii=False) + "\n```"


def main() -> None:
    app = make_app()
    rec = Recorder(app)
    out: list[str] = []
    w = out.append

    def loc(query: str) -> dict:
        _, payload, _ = rec.call("POST", "/v1/locations/resolve", {"query": query, "limit": 1})
        return {"location_id": payload["candidates"][0]["location_id"]}

    capital, pas, ordino = loc("Andorra la Vella"), loc("Pas de la Casa"), loc("Ordino")

    def section(number: int, name: str, method: str, path: str, what: str, model, request: dict | None, notes: list[str], query: dict | None = None, url_path: str | None = None, keep: int = 2, strip_meta: bool = True) -> dict:
        status, payload, elapsed = rec.call(method, url_path or path, request, query)
        w(f"## {number}. {name}\n")
        w(f"`{method} {path}`\n")
        w(what + "\n")
        if model is not None:
            w("**What you send**\n")
            w(field_table(model) + "\n")
        if request is not None:
            w("**Example request**\n")
            w(block(request) + "\n")
        elif query or url_path:
            suffix = "?" + "&".join(f"{k}={v}" for k, v in (query or {}).items()) if query else ""
            w("**Example request**\n")
            w(f"```\n{method} {url_path or path}{suffix}\n```\n")
        shown = shorten(payload, keep)
        if strip_meta:
            shown.pop("meta", None)
        w(f"**Example response** (HTTP {status}, real output, long lists shortened)\n")
        w(block(shown) + "\n")
        w("**Good to know**\n")
        for note in notes:
            w(f"- {note}")
        w(f"- Measured on a laptop for this example: {elapsed:.0f} ms in total, {payload.get('meta', {}).get('engine_ms', 0):.0f} ms of it inside the routing engine.")
        w("")
        return payload

    w("# API reference\n")
    w("This page is generated by `scripts/gen_api_reference.py`. It calls the real API on the Andorra test region, so every example response below is real output.\n")
    w("New here? Read the [README](../README.md) first. To see how the pieces fit together, read [how it works](./architecture.md).\n")
    w("## The basics\n")
    w("**Address.** After you deploy, the API lives at `https://routes.tourstruct.net` (or, without your own domain, at the address AWS assigns: `https://<api-id>.execute-api.<aws-region>.amazonaws.com/prod`). Locally it is `http://127.0.0.1:8080`. Every path starts with `/v1`.\n")
    w("**API key.** Every client has its own key, created in the [admin console](./admin-console.md). Send it in the `x-api-key` header with every request. A missing, unknown or retired key gets `403 FORBIDDEN` from API Gateway before any function runs. `scripts/local_server.py` needs no key; `scripts/local_platform.py` behaves like AWS.\n")
    w("**Limits.** Each key belongs to a plan with a daily quota and a rate limit. Going over gives `429 RATE_LIMITED`.\n")
    w("**Who answers.** A small front-door function receives every request, forwards it to the function of the right region (named `tsroutes-<region>`, with the routing engine inside), and records the usage for your key.\n")
    w("**Handles.** The API gives places and routes short names called handles.\n")
    w("| Handle | Looks like | What it is |\n|---|---|---|\n| `location_id` | `loc_ad_akejqpaac44iq7aahfsfu` | A place. It contains the coordinates and a signature, so nobody can make one up. |\n| `route_id` | `rt_ad_yzi5p6b7p6ozjls2wb65` | A route the API has computed and stored for 24 hours. |\n")
    w("You can pass a place in two ways, anywhere a location is expected:\n")
    w(block({"location_id": "loc_ad_akejqpaac44iq7aahfsfu"}) + "\n")
    w(block({"lat": 42.5063, "lon": 1.5218}) + "\n")
    w("Apps that already have coordinates can send them directly. A chatbot should use `location_id` only, so it can never invent a coordinate.\n")
    w("**Time.** Send local clock time with no time zone, like `2026-11-16T08:30`. The server works out the time zone from the origin. If you leave time out, the trip starts now.\n")
    w(block(TIME) + "\n")
    w("**Units.** Distances are metres (`_m`), durations are seconds (`_s`), timestamps are ISO 8601 with a time zone offset.\n")
    w("**Compact view.** Add `?view=compact` to any request to get minutes and kilometres instead of seconds and metres, with coordinates and empty fields removed. This is meant for chatbots, which should not convert units themselves.\n")
    w("**Every answer has the same outer shape.**\n")
    w(block({"ok": True, "...": "fields of the endpoint", "warnings": [], "meta": {"request_id": "...", "region": "ad", "data_version": {"osm": "2026-11-14"}, "attribution": "Map data (c) OpenStreetMap contributors, ODbL", "engine_ms": 4.2, "cache": "miss"}}) + "\n")
    w("`engine_ms` is the time spent inside the routing engine. `cache` is `hit` when the same question was already answered during the current minute and the answer came from memory. You must show the `attribution` text somewhere in your app; the OpenStreetMap licence requires it.\n")
    w("**Errors** always look like this:\n")
    _, error_payload, _ = rec.call("POST", "/v1/routes", {"origin": {"lat": 48.85, "lon": 2.35}, "destination": pas, "mode": "car"})
    error_payload.pop("meta", None)
    w(block(error_payload) + "\n")
    w("| HTTP | Code | Meaning | Retry? |\n|---|---|---|---|")
    meanings = {
        "INVALID_INPUT": "The request is malformed. `details.fields` lists each problem.",
        "FORBIDDEN": "The API key is missing, unknown, suspended or retired. Sent by API Gateway.",
        "UNKNOWN_HANDLE": "A `location_id` or `route_id` was not issued by this API.",
        "LOCATION_NOT_FOUND": "The place search found nothing.",
        "NO_ROUTE_FOUND": "The engine found no path for this mode and these options.",
        "NOT_FOUND": "No such endpoint.",
        "ROUTE_EXPIRED": "The route is older than 24 hours, or the map data was rebuilt. Ask for it again.",
        "OUT_OF_COVERAGE": "A location is outside the region this deployment serves.",
        "CROSS_REGION_NOT_SUPPORTED": "The two ends of the trip are in different regions.",
        "MODE_NOT_AVAILABLE": "The feature is not switched on (for example no transit provider).",
        "LIMIT_EXCEEDED": "The request is too large for the engine (for example a 300 km walk).",
        "RATE_LIMITED": "Too many requests per second, or the key's daily quota is used up. Sent by API Gateway.",
        "UPSTREAM_UNAVAILABLE": "An optional provider (transit, weather) is down.",
        "UPSTREAM_TIMEOUT": "An optional provider was too slow.",
        "INTERNAL_ERROR": "A bug. Report the `request_id`.",
    }
    for code, (status, retryable, _) in sorted(CATALOGUE.items(), key=lambda item: (item[1][0], item[0])):
        w(f"| {status} | `{code}` | {meanings[code]} | {'yes' if retryable else 'no'} |")
    w("")
    w("**Shared objects.** Several endpoints accept the same `preferences` object:\n")
    w(field_table(models.Preferences) + "\n")
    w("`limits`:\n\n" + field_table(models.Limits) + "\n")
    w("`traveller`:\n\n" + field_table(models.Traveller) + "\n")
    w("`vehicle`:\n\n" + field_table(models.Vehicle) + "\n")
    w("**About the examples.** The test region ships with no prices. The examples below were generated with these sample tariffs so that cost fields show numbers. They are not real prices:\n")
    w(block(SAMPLE_TARIFFS) + "\n")
    w("**Speed.** The timings on this page come from a laptop and a very small country. Expect AWS Lambda to be slower, especially on the first request after a quiet period (a cold start). Measure your own deployment with `scripts/smoke_test.sh <key>`.\n")
    w("**Caching.** A warm copy of a regional function remembers the answers it gave during the current clock minute. An identical request in that minute is answered from memory (`meta.cache` is `hit`), which costs no engine time and no database write. There is no separate cache service to pay for. Asking for the same route twice returns the same `route_id`.\n")
    w("## Endpoints at a glance\n")
    w("| # | Endpoint | What it is for |\n|---|---|---|")
    overview = [
        ("get_coverage", "GET /v1/coverage", "What this deployment can do"),
        ("resolve_location", "POST /v1/locations/resolve", "Find a place by name, or name a point"),
        ("plan_journey", "POST /v1/journeys/plan", "The main one: ranked options across all modes"),
        ("get_transport_options", "POST /v1/transport-options", "One candidate per mode, not ranked"),
        ("get_route", "POST /v1/routes", "One route for one mode"),
        ("get_route_details", "GET /v1/routes/{route_id}", "Turn-by-turn steps and the line to draw"),
        ("get_multi_modal_route", "POST /v1/routes/multimodal", "Public transport (needs a provider)"),
        ("optimize_route_for_preferences", "POST /v1/routes/optimize", "See what a preference changes"),
        ("rank_routes", "POST /v1/routes/rank", "Re-order routes you already have"),
        ("validate_route", "POST /v1/routes/validate", "Check a route is still good"),
        ("estimate_trip_cost", "POST /v1/costs/estimate", "Price routes you already have"),
        ("get_nearby_places", "POST /v1/places/nearby", "Cafes, parking, chargers near a point or along a route"),
        ("get_elevation_profile", "POST /v1/elevation/profile", "How hilly a route is"),
        ("get_weather_along_route", "POST /v1/weather/route", "Forecast for a route (needs a provider)"),
        ("get_travel_matrix", "POST /v1/matrix", "Travel times between many points"),
    ]
    for index, (name, endpoint, purpose) in enumerate(overview, start=1):
        w(f"| {index} | [`{name}`](#{index}-{name}) `{endpoint}` | {purpose} |")
    w("")

    section(1, "get_coverage", "GET", "/v1/coverage", "Tells you which region this deployment serves, which travel modes work, and which optional features are switched on. Call it once when your app starts.", None, None,
            ["`false` under `features` means the API will say \"not available\" for that thing instead of guessing. `toll_prices`, `parking_prices` and `live_traffic` are always `false`: OpenStreetMap does not contain them.",
             "`place_categories` shows how many places of each kind the region has."], keep=3, strip_meta=False)

    section(2, "resolve_location", "POST", "/v1/locations/resolve", "Turns a place name into a `location_id`. Or, with `point`, tells you what is at a coordinate. Search runs on a place index built from OpenStreetMap and shipped inside the function.", models.ResolveLocationRequest,
            {"query": "Pas de la Casa", "limit": 2},
            ["`confidence` is between 0 and 1. If `needs_disambiguation` is `true`, the top results are equally good and far apart: ask the user which one they mean.",
             "The search matches whole words and word beginnings. It does not correct spelling mistakes, and house-number coverage depends on OpenStreetMap in your country.",
             "Errors: `LOCATION_NOT_FOUND`, `INVALID_INPUT`."])

    plan_request = {"origin": capital, "destination": ordino, "time": TIME, "preferences": {"avoid": ["tolls"], "limits": {"max_walk_m": 3000}}, "max_options": 3}
    plan = section(3, "plan_journey", "POST", "/v1/journeys/plan", "The main endpoint. Give it two places and it returns the best options across walking, cycling, driving and taxi (and public transport if a provider is set up), already priced and ranked. Use this instead of calling the smaller endpoints one by one.", models.PlanJourneyRequest,
                   plan_request,
                   ["Options are sorted by `generalized_minutes`: travel time plus penalties for walking, waiting, transfers and cost. Lower is better. [How it works](./architecture.md#7-how-options-are-ranked) explains the formula.",
                    "`reason_codes` say why an option stands out (`FASTEST`, `CHEAPEST`, `LEAST_WALKING`, `LOWEST_GENERALIZED_COST`). `CHEAPEST` appears only when it can be proven.",
                    "`caveats` are things the user should be told, such as `NO_LIVE_TRAFFIC` or `COST_PARTIAL`.",
                    "`unavailable` lists modes that were left out and why. Here walking was left out because it would take longer than the 90 minute cut-off, and it also breaks the 3 km walking limit.",
                    "A car's cost is `partial` because parking prices are unknown.",
                    "Errors: `NO_ROUTE_FOUND` if no mode works, `OUT_OF_COVERAGE`, `UNKNOWN_HANDLE`."], keep=3)
    car_id = next(option["route_id"] for option in plan["options"] if option["mode_label"] == "car")
    bike_id = next(option["route_id"] for option in plan["options"] if option["mode_label"] == "bicycle")
    taxi_id = next(option["route_id"] for option in plan["options"] if option["mode_label"] == "taxi")

    section(4, "get_transport_options", "POST", "/v1/transport-options", "Returns the engine's route for each travel mode, without prices or ranking. Useful to answer \"how could I get there?\".", models.TransportOptionsRequest,
            {"origin": capital, "destination": pas},
            ["Walking and cycling are left out when they would take longer than 90 and 120 minutes. The entry in `unavailable` still shows the engine's duration.",
             "`transit` appears only when a public-transport provider is configured."], keep=4)

    toll_request = {"origin": capital, "destination": pas, "mode": "car", "avoid": ["tolls"], "time": TIME}
    section(5, "get_route", "POST", "/v1/routes", "One route for one travel mode: `walk`, `bicycle`, `car` or `taxi`. You can add stops with `via` and ask for alternatives.", models.GetRouteRequest,
            toll_request,
            ["`avoid` is passed to the engine as a hard exclusion where the engine supports it, and the result is checked afterwards. Anything that could not be honoured is listed in `unmet`.",
             "`attributes.has_toll`, `has_ferry` and `has_motorway` come straight from the engine. With `avoid: [\"stairs\"]` or `wheelchair: true` you also get `has_stairs` and `has_unpaved`.",
             "`traffic_model` is `none`: car and taxi times do not include congestion.",
             "Without `avoid`, the same trip uses a toll tunnel and is shorter. Compare the two to show the trade-off.",
             "Errors: `NO_ROUTE_FOUND`, `LIMIT_EXCEEDED`, `OUT_OF_COVERAGE`, `UNKNOWN_HANDLE`."])

    section(6, "get_route_details", "GET", "/v1/routes/{route_id}", "Everything about one stored route: the turn-by-turn steps and the line to draw on a map. Ask for it only for the route the user picked.", None, None,
            ["`include` is a comma-separated list: `maneuvers` (steps), `geometry` (the line), `stops` (public transport stops).",
             "`geometry.encoded` is an encoded polyline with 6 decimal places. Most map libraries can decode it.",
             "The route is recomputed from its stored request, which is why storing it costs almost nothing.",
             "Errors: `ROUTE_EXPIRED` (410) after 24 hours or after a map data rebuild."],
            query={"include": "maneuvers,geometry"}, url_path=f"/v1/routes/{bike_id}", keep=2)

    w("## 7. get_multi_modal_route\n")
    w("`POST /v1/routes/multimodal`\n")
    w("Public-transport trips: walk to a stop, ride, change, walk to the destination. A timetable engine cannot run inside Lambda next to the street engine, so this endpoint forwards the question to a public-transport server that you configure (`TransitUrl`, a MOTIS 2 compatible server). Without one, it answers `MODE_NOT_AVAILABLE`.\n")
    w("**What you send**\n")
    w(field_table(models.MultiModalRequest) + "\n")
    w("**Example request**\n")
    multimodal_request = {"origin": capital, "destination": ordino, "time": TIME, "max_transfers": 1}
    w(block(multimodal_request) + "\n")
    status, payload, _ = rec.call("POST", "/v1/routes/multimodal", multimodal_request)
    payload.pop("meta", None)
    w(f"**Example response** (HTTP {status}, real output: no provider is configured in the test setup)\n")
    w(block(payload) + "\n")
    w("**Good to know**\n")
    w("- With a provider, each itinerary has `legs` with `line`, `headsign`, `agency`, `depart_at` and `arrive_at`, plus `walk_distance_m`, `transfers` and `wait_duration_s`.")
    w("- With the indicative timetable (`config/transit/<id>.json`), every leg also has `from_point` and `to_point` (`{lat, lon}`: the request's points at the two ends, the stations' points elsewhere); a ride on a line with a stop list has `via_points`, its stations in between in travel order; the walk or drive to the first station and from the last has `shape`, the street line as a precision-6 polyline.")
    w("- `fare` is filled only when the provider returns exactly one ticket option. Otherwise it is `null` and the cost is reported as unknown.")
    w("- `attributes.wheelchair` is `accessible`, `not_accessible` or `unknown`. It is never guessed.")
    w("- This adapter is tested against the provider's published response format, not yet against a live server.")
    w("")

    section(8, "optimize_route_for_preferences", "POST", "/v1/routes/optimize", "Shows what a preference actually changes. For each mode it computes the normal route and the route tuned to the preferences, and reports the difference.", models.OptimizeRouteRequest,
            {"origin": capital, "destination": ordino, "modes": ["bicycle"], "preferences": {"priorities": ["scenic"], "traveller": {"bicycle_type": "mountain"}}},
            ["`applied` shows the exact settings given to the routing engine.",
             "`compared_to_baseline` is the extra time and distance against the normal route.",
             "`unmet_preferences` is honest about what cannot be done. There is no \"scenic\" data in OpenStreetMap, so the engine prefers quiet roads and paths instead."])

    section(9, "rank_routes", "POST", "/v1/routes/rank", "Re-orders routes you already have under different preferences. It does not compute new routes, so it is fast and cheap.", models.RankRoutesRequest,
            {"route_ids": [car_id, bike_id, taxi_id], "preferences": {"priorities": ["cheapest"], "exclude_modes": ["taxi"]}},
            ["`breakdown` shows each part of the score in minutes, so you can explain the order.",
             "Hard rules (`avoid`, `limits`, `exclude_modes`) remove a route. They are listed under `excluded` with the rule that was broken.",
             "`coefficients` are the exact weights used."], keep=3)

    section(10, "validate_route", "POST", "/v1/routes/validate", "Checks a stored route again before you show it as final: is the map data still the same, is the departure still ahead, do the user's rules hold?", models.ValidateRouteRequest,
            {"route_id": car_id, "preferences": {"avoid": ["tolls"], "limits": {"max_duration_min": 10}}},
            ["Each check is `pass`, `fail` or `unknown`. `unknown` means the data cannot answer the question, which is different from `pass`.",
             "`valid` is `false` if any check failed."], keep=5)

    section(11, "estimate_trip_cost", "POST", "/v1/costs/estimate", "Prices routes you already have and adds them up. Prices come from the tariffs in your region's config file.", models.EstimateCostRequest,
            {"route_ids": [car_id, taxi_id, bike_id], "adults": 2},
            ["Each component has a `basis` (how it was worked out) and a `confidence`: `known`, `estimated`, `published` or `unavailable`.",
             "A missing price is `null`, never 0. `completeness` is `complete`, `partial` or `unknown`.",
             "`combined` adds up all the routes you sent. If any part is unknown, the combined total is `null`.",
             "With no tariffs in the region config, every amount is `null`."], keep=3)

    section(12, "get_nearby_places", "POST", "/v1/places/nearby", "Finds places from OpenStreetMap near a point, or along a route. Each place comes with a `location_id` you can route to.", models.NearbyPlacesRequest,
            {"near": capital, "categories": ["cafe", "parking"], "radius_m": 500, "limit": 2, "sort_by": "travel_time", "travel_mode": "walk"},
            ["`distance_m` is the straight-line distance. With `sort_by: \"travel_time\"`, `travel_time_s` is the real walking, cycling or driving time from the engine.",
             "Use `along_route_id` instead of `near` to search a corridor around a route, for example fuel stations on the way. Results then carry `along_m`, the position along the route.",
             "`tags` are raw OpenStreetMap tags such as `opening_hours`. They can be out of date."])

    section(13, "get_elevation_profile", "POST", "/v1/elevation/profile", "How much a route climbs and where the steep parts are. Useful for walking and cycling.", models.ElevationProfileRequest,
            {"route_id": bike_id, "max_points": 5},
            ["Heights come from a 30 m terrain model that is built into the map tiles. Totals are approximate.",
             "`profile` is a list of `[metres from start, height in metres]`.",
             "Errors: `MODE_NOT_AVAILABLE` if the region was built without elevation."], keep=3)

    w("## 14. get_weather_along_route\n")
    w("`POST /v1/weather/route`\n")
    w("The forecast at the start, middle and end of a route, at the times the traveller will be there. Off by default. Switch it on with `Weather=open-meteo` when you deploy.\n")
    w("**What you send**\n")
    w(field_table(models.WeatherRequest) + "\n")
    w("**Example request**\n")
    w(block({"route_ids": [bike_id]}) + "\n")
    status, payload, _ = rec.call("POST", "/v1/weather/route", {"route_ids": [bike_id]})
    payload.pop("meta", None)
    w(f"**Example response** (HTTP {status}, real output: weather is off in the test setup)\n")
    w(block(payload) + "\n")
    w("**Good to know**\n")
    w("- When it is on, each route gets `samples` (temperature, rain chance, rain amount, wind) and `exposure.wet_outdoor_minutes`, which `plan_journey` and `rank_routes` add to the score of walking and cycling options.")
    w("- Beyond about two weeks there is no forecast. The answer is then `forecast_available: false`.")
    w("- Check the provider's terms before commercial use.")
    w("")

    section(15, "get_travel_matrix", "POST", "/v1/matrix", "Travel time and distance from several origins to several destinations in one call.", models.MatrixRequest,
            {"origins": [capital], "destinations": [pas, ordino], "mode": "car"},
            ["Rows are origins and columns are destinations. A pair with no route is `null`.",
             "At most 10 origins and 25 destinations per request."])

    w("## Compact view example\n")
    w("The same `plan_journey` request with `?view=compact`:\n")
    _, compact_payload, _ = rec.call("POST", "/v1/journeys/plan", plan_request, {"view": "compact"})
    w(block(shorten(compact_payload, 2)) + "\n")

    target = ROOT / "docs" / "api-reference.md"
    target.write_text("\n".join(out).rstrip() + "\n")
    print(f"{target.relative_to(ROOT)} written ({len(out)} blocks)")


if __name__ == "__main__":
    main()
