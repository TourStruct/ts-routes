"""End-to-end tests through the HTTP layer with the real routing engine (Andorra)."""

import json

from tsroutes.geo import decode_polyline6, haversine_m


def test_coverage_reports_what_is_and_is_not_available(call, bare_app):
    status, body = call("GET", "/v1/coverage", target=bare_app)
    region = body["regions"][0]
    assert status == 200 and region["region"] == "ad" and region["countries"] == ["AD"]
    assert region["modes"] == {"walk": True, "bicycle": True, "car": True, "taxi": True, "transit": False}
    features = region["features"]
    assert features["elevation"] is True
    assert features["toll_prices"] is False and features["live_traffic"] is False and features["taxi_tariff"] is False
    assert body["meta"]["attribution"].startswith("Map data (c) OpenStreetMap")


def test_resolve_location_finds_the_capital_first(call):
    status, body = call("POST", "/v1/locations/resolve", {"query": "Andorra la Vella"})
    top = body["candidates"][0]
    assert status == 200 and top["name"] == "Andorra la Vella" and top["kind"] == "city"
    assert top["location_id"].startswith("loc_ad_") and top["confidence"] >= 0.9
    assert haversine_m(top["lat"], top["lon"], 42.5063, 1.5218) < 2000


def test_resolve_location_flags_ambiguous_names(call):
    status, body = call("POST", "/v1/locations/resolve", {"query": "Carrer Major"})
    assert status == 200 and body["needs_disambiguation"] is True and len(body["candidates"]) > 1


def test_resolve_location_near_bias_changes_order(call, places):
    _, far = call("POST", "/v1/locations/resolve", {"query": "Carrer Major", "near": places["pas"], "limit": 1})
    _, near = call("POST", "/v1/locations/resolve", {"query": "Carrer Major", "near": places["capital"], "limit": 1})
    assert "Pas de la Casa" in far["candidates"][0]["label"]
    assert far["candidates"][0]["location_id"] != near["candidates"][0]["location_id"]


def test_resolve_location_not_found_and_reverse(call):
    status, body = call("POST", "/v1/locations/resolve", {"query": "zzqxj nowhere"})
    assert status == 404 and body["error"]["code"] == "LOCATION_NOT_FOUND"
    status, body = call("POST", "/v1/locations/resolve", {"point": {"lat": 42.5063, "lon": 1.5218}})
    assert status == 200 and body["candidates"][0]["kind"] == "point" and "nearest" in body["candidates"][0]


def test_car_route_and_toll_avoidance(call, places):
    status, body = call("POST", "/v1/routes", {"origin": places["capital"], "destination": places["pas"], "mode": "car"})
    assert status == 200
    route = body["routes"][0]
    assert 20_000 < route["distance_m"] < 40_000 and 1200 < route["duration_s"] < 3600
    assert route["attributes"]["has_toll"] is True and route["attributes"]["traffic_model"] == "none"
    assert "NO_LIVE_TRAFFIC" in route["caveats"]
    assert body["meta"]["engine_ms"] > 0

    status, body = call("POST", "/v1/routes", {"origin": places["capital"], "destination": places["pas"], "mode": "car", "avoid": ["tolls"]})
    toll_free = body["routes"][0]
    assert status == 200 and toll_free["attributes"]["has_toll"] is False and body["unmet"] == []
    assert toll_free["distance_m"] > route["distance_m"]
    assert toll_free["route_id"] != route["route_id"]


def test_arrive_by_and_local_time_zone(call, places):
    request = {"origin": places["capital"], "destination": places["ordino"], "mode": "car", "time": {"type": "arrive_by", "local_datetime": "2026-11-20T09:00"}}
    _, body = call("POST", "/v1/routes", request)
    route = body["routes"][0]
    assert route["arrive_at"] == "2026-11-20T09:00:00+01:00"
    assert route["depart_at"] < route["arrive_at"] and route["depart_at"].endswith("+01:00")
    _, again = call("POST", "/v1/routes", request)
    assert again["routes"][0]["route_id"] == route["route_id"], "same request, same handle"


