"""API operations. One method per endpoint; each takes a validated request dict and returns the
response body without the envelope.

Street routes are stored as a small record (summary plus the exact engine request). Geometry,
maneuvers and elevation are recomputed from that request when asked for: the engine is
deterministic for a given data version and runs in-process, so recomputing costs a few
milliseconds and keeps every DynamoDB write to a single write unit.
"""

from __future__ import annotations

import datetime as dt
from collections import OrderedDict

from . import decision
from .config import Settings
from .engine import Engine
from .errors import ApiError
from .geo import bbox_contains, cumulative_m, decode_polyline6, densify, iso, resolve_time, timezone_at
from .handles import check_route_id, make_route_id, parse_location_id
from .places import Places
from .store import MemoryStore, Store
from .timetable import ScheduledTransit
from .transit import TransitProvider
from .weather import WeatherProvider

STREET_MODES = ("walk", "bicycle", "car", "taxi")
FAR_FROM_NETWORK_M = 250


def options_from_preferences(mode: str, preferences: dict) -> dict:
    """The versioned mapping from user preferences to routing-engine options."""
    traveller = preferences.get("traveller") or {}
    options: dict = {"avoid": list(preferences.get("avoid") or [])}
    if traveller.get("wheelchair"):
        options["wheelchair"] = True
    speed = traveller.get("walking_speed") or ("slow" if traveller.get("with_children") or traveller.get("heavy_luggage") else None)
    if speed and not traveller.get("wheelchair"):
        options["walking_speed"] = speed
    if traveller.get("bicycle_type"):
        options["bicycle_type"] = traveller["bicycle_type"]
    if "scenic" in (preferences.get("priorities") or []):
        options["quiet_roads"] = True
    return options