def test_route_details_recompute_geometry_and_maneuvers(call, places):
    _, body = call("POST", "/v1/routes", {"origin": places["capital"], "destination": places["encamp"], "mode": "bicycle", "language": "es-ES"})
    route = body["routes"][0]
    status, details = call("GET", f"/v1/routes/{route['route_id']}", query={"include": "maneuvers,geometry"})
    assert status == 200
    leg = details["route"]["legs"][0]
    assert details["route"]["distance_m"] == route["distance_m"] == leg["distance_m"]
    assert sum(m["distance_m"] for m in leg["maneuvers"]) == leg["distance_m"] or abs(sum(m["distance_m"] for m in leg["maneuvers"]) - leg["distance_m"]) < 50
    points = decode_polyline6(leg["geometry"]["encoded"])
    assert leg["geometry"]["format"] == "polyline6" and len(points) > 20
    assert all(42.4 < lat < 42.7 and 1.4 < lon < 1.8 for lat, lon in points)
    _, plain = call("GET", f"/v1/routes/{route['route_id']}")
    assert "maneuvers" not in plain["route"]["legs"][0] and "geometry" not in plain["route"]["legs"][0]



def test_routes_can_return_their_geometry_in_one_call(call, places):
    request = {"origin": places["capital"], "destination": places["encamp"], "mode": "car", "alternatives": 1, "include": ["geometry"]}
    status, body = call("POST", "/v1/routes", request)
    assert status == 200
    for route in body["routes"]:
        leg = route["legs"][0]
        assert leg["distance_m"] == route["distance_m"] and "maneuvers" not in leg
        points = decode_polyline6(leg["geometry"]["encoded"])
        assert leg["geometry"]["format"] == "polyline6" and len(points) > 20
    # The same line as the second call returns, and the stored route keeps only its summary.
    route_id = body["routes"][0]["route_id"]
    _, details = call("GET", f"/v1/routes/{route_id}", query={"include": "geometry"})
    assert details["route"]["legs"][0]["geometry"] == body["routes"][0]["legs"][0]["geometry"]
    _, plain = call("POST", "/v1/routes", {key: value for key, value in request.items() if key != "include"})
    assert all("legs" not in route for route in plain["routes"])
    status, bad = call("POST", "/v1/routes", {**request, "include": ["stops"]})
    assert status == 400 and bad["error"]["code"] == "INVALID_INPUT"

def test_via_points_and_alternatives(call, places):
    _, direct = call("POST", "/v1/routes", {"origin": places["capital"], "destination": places["ordino"], "mode": "car"})
    _, via = call("POST", "/v1/routes", {"origin": places["capital"], "destination": places["ordino"], "via": [places["encamp"]], "mode": "car"})
    assert via["routes"][0]["distance_m"] > direct["routes"][0]["distance_m"]
    _, details = call("GET", f"/v1/routes/{via['routes'][0]['route_id']}")
    assert len(details["route"]["legs"]) == 2
    _, alternatives = call("POST", "/v1/routes", {"origin": places["capital"], "destination": places["pas"], "mode": "walk", "alternatives": 2})
    ids = [route["route_id"] for route in alternatives["routes"]]
    assert len(ids) == len(set(ids)) >= 1


def test_wheelchair_walk_reports_stairs_and_surface(call, places):
    _, body = call("POST", "/v1/routes", {"origin": places["capital"], "destination": {"lat": 42.5095, "lon": 1.5392}, "mode": "walk", "wheelchair": True, "avoid": ["stairs"]})
    route = body["routes"][0]
    assert route["attributes"]["has_stairs"] in (True, False) and "has_unpaved" in route["attributes"]
    assert "ACCESSIBILITY_BEST_EFFORT" in route["caveats"]
    assert route["walk_distance_m"] == route["distance_m"]


def test_matrix_matches_single_routes(call, places):
    status, body = call("POST", "/v1/matrix", {"origins": [places["capital"]], "destinations": [places["pas"], places["ordino"]], "mode": "car"})
    assert status == 200 and len(body["durations_s"]) == 1 and len(body["durations_s"][0]) == 2
    _, single = call("POST", "/v1/routes", {"origin": places["capital"], "destination": places["ordino"], "mode": "car"})
    assert abs(body["distances_m"][0][1] - single["routes"][0]["distance_m"]) < 300