class App:
    def __init__(
        self,
        settings: Settings,
        store: Store | None = None,
        engine: Engine | None = None,
        places: Places | None = None,
        transit: TransitProvider | None = None,
        weather: WeatherProvider | None = None,
        clock=None,
    ):
        self.settings = settings
        self.store = store or MemoryStore()
        self.engine = engine or Engine(settings.data_dir / "tiles.tar")
        self.places = places or Places(settings.data_dir / "places.sqlite", settings.region_id, settings.region["countries"], settings.secret)
        self.transit = transit or (TransitProvider(settings.transit_url, settings.contact) if settings.transit_url else None)
        if self.transit is None and settings.timetable:
            self.transit = ScheduledTransit(settings.timetable, self._timetable_street_leg)
        self.weather = weather or (WeatherProvider(self.store, settings.contact) if settings.weather_provider == "open-meteo" else None)
        self._clock = clock or (lambda: dt.datetime.now(dt.timezone.utc))
        self._materialised: OrderedDict[tuple[str, bool], dict] = OrderedDict()
        # Answers computed during the current clock minute, kept in memory by this copy of the function.
        self.response_cache: OrderedDict[tuple, tuple[int, dict]] = OrderedDict()
        self.last_metrics: dict = {}

    def now(self) -> dt.datetime:
        return self._clock()

    # ---------------------------------------------------------------- helpers

    def _timetable_street_leg(self, a: tuple[float, float], b: tuple[float, float], mode: str) -> dict:
        route = self.engine.route(self.engine.route_request([a, b], mode, {}, 0, None))[0]
        # The street line too, so a client can draw the walk or drive to and from the station (precision-6 polyline).
        return {"duration_s": route["duration_s"], "distance_m": route["distance_m"], "shape": route["legs"][0]["shape"]}

    def _point(self, location: dict) -> tuple[float, float]:
        if location.get("location_id"):
            region, lat, lon = parse_location_id(location["location_id"], self.settings.secret)
            if region != self.settings.region_id:
                raise ApiError("CROSS_REGION_NOT_SUPPORTED", f"The location belongs to region '{region}', this endpoint serves '{self.settings.region_id}'.")
        else:
            lat, lon = location["lat"], location["lon"]
        if not bbox_contains(self.settings.manifest["bbox"], lat, lon):
            raise ApiError(
                "OUT_OF_COVERAGE",
                f"The location is outside {self.settings.region['name']}.",
                {"region": self.settings.region_id, "supported_countries": self.settings.region["countries"]},
            )
        return round(lat, 6), round(lon, 6)

    def _when(self, time_spec: dict | None, origin: tuple[float, float]) -> tuple[str, dt.datetime]:
        tz_name = timezone_at(origin[0], origin[1], self.settings.region["default_timezone"])
        return resolve_time(time_spec, tz_name, self._clock())

    def _expires(self, zone) -> str:
        return iso((self._clock() + dt.timedelta(seconds=self.settings.route_ttl_s)).astimezone(zone).replace(microsecond=0))

    def _save(self, route_id: str, record: dict) -> None:
        record.update({"v": 1, "region": self.settings.region_id, "data_version": self.settings.data_version})
        self.store.put(route_id, record, self.settings.route_ttl_s)

    def _load(self, route_id: str) -> dict:
        region = check_route_id(route_id)
        if region != self.settings.region_id:
            raise ApiError("CROSS_REGION_NOT_SUPPORTED", f"The route belongs to region '{region}', this endpoint serves '{self.settings.region_id}'.")
        record = self.store.get(route_id)
        if record is None:
            raise ApiError("ROUTE_EXPIRED", "This route has expired or was never issued. Request it again.", {"route_id": route_id})
        if record.get("data_version") != self.settings.data_version:
            raise ApiError("ROUTE_EXPIRED", "Map data was rebuilt since this route was computed. Request it again.", {"route_id": route_id})
        return record

    def _materialise(self, route_id: str, record: dict, elevation: bool = False) -> dict:
        """Full geometry and maneuvers of a street route, recomputed from its stored engine request."""
        key = (route_id, elevation)
        if key in self._materialised:
            self._materialised.move_to_end(key)
            return self._materialised[key]
        route = self.engine.route(record["request"], elevation=elevation)[record["alt"]]
        if route["distance_m"] != record["summary"]["distance_m"]:
            raise ApiError("ROUTE_EXPIRED", "The route can no longer be reproduced on the current map data. Request it again.", {"route_id": route_id})
        self._materialised[key] = route
        if len(self._materialised) > 32:
            self._materialised.popitem(last=False)
        return route

    def _street_routes(self, points: list[tuple[float, float]], mode: str, options: dict, time_spec: dict | None, alternatives: int = 0, language: str | None = None) -> list[dict]:
        request = self.engine.route_request(points, mode, options, alternatives, language)
        routes = self.engine.route(request)
        when_type, when = self._when(time_spec, points[0])
        avoid = set(options.get("avoid") or ())
        summaries = []
        for index, route in enumerate(routes):
            duration = dt.timedelta(seconds=route["duration_s"])
            depart, arrive = (when - duration, when) if when_type == "arrive_by" else (when, when + duration)
            attributes = dict(route["attributes"])
            if mode in ("car", "taxi"):
                attributes["traffic_model"] = "none"
            if avoid & {"stairs", "unpaved"} or options.get("wheelchair"):
                profile = self.engine.surface_profile([leg["shape"] for leg in route["legs"]], mode)
                attributes["has_stairs"] = None if profile is None else profile["stairs_m"] > 0
                attributes["has_unpaved"] = None if profile is None else profile["unpaved_m"] > 0
            caveats = []
            if mode in ("car", "taxi"):
                caveats.append("NO_LIVE_TRAFFIC")
            if mode == "taxi":
                caveats.append("TAXI_AVAILABILITY_UNKNOWN")
            if options.get("wheelchair"):
                caveats.append("ACCESSIBILITY_BEST_EFFORT")
            if options.get("quiet_roads"):
                caveats.append("SCENIC_IS_PROXY")
            if route["snap_m"][0] > FAR_FROM_NETWORK_M:
                caveats.append("ORIGIN_FAR_FROM_NETWORK")
            if route["snap_m"][1] > FAR_FROM_NETWORK_M:
                caveats.append("DESTINATION_FAR_FROM_NETWORK")
            canonical = {"request": request, "alt": index, "mode": mode, "time": [when_type, iso(when)]}
            route_id = make_route_id(self.settings.region_id, canonical, self.settings.data_version, self.settings.secret)
            summary = {
                "route_id": route_id,
                "mode_label": mode,
                "distance_m": route["distance_m"],
                "duration_s": route["duration_s"],
                "depart_at": iso(depart),
                "arrive_at": iso(arrive),
                "walk_distance_m": route["distance_m"] if mode == "walk" else 0,
                "transfers": 0,
                "attributes": attributes,
                "caveats": caveats,
                "expires_at": self._expires(when.tzinfo),
            }
            self._save(route_id, {"kind": "street", "mode": mode, "request": request, "alt": index, "summary": summary})
            self._materialised[(route_id, False)] = route
            summaries.append(summary)
        while len(self._materialised) > 32:
            self._materialised.popitem(last=False)
        return summaries

    def _transit_routes(self, origin: tuple[float, float], destination: tuple[float, float], time_spec: dict | None, num: int, max_transfers: int | None = None, wheelchair: bool = False) -> list[dict]:
        if self.transit is None:
            raise ApiError("MODE_NOT_AVAILABLE", "No public-transport provider is configured for this deployment.", {"mode": "transit"})
        when_type, when = self._when(time_spec, origin)
        summaries = []
        for itinerary in self.transit.plan(origin, destination, when, when_type == "arrive_by", num, max_transfers, wheelchair):
            summary = itinerary["summary"]
            canonical = {"transit": [origin, destination, summary["depart_at"], summary["arrive_at"], [leg.get("line") for leg in itinerary["legs"]]]}
            route_id = make_route_id(self.settings.region_id, canonical, self.settings.data_version, self.settings.secret)
            summary = {"route_id": route_id, **summary, "expires_at": self._expires(when.tzinfo)}
            self._save(route_id, {"kind": "transit", "mode": "transit", "summary": summary, "legs": itinerary["legs"], "origin": origin, "destination": destination})
            summaries.append({**summary, "legs": [{k: v for k, v in leg.items() if k != "stops"} for leg in itinerary["legs"]]})
        return summaries

    def _summaries(self, route_ids: list[str]) -> list[dict]:
        return [self._load(route_id)["summary"] for route_id in route_ids]

    def _cost(self, summary: dict, adults: int = 1, children: int = 0, fuel_type: str | None = None, consumption: float | None = None) -> dict:
        return decision.estimate_cost(summary, self.settings.tariffs, self.settings.region["currency"], adults, children, fuel_type, consumption)

    def _cost_for(self, summary: dict, preferences: dict) -> dict:
        traveller = preferences.get("traveller") or {}
        vehicle = preferences.get("vehicle") or {}
        return self._cost(summary, traveller.get("adults", 1), traveller.get("children", 0), vehicle.get("fuel_type"), vehicle.get("consumption_per_100km"))

    def _candidates(self, origin: tuple[float, float], destination: tuple[float, float], time_spec: dict | None, modes: list[str], options_for, wheelchair: bool = False, max_transfers: int | None = None) -> tuple[list[dict], list[dict]]:
        """One candidate per feasible mode. Returns (summaries, unavailable)."""
        found, unavailable = [], []
        for mode in modes:
            try:
                if mode == "transit":
                    found.extend(self._transit_routes(origin, destination, time_spec, 2, max_transfers, wheelchair))
                    continue
                summary = self._street_routes([origin, destination], mode, options_for(mode), time_spec)[0]
            except ApiError as exc:
                reason = {"MODE_NOT_AVAILABLE": "NOT_CONFIGURED", "NO_ROUTE_FOUND": "NO_ROUTE", "LIMIT_EXCEEDED": "TOO_FAR_FOR_ENGINE"}.get(exc.code, exc.code)
                unavailable.append({"mode_label": mode, "reason_code": reason, "detail": exc.message})
                continue
            limit_min = {"walk": self.settings.walk_max_min, "bicycle": self.settings.cycle_max_min}.get(mode)
            if limit_min is not None and summary["duration_s"] > limit_min * 60:
                unavailable.append(
                    {
                        "mode_label": mode,
                        "reason_code": "PRUNED_TOO_FAR",
                        "detail": f"The engine's {mode} route takes {round(summary['duration_s'] / 60)} min, above the {limit_min} min cut-off.",
                        "duration_s": summary["duration_s"],
                        "distance_m": summary["distance_m"],
                    }
                )
                continue
            found.append(summary)
        return found, unavailable

    def _available_modes(self) -> list[str]:
        return [*STREET_MODES, *(["transit"] if self.transit else [])]

    # ------------------------------------------------------------- operations

    def get_coverage(self, _request: dict | None = None) -> dict:
        tariffs = self.settings.tariffs
        fuel = tariffs.get("fuel") or {}
        return {
            "regions": [
                {
                    "region": self.settings.region_id,
                    "name": self.settings.region["name"],
                    "countries": self.settings.region["countries"],
                    "bbox": self.settings.manifest["bbox"],
                    "currency": self.settings.region["currency"],
                    "modes": {mode: mode in self._available_modes() for mode in (*STREET_MODES, "transit")},
                    "features": {
                        "geocoder": "builtin_osm_gazetteer",
                        "elevation": bool(self.settings.manifest.get("elevation")),
                        "transit_provider": bool(self.transit),
                        "weather": bool(self.weather),
                        "fuel_prices": any(value is not None for value in fuel.values()),
                        "taxi_tariff": bool(tariffs.get("taxi")),
                        "value_of_time": tariffs.get("value_of_time_per_hour") is not None,
                        "toll_prices": False,
                        "parking_prices": False,
                        "live_traffic": False,
                    },
                    "place_categories": self.places.stats(),
                    "data_version": self.settings.data_version,
                }
            ]
        }

    def resolve_location(self, request: dict) -> dict:
        if request.get("point"):
            lat, lon = self._point(request["point"])
            return {"candidates": [self.places.reverse(lat, lon)], "needs_disambiguation": False}
        near = self._point(request["near"]) if request.get("near") else None
        candidates, ambiguous = self.places.search(request["query"], near, request.get("kinds"), request.get("limit", 3))
        if not candidates:
            raise ApiError("LOCATION_NOT_FOUND", f"Nothing in {self.settings.region['name']} matches '{request['query']}'.", {"query": request["query"]})
        return {"candidates": candidates, "needs_disambiguation": ambiguous}

    def get_route(self, request: dict) -> dict:
        points = [self._point(request["origin"]), *[self._point(v) for v in request.get("via") or []], self._point(request["destination"])]
        options = {key: request.get(key) for key in ("avoid", "wheelchair", "walking_speed", "bicycle_type", "hill_tolerance", "quiet_roads")}
        routes = self._street_routes(points, request["mode"], options, request.get("time"), request.get("alternatives", 0), request.get("language"))
        include = set(request.get("include") or ())
        if include:
            # _street_routes has just put each engine route in the memory cache. Each summary is also the
            # stored record's summary, so the legs go on a copy.
            routes = [{**summary, "legs": self._legs(request["mode"], self._materialised[(summary["route_id"], False)], include)} for summary in routes]
        unmet = []
        for summary in routes:
            violated, unverified = decision.violations(summary, None, {"avoid": options["avoid"] or []})
            unmet += [{"route_id": summary["route_id"], "avoid": item.split(":")[1], "status": "violated"} for item in violated]
            unmet += [{"route_id": summary["route_id"], "avoid": item.split(":")[1], "status": "unverified"} for item in unverified]
        return {"routes": routes, "unmet": unmet}

    @staticmethod
    def _legs(mode: str, route: dict, include: set[str]) -> list[dict]:
        """The legs of a street route, with maneuvers and/or geometry when asked for."""
        legs = []
        for leg in route["legs"]:
            item = {"mode": mode, "distance_m": leg["distance_m"], "duration_s": leg["duration_s"]}
            if "maneuvers" in include:
                item["maneuvers"] = [{k: m[k] for k in ("instruction", "distance_m", "duration_s", "street_names")} for m in leg["maneuvers"]]
            if "geometry" in include:
                item["geometry"] = {"format": "polyline6", "encoded": leg["shape"]}
            legs.append(item)
        return legs

    def get_multi_modal_route(self, request: dict) -> dict:
        origin, destination = self._point(request["origin"]), self._point(request["destination"])
        itineraries = self._transit_routes(origin, destination, request.get("time"), request.get("num_itineraries", 3), request.get("max_transfers"), request.get("wheelchair", False))
        kept, filtered = [], []
        for summary in itineraries:
            if request.get("max_walk_m") is not None and summary["walk_distance_m"] > request["max_walk_m"]:
                filtered.append({"route_id": summary["route_id"], "reason": "LIMIT:max_walk_m"})
            elif request.get("max_transfers") is not None and summary["transfers"] > request["max_transfers"]:
                filtered.append({"route_id": summary["route_id"], "reason": "LIMIT:max_transfers"})
            else:
                kept.append(summary)
        return {"itineraries": kept, "filtered_out": filtered}

    def get_route_details(self, request: dict) -> dict:
        route_id = request["route_id"]
        include = set(request.get("include") or ())
        record = self._load(route_id)
        route = dict(record["summary"])
        if record["kind"] == "street":
            route["legs"] = self._legs(record["mode"], self._materialise(route_id, record), include)
        else:
            route["legs"] = [leg if "stops" in include else {k: v for k, v in leg.items() if k != "stops"} for leg in record["legs"]]
        return {"route": route}

    def get_travel_matrix(self, request: dict) -> dict:
        origins = [self._point(item) for item in request["origins"]]
        destinations = [self._point(item) for item in request["destinations"]]
        durations, distances = self.engine.matrix(origins, destinations, request["mode"])
        return {"durations_s": durations, "distances_m": distances}

    def get_nearby_places(self, request: dict) -> dict:
        categories, radius, limit = request["categories"], request.get("radius_m", 1000), request.get("limit", 5)
        wheelchair_only = request.get("wheelchair_only", False)
        warnings = []
        if request.get("along_route_id"):
            record = self._load(request["along_route_id"])
            if record["kind"] != "street":
                raise ApiError("INVALID_INPUT", "Corridor search needs a street route (walk, bicycle, car or taxi).", {"fields": ["along_route_id"]})
            points: list[tuple[float, float]] = []
            for leg in self._materialise(request["along_route_id"], record)["legs"]:
                points.extend(decode_polyline6(leg["shape"]))
            places = self.places.along(densify(points, max(25.0, radius / 2)), categories, radius, limit, wheelchair_only)
            if request.get("sort_by") == "travel_time":
                warnings.append({"code": "SORT_IGNORED", "message": "Corridor results are ordered along the route; travel-time sorting applies to point searches only."})
        else:
            centre = self._point(request["near"])
            by_time = request.get("sort_by") == "travel_time"
            places = self.places.nearby(centre[0], centre[1], categories, radius, 25 if by_time else limit, wheelchair_only)
            if by_time and places:
                durations, _ = self.engine.matrix([centre], [(p["lat"], p["lon"]) for p in places], request.get("travel_mode", "walk"))
                for place, seconds in zip(places, durations[0]):
                    place["travel_time_s"] = seconds
                places.sort(key=lambda p: (p["travel_time_s"] is None, p["travel_time_s"] or 0, p["distance_m"]))
                places = places[:limit]
        if any(place["tags"] for place in places):
            warnings.append({"code": "OSM_TAGS_UNVERIFIED", "message": "Opening hours, fees and accessibility tags come from OpenStreetMap and may be out of date."})
        return {"places": places, "warnings": warnings}

    def get_elevation_profile(self, request: dict) -> dict:
        record = self._load(request["route_id"])
        if record["kind"] != "street":
            raise ApiError("INVALID_INPUT", "Elevation profiles are available for street routes only.", {"fields": ["route_id"]})
        if not self.settings.manifest.get("elevation"):
            raise ApiError("MODE_NOT_AVAILABLE", "This region was built without elevation data.", {"feature": "elevation"})
        samples: list[float] = []
        interval = 30.0
        for leg in self._materialise(request["route_id"], record, elevation=True)["legs"]:
            interval = float(leg.get("elevation_interval_m", 30))
            samples.extend(leg.get("elevation", []))
        if len(samples) < 2:
            raise ApiError("MODE_NOT_AVAILABLE", "The engine returned no elevation for this route.", {"feature": "elevation"})
        stats = decision.elevation_stats(samples, interval, request.get("max_points", 0))
        return {
            "route_id": request["route_id"],
            **stats,
            "dem": {"source": "SRTM-derived terrain tiles sampled by Valhalla at build time", "sample_interval_m": interval},
            "warnings": [{"code": "ELEVATION_APPROXIMATE", "message": "Bridges, tunnels and dense urban areas distort terrain-model elevations."}],
        }

    def estimate_trip_cost(self, request: dict) -> dict:
        summaries = self._summaries(request["route_ids"])
        costs = [self._cost(s, request.get("adults", 1), request.get("children", 0), request.get("fuel_type"), request.get("consumption_per_100km")) for s in summaries]
        return {
            "costs": costs,
            "combined": decision.combine_costs(costs, summaries, self.settings.region["currency"]),
            "assumptions": ["Car and taxi costs are per vehicle, not per person.", "Durations ignore live traffic, so time-based taxi charges may be higher at peak times."],
        }

    def _weather_for(self, route_id: str, record: dict) -> dict:
        summary = record["summary"]
        depart, arrive = dt.datetime.fromisoformat(summary["depart_at"]), dt.datetime.fromisoformat(summary["arrive_at"])
        probes: list[tuple[float, float, dt.datetime, int]] = []
        if record["kind"] == "street":
            points: list[tuple[float, float]] = []
            for leg in self._materialise(route_id, record)["legs"]:
                points.extend(decode_polyline6(leg["shape"]))
            lengths = cumulative_m(points)
            for fraction in (0.0, 0.5, 1.0):
                target = lengths[-1] * fraction
                index = next(i for i, value in enumerate(lengths) if value >= target)
                probes.append((points[index][0], points[index][1], depart + (arrive - depart) * fraction, 0))
            outdoor = summary["duration_s"] / 60 if record["mode"] in ("walk", "bicycle") else 0.0
        else:
            probes.append((record["origin"][0], record["origin"][1], depart, 0))
            probes.append((record["destination"][0], record["destination"][1], arrive, len(record["legs"]) - 1))
            outdoor = (summary.get("walk_duration_s", 0) + summary.get("wait_duration_s", 0)) / 60
        samples = []
        for lat, lon, moment, leg_index in probes:
            sample = self.weather.sample(lat, lon, moment)
            if sample:
                samples.append({**sample, "leg_index": leg_index})
        if not samples:
            return {"route_id": route_id, "forecast_available": False}
        wet_share = sum(1 for sample in samples if sample["wet"]) / len(samples)
        return {
            "route_id": route_id,
            "forecast_available": True,
            "samples": samples,
            "exposure": {"outdoor_minutes": round(outdoor), "wet_outdoor_minutes": round(outdoor * wet_share)},
            "source": "open-meteo.com",
        }

    def get_weather_along_route(self, request: dict) -> dict:
        if self.weather is None:
            raise ApiError("MODE_NOT_AVAILABLE", "No weather provider is configured for this deployment.", {"feature": "weather"})
        return {"weather": [self._weather_for(route_id, self._load(route_id)) for route_id in request["route_ids"]]}

    def _rank(self, summaries: list[dict], preferences: dict, with_weather: bool) -> tuple[dict, dict[str, dict]]:
        costs = {s["route_id"]: self._cost_for(s, preferences) for s in summaries}
        weather = {}
        if with_weather and self.weather is not None:
            for summary in summaries:
                weather[summary["route_id"]] = self._weather_for(summary["route_id"], self._load(summary["route_id"]))
        result = decision.rank(summaries, costs, preferences, self.settings.tariffs.get("value_of_time_per_hour"), weather)
        return result, costs

    def rank_routes(self, request: dict) -> dict:
        result, _ = self._rank(self._summaries(request["route_ids"]), request.get("preferences") or {}, request.get("use_weather", True))
        return result

    def validate_route(self, request: dict) -> dict:
        record = self._load(request["route_id"])
        summary = dict(record["summary"])
        preferences = request.get("preferences") or {}
        checks = [{"check": "freshness", "status": "pass", "detail": f"Computed on the current map data ({self.settings.data_version['osm']})."}]

        depart = dt.datetime.fromisoformat(summary["depart_at"])
        late = depart < self._clock() - dt.timedelta(minutes=1)
        checks.append({"check": "departure", "status": "fail" if late else "pass", "detail": "The departure time has passed." if late else "The departure time is still ahead."})

        avoid = set(preferences.get("avoid") or ())
        if record["kind"] == "street" and (avoid & {"stairs", "unpaved"} or (preferences.get("traveller") or {}).get("wheelchair")) and "has_stairs" not in summary["attributes"]:
            profile = self.engine.surface_profile([leg["shape"] for leg in self._materialise(request["route_id"], record)["legs"]], record["mode"])
            summary["attributes"] = {
                **summary["attributes"],
                "has_stairs": None if profile is None else profile["stairs_m"] > 0,
                "has_unpaved": None if profile is None else profile["unpaved_m"] > 0,
            }
        violated, unverified = decision.violations(summary, self._cost_for(summary, preferences), preferences)
        if violated:
            checks.append({"check": "constraints", "status": "fail", "detail": "Violated: " + ", ".join(violated)})
        elif unverified:
            checks.append({"check": "constraints", "status": "unknown", "detail": "Could not be verified from the data: " + ", ".join(unverified)})
        else:
            checks.append({"check": "constraints", "status": "pass", "detail": "All stated limits and avoidances hold."})

        if (preferences.get("traveller") or {}).get("wheelchair"):
            if record["kind"] == "transit":
                status = {"accessible": "pass", "not_accessible": "fail"}.get(summary["attributes"].get("wheelchair"), "unknown")
                detail = "From the transit provider's wheelchair data."
            else:
                stairs = summary["attributes"].get("has_stairs")
                status = "fail" if stairs else "unknown"
                detail = "The route includes stairs." if stairs else "No stairs on the route, but kerbs, surfaces and gradients are not verified in OpenStreetMap."
            checks.append({"check": "accessibility", "status": status, "detail": detail})
        if record["kind"] == "transit":
            realtime = summary["attributes"].get("realtime")
            checks.append({"check": "schedule", "status": "unknown", "detail": "Times include realtime data as of planning." if realtime else "Timetable times only; request the route again close to departure."})
        return {"route_id": request["route_id"], "valid": all(check["status"] != "fail" for check in checks), "checks": checks, "expires_at": summary["expires_at"]}

    def get_transport_options(self, request: dict) -> dict:
        origin, destination = self._point(request["origin"]), self._point(request["destination"])
        available = self._available_modes()
        modes = request.get("modes") or available
        wheelchair = request.get("wheelchair", False)
        options, unavailable = self._candidates(origin, destination, request.get("time"), modes, lambda mode: {"wheelchair": wheelchair}, wheelchair)
        return {"options": options, "unavailable": unavailable}

    def optimize_route_for_preferences(self, request: dict) -> dict:
        origin, destination = self._point(request["origin"]), self._point(request["destination"])
        preferences = request["preferences"]
        candidates, unmet = [], []
        for mode in request["modes"]:
            options = options_from_preferences(mode, preferences)
            baseline_request = self.engine.route_request([origin, destination], mode, {})
            tuned_request = self.engine.route_request([origin, destination], mode, options)
            try:
                baseline = self._street_routes([origin, destination], mode, {}, request.get("time"))[0]
                tuned = baseline if tuned_request == baseline_request else self._street_routes([origin, destination], mode, options, request.get("time"))[0]
            except ApiError as exc:
                unmet.append({"mode_label": mode, "preference": "route", "reason": exc.message})
                continue
            violated, unverified = decision.violations(tuned, self._cost_for(tuned, preferences), preferences)
            applied = tuned_request.get("costing_options", {}).get(tuned_request["costing"], {})
            candidates.append(
                {
                    **tuned,
                    "applied": {"engine": "valhalla", "costing": tuned_request["costing"], "options": applied},
                    "compared_to_baseline": {
                        "baseline_route_id": baseline["route_id"],
                        "duration_delta_s": tuned["duration_s"] - baseline["duration_s"],
                        "distance_delta_m": tuned["distance_m"] - baseline["distance_m"],
                    },
                    "violations": violated,
                    "unverified": unverified,
                }
            )
            if not applied:
                unmet.append({"mode_label": mode, "preference": "all", "reason": "No routing-engine parameter corresponds to these preferences for this mode; the default route is returned."})
        if "scenic" in (preferences.get("priorities") or []):
            unmet.append({"preference": "scenic", "reason": "No scenery data exists. Minor roads, paths and tracks were preferred instead."})
        if (preferences.get("vehicle") or {}).get("ev_range_km"):
            unmet.append({"preference": "electric_vehicle", "reason": "Charging stops are not planned. Routes beyond 80% of the stated range are flagged EXCEEDS_EV_RANGE."})
        return {"candidates": candidates, "unmet_preferences": unmet}

    def plan_journey(self, request: dict) -> dict:
        origin, destination = self._point(request["origin"]), self._point(request["destination"])
        preferences = request.get("preferences") or {}
        include = request.get("include", ["cost", "weather"])
        traveller = preferences.get("traveller") or {}
        excluded_modes = set(preferences.get("exclude_modes") or ())
        modes = [mode for mode in self._available_modes() if mode not in excluded_modes]
        unavailable = [{"mode_label": mode, "reason_code": "EXCLUDED_BY_REQUEST"} for mode in self._available_modes() if mode in excluded_modes]
        if self.transit is None and "transit" not in excluded_modes:
            unavailable.append({"mode_label": "transit", "reason_code": "NOT_CONFIGURED", "detail": "No public-transport provider is configured for this deployment."})

        candidates, pruned = self._candidates(
            origin, destination, request.get("time"), modes, lambda mode: options_from_preferences(mode, preferences), traveller.get("wheelchair", False), (preferences.get("limits") or {}).get("max_transfers")
        )
        unavailable += pruned
        if not candidates:
            raise ApiError("NO_ROUTE_FOUND", "No mode produced a route between these locations.", {"unavailable": unavailable})

        ranked, costs = self._rank(candidates, preferences, "weather" in include)
        by_id = {summary["route_id"]: summary for summary in candidates}
        options = []
        for entry in ranked["ranking"][: request.get("max_options", 3)]:
            option = {"rank": entry["rank"], **by_id[entry["route_id"]]}
            option["caveats"] = entry["caveats"]
            if "cost" in include and entry["route_id"] in costs:
                cost = costs[entry["route_id"]]
                option["cost"] = {**cost["total"], "currency": cost["currency"], "completeness": cost["completeness"]}
            option.update({"generalized_minutes": entry["generalized_minutes"], "reason_codes": entry["reason_codes"], "unverified": entry["unverified"]})
            options.append(option)
        for entry in ranked["excluded"]:
            unavailable.append({"mode_label": entry["mode_label"], "reason_code": "VIOLATES_CONSTRAINT", "violated": entry["violated"], "route_id": entry["route_id"]})

        unmet = []
        if "scenic" in (preferences.get("priorities") or []):
            unmet.append({"preference": "scenic", "reason": "No scenery data exists. Minor roads, paths and tracks were preferred instead."})
        if traveller.get("wheelchair"):
            unmet.append({"preference": "wheelchair", "reason": "Step-free travel cannot be guaranteed from OpenStreetMap data; stairs are avoided where mapped."})
        if (preferences.get("vehicle") or {}).get("ev_range_km"):
            unmet.append({"preference": "electric_vehicle", "reason": "Charging stops are not planned. Routes beyond 80% of the stated range are excluded."})
        return {
            "options": options,
            "unavailable": unavailable,
            "unmet_preferences": unmet,
            "scoring_profile": ranked["scoring_profile"],
            "warnings": ranked["warnings"],
        }