def test_nearby_places_by_distance_and_travel_time(call, places):
    status, body = call("POST", "/v1/places/nearby", {"near": places["capital"], "categories": ["parking", "cafe"], "radius_m": 600, "limit": 5})
    assert status == 200 and 1 <= len(body["places"]) <= 5
    distances = [place["distance_m"] for place in body["places"]]
    assert distances == sorted(distances) and max(distances) <= 600
    assert all(place["category"] in ("parking", "cafe") and place["location_id"].startswith("loc_ad_") for place in body["places"])

    _, timed = call("POST", "/v1/places/nearby", {"near": places["capital"], "categories": ["cafe"], "radius_m": 600, "limit": 3, "sort_by": "travel_time"})
    times = [place["travel_time_s"] for place in timed["places"]]
    assert times == sorted(times) and all(isinstance(value, int) for value in times)
    # A handle returned for a place can be routed to directly.
    status, route = call("POST", "/v1/routes", {"origin": places["capital"], "destination": {"location_id": timed["places"][0]["location_id"]}, "mode": "walk"})
    assert status == 200 and abs(route["routes"][0]["duration_s"] - times[0]) < 60


def test_places_along_a_route(call, places):
    _, body = call("POST", "/v1/routes", {"origin": places["capital"], "destination": places["pas"], "mode": "car"})
    route = body["routes"][0]
    status, along = call("POST", "/v1/places/nearby", {"along_route_id": route["route_id"], "categories": ["fuel"], "radius_m": 300, "limit": 5})
    assert status == 200 and along["places"]
    positions = [place["along_m"] for place in along["places"]]
    assert positions == sorted(positions) and positions[-1] <= route["distance_m"] + 100
    assert all(place["distance_m"] <= 300 for place in along["places"])


def test_nearby_requires_exactly_one_anchor(call, places):
    status, body = call("POST", "/v1/places/nearby", {"categories": ["cafe"]})
    assert status == 400 and body["error"]["code"] == "INVALID_INPUT"


def test_elevation_profile_climbs_to_ordino(call, places):
    _, body = call("POST", "/v1/routes", {"origin": places["capital"], "destination": places["ordino"], "mode": "bicycle"})
    status, profile = call("POST", "/v1/elevation/profile", {"route_id": body["routes"][0]["route_id"], "max_points": 10})
    assert status == 200
    assert profile["total_ascent_m"] > 150 and profile["total_ascent_m"] > profile["total_descent_m"]
    assert 900 < profile["min_elevation_m"] < profile["max_elevation_m"] < 1600
    assert len(profile["profile"]) == 10 and profile["profile"][0][0] == 0
    assert profile["warnings"][0]["code"] == "ELEVATION_APPROXIMATE"


def test_costs_with_and_without_tariffs(call, places, bare_app):
    request = {"origin": places["capital"], "destination": places["ordino"], "mode": "taxi"}
    _, body = call("POST", "/v1/routes", request)
    route = body["routes"][0]
    _, costs = call("POST", "/v1/costs/estimate", {"route_ids": [route["route_id"]]})
    cost = costs["costs"][0]
    expected = 3.0 + 1.2 * route["distance_m"] / 1000 + 0.4 * route["duration_s"] / 60
    assert abs(cost["total"]["point"] - expected) < 0.02 and cost["total"]["min"] < cost["total"]["point"] < cost["total"]["max"]
    assert cost["components"][0]["confidence"] == "estimated" and cost["currency"] == "EUR"

    _, body = call("POST", "/v1/routes", request, target=bare_app)
    _, costs = call("POST", "/v1/costs/estimate", {"route_ids": [body["routes"][0]["route_id"]]}, target=bare_app)
    assert costs["costs"][0]["total"]["point"] is None and costs["costs"][0]["completeness"] == "unknown"
    assert costs["combined"]["total"]["point"] is None


def test_transport_options_prunes_long_walks(call, places):
    status, body = call("POST", "/v1/transport-options", {"origin": places["capital"], "destination": places["pas"]})
    assert status == 200
    modes = {option["mode_label"] for option in body["options"]}
    assert {"car", "taxi"} <= modes and "walk" not in modes
    pruned = {item["mode_label"]: item for item in body["unavailable"]}
    assert pruned["walk"]["reason_code"] == "PRUNED_TOO_FAR" and pruned["walk"]["duration_s"] > 90 * 60


def test_plan_journey_ranks_costs_and_explains(call, places):
    status, body = call("POST", "/v1/journeys/plan", {"origin": places["capital"], "destination": places["ordino"], "max_options": 5})
    assert status == 200
    options = body["options"]
    assert [option["rank"] for option in options] == list(range(1, len(options) + 1))
    scores = [option["generalized_minutes"] for option in options]
    assert scores == sorted(scores)
    assert options[0]["reason_codes"][0] == "LOWEST_GENERALIZED_COST"
    by_mode = {option["mode_label"]: option for option in options}
    assert by_mode["car"]["cost"]["completeness"] == "partial" and "COST_PARTIAL" in by_mode["car"]["caveats"]
    assert by_mode["taxi"]["cost"]["completeness"] == "complete" and by_mode["bicycle"]["cost"]["point"] == 0
    assert by_mode["taxi"]["generalized_minutes"] > by_mode["car"]["generalized_minutes"]
    assert {"mode_label": "transit", "reason_code": "NOT_CONFIGURED"}.items() <= next(u for u in body["unavailable"] if u["mode_label"] == "transit").items()
    assert body["scoring_profile"] == "balanced@1"
    # Every option is a stored route that can be fetched again.
    for option in options:
        status, details = call("GET", f"/v1/routes/{option['route_id']}")
        assert status == 200 and details["route"]["duration_s"] == option["duration_s"]


def test_plan_journey_applies_hard_constraints(call, places):
    preferences = {"avoid": ["tolls"], "exclude_modes": ["taxi"], "limits": {"max_duration_min": 60}}
    _, body = call("POST", "/v1/journeys/plan", {"origin": places["capital"], "destination": places["pas"], "preferences": preferences, "max_options": 5})
    assert all(option["mode_label"] != "taxi" and option["attributes"]["has_toll"] is False for option in body["options"])
    assert all(option["duration_s"] <= 3600 for option in body["options"])
    reasons = {item["mode_label"]: item["reason_code"] for item in body["unavailable"]}
    assert reasons["taxi"] == "EXCLUDED_BY_REQUEST"


def test_plan_journey_enforces_max_cost_even_when_cost_is_not_returned(call, places):
    request = {"origin": places["capital"], "destination": places["ordino"], "preferences": {"limits": {"max_cost": 0}}, "include": ["weather"], "max_options": 5}
    status, body = call("POST", "/v1/journeys/plan", request)
    assert status == 200
    assert all(option["mode_label"] not in ("car", "taxi") and "cost" not in option for option in body["options"])
    violations = {item["mode_label"]: item["violated"] for item in body["unavailable"] if item["reason_code"] == "VIOLATES_CONSTRAINT"}
    assert violations["car"] == ["LIMIT:max_cost"] and violations["taxi"] == ["LIMIT:max_cost"]


def test_validate_costs_the_route_for_the_stated_vehicle(call, places):
    _, body = call("POST", "/v1/routes", {"origin": places["capital"], "destination": places["pas"], "mode": "car"})
    route_id = body["routes"][0]["route_id"]
    _, costs = call("POST", "/v1/costs/estimate", {"route_ids": [route_id]})
    limits = {"max_cost": costs["costs"][0]["total"]["point"] * 1.5}

    def constraint_status(preferences):
        _, verdict = call("POST", "/v1/routes/validate", {"route_id": route_id, "preferences": preferences})
        return next(check for check in verdict["checks"] if check["check"] == "constraints")["status"]

    assert constraint_status({"limits": limits}) == "unknown", "default car is under the limit; parking is unknown"
    assert constraint_status({"limits": limits, "vehicle": {"consumption_per_100km": 60}}) == "fail"


def test_rank_and_validate_existing_routes(call, places):
    _, tolled = call("POST", "/v1/routes", {"origin": places["capital"], "destination": places["pas"], "mode": "car"})
    _, free = call("POST", "/v1/routes", {"origin": places["capital"], "destination": places["pas"], "mode": "car", "avoid": ["tolls"]})
    ids = [tolled["routes"][0]["route_id"], free["routes"][0]["route_id"]]
    _, ranked = call("POST", "/v1/routes/rank", {"route_ids": ids, "preferences": {"priorities": ["fastest"]}})
    assert ranked["ranking"][0]["route_id"] == ids[0] and "FASTEST" in ranked["ranking"][0]["reason_codes"]
    _, ranked = call("POST", "/v1/routes/rank", {"route_ids": ids, "preferences": {"avoid": ["tolls"]}})
    assert [entry["route_id"] for entry in ranked["ranking"]] == [ids[1]] and ranked["excluded"][0]["violated"] == ["AVOID:tolls"]

    _, verdict = call("POST", "/v1/routes/validate", {"route_id": ids[0], "preferences": {"avoid": ["tolls"]}})
    assert verdict["valid"] is False and next(c for c in verdict["checks"] if c["check"] == "constraints")["status"] == "fail"
    _, verdict = call("POST", "/v1/routes/validate", {"route_id": ids[1], "preferences": {"avoid": ["tolls"]}})
    assert verdict["valid"] is True


def test_optimize_reports_applied_parameters_and_unmet_preferences(call, places):
    request = {"origin": places["capital"], "destination": places["ordino"], "modes": ["bicycle", "car"], "preferences": {"priorities": ["scenic"]}}
    status, body = call("POST", "/v1/routes/optimize", request)
    assert status == 200
    bicycle = next(c for c in body["candidates"] if c["mode_label"] == "bicycle")
    assert bicycle["applied"] == {"engine": "valhalla", "costing": "bicycle", "options": {"use_roads": 0.1}}
    assert "SCENIC_IS_PROXY" in bicycle["caveats"]
    assert set(bicycle["compared_to_baseline"]) == {"baseline_route_id", "duration_delta_s", "distance_delta_m"}
    assert any(item["preference"] == "scenic" for item in body["unmet_preferences"])


def test_impossible_calendar_time_is_a_400(call, places):
    request = {"origin": places["capital"], "destination": places["ordino"], "mode": "car", "time": {"type": "depart_at", "local_datetime": "2026-02-30T25:00"}}
    status, body = call("POST", "/v1/routes", request)
    assert status == 400 and body["error"]["code"] == "INVALID_INPUT"
    assert [field["field"] for field in body["error"]["details"]["fields"]] == ["time.local_datetime"]


def test_compact_view_has_display_units_and_no_coordinates(call, places):
    _, body = call("POST", "/v1/journeys/plan", {"origin": places["capital"], "destination": places["pas"]}, query={"view": "compact"})
    text = json.dumps(body)
    assert "meta" not in body and '"lat"' not in text and "duration_s" not in text and "expires_at" not in text
    car = next(option for option in body["options"] if option["mode_label"] == "car")
    assert isinstance(car["duration_min"], int) and isinstance(car["distance_km"], float)
    assert len(car["depart_at"]) == len("2026-11-16 08:00") and "T" not in car["depart_at"]


def test_errors_are_explicit(call, places):
    status, body = call("POST", "/v1/routes", {"origin": {"lat": 48.85, "lon": 2.35}, "destination": places["pas"], "mode": "car"})
    assert status == 422 and body["error"]["code"] == "OUT_OF_COVERAGE" and body["ok"] is False
    status, body = call("POST", "/v1/routes", {"origin": {"location_id": "loc_ad_aaaaaaaaaaaaaaaaaaaaa"}, "destination": places["pas"], "mode": "car"})
    assert status == 404 and body["error"]["code"] == "UNKNOWN_HANDLE"
    status, body = call("POST", "/v1/routes", {"origin": places["capital"], "mode": "plane", "surprise": 1})
    assert status == 400 and {field["field"] for field in body["error"]["details"]["fields"]} == {"destination", "mode", "surprise"}
    status, body = call("POST", "/v1/routes", {"origin": {"location_id": places["capital"]["location_id"], "lat": 1, "lon": 2}, "destination": places["pas"], "mode": "car"})
    assert status == 400
    status, body = call("GET", "/v1/routes/rt_ad_aaaaaaaaaaaaaaaaaaaa")
    assert status == 410 and body["error"]["code"] == "ROUTE_EXPIRED"
    status, body = call("GET", "/v1/routes/not-a-handle")
    assert status == 400
    status, body = call("GET", "/v1/unknown")
    assert status == 404 and body["error"]["code"] == "NOT_FOUND"
    status, body = call("POST", "/v1/routes/multimodal", {"origin": places["capital"], "destination": places["pas"]})
    assert status == 422 and body["error"]["code"] == "MODE_NOT_AVAILABLE"
    status, body = call("POST", "/v1/weather/route", {"route_ids": ["rt_ad_aaaaaaaaaaaaaaaaaaaa"]})
    assert status == 422 and body["error"]["code"] == "MODE_NOT_AVAILABLE"


def test_route_expires_when_map_data_changes(call, places, app):
    _, body = call("POST", "/v1/routes", {"origin": places["capital"], "destination": places["encamp"], "mode": "car"})
    route_id = body["routes"][0]["route_id"]
    original = app.settings.manifest["data_version"]
    try:
        app.settings.manifest["data_version"] = {"osm": "2099-01-01"}
        status, body = call("GET", f"/v1/routes/{route_id}")
        assert status == 410 and "rebuilt" in body["error"]["message"]
    finally:
        app.settings.manifest["data_version"] = original
