from tsroutes import decision

TARIFFS = {
    "value_of_time_per_hour": 30.0,
    "fuel": {"petrol_per_litre": 2.0, "diesel_per_litre": None, "electricity_per_kwh": 0.4},
    "consumption_per_100km": {"petrol": 7.5, "diesel": 6.0, "hybrid": 4.5, "electric": 17.0},
    "taxi": {"flag_fall": 3.6, "per_km": 2.0, "per_minute": 0.5, "minimum_fare": 8.0, "range_pct": 20},
}


def summary(route_id, mode, distance_m, duration_s, **extra):
    base = {
        "route_id": route_id,
        "mode_label": mode,
        "distance_m": distance_m,
        "duration_s": duration_s,
        "walk_distance_m": distance_m if mode == "walk" else 0,
        "transfers": 0,
        "attributes": {"has_toll": False, "has_ferry": False, "has_motorway": False},
        "caveats": [],
    }
    base.update(extra)
    return base


CAR = summary("rt_c", "car", 8400, 1260)
TAXI = summary("rt_x", "taxi", 8400, 1260)
BIKE = summary("rt_b", "bicycle", 8900, 2100)
WALK = summary("rt_w", "walk", 7900, 6000)
TRANSIT = summary("rt_t", "transit", None, 2100, walk_distance_m=560, walk_duration_s=480, wait_duration_s=240, transfers=1, fare=None, attributes={"has_ferry": False, "realtime": False, "wheelchair": "unknown"})


def cost(s, **kw):
    return decision.estimate_cost(s, TARIFFS, "AUD", **kw)


def test_car_cost_is_partial_because_parking_is_unknown():
    result = cost(CAR)
    fuel = next(c for c in result["components"] if c["type"] == "fuel")
    assert fuel["amount"] == 1.26 and fuel["confidence"] == "estimated"
    assert result["total"] == {"point": 1.26, "min": 1.26, "max": 1.26}
    assert result["completeness"] == "partial"
    assert next(c for c in result["components"] if c["type"] == "parking")["amount"] is None


def test_toll_road_cost_is_never_invented():
    tolled = dict(CAR, attributes={"has_toll": True, "has_ferry": False, "has_motorway": True})
    toll = next(c for c in cost(tolled)["components"] if c["type"] == "tolls")
    assert toll["amount"] is None and toll["confidence"] == "unavailable"


def test_missing_fuel_price_gives_unknown_not_zero():
    result = cost(CAR, fuel_type="diesel")
    assert result["completeness"] == "unknown" and result["total"]["point"] is None


def test_caller_consumption_overrides_default():
    fuel = next(c for c in cost(CAR, fuel_type="electric", consumption=20)["components"] if c["type"] == "fuel")
    assert fuel["amount"] == round(8.4 * 20 / 100 * 0.4, 2)
    assert "stated by caller" in fuel["basis"]


def test_taxi_fare_has_a_range():
    result = cost(TAXI)
    expected = 3.6 + 2.0 * 8.4 + 0.5 * 21
    assert result["total"]["point"] == round(expected, 2)
    assert result["total"]["min"] == round(expected * 0.8, 2) and result["total"]["max"] == round(expected * 1.2, 2)
    assert result["completeness"] == "complete"


def test_taxi_without_tariff_is_unavailable():
    result = decision.estimate_cost(TAXI, {}, "AUD")
    assert result["completeness"] == "unknown" and result["components"][0]["confidence"] == "unavailable"


def test_walk_and_bicycle_are_free_and_complete():
    assert cost(WALK)["total"]["point"] == 0 and cost(BIKE)["completeness"] == "complete"


def test_transit_fare_only_when_provider_gives_one():
    assert cost(TRANSIT)["completeness"] == "unknown"
    with_fare = dict(TRANSIT, fare={"amount": 4.2, "currency": "AUD"})
    assert cost(with_fare, adults=2)["total"]["point"] == 8.4
    other_currency = dict(TRANSIT, fare={"amount": 4.2, "currency": "EUR"})
    assert cost(other_currency)["completeness"] == "unknown"


def test_combined_total_is_null_when_any_part_is_unknown():
    costs = [cost(TAXI), cost(TRANSIT)]
    combined = decision.combine_costs(costs, [TAXI, TRANSIT], "AUD")
    assert combined["total"]["point"] is None and combined["completeness"] == "unknown"
    assert combined["duration_s"] == 3360 and combined["distance_m"] is None
    combined = decision.combine_costs([cost(TAXI), cost(BIKE)], [TAXI, BIKE], "AUD")
    assert combined["total"]["point"] == cost(TAXI)["total"]["point"] and combined["distance_m"] == 17300


def rank(summaries, preferences=None, vot=30.0):
    costs = {s["route_id"]: cost(s) for s in summaries}
    return decision.rank(summaries, costs, preferences or {}, vot)


def test_balanced_generalized_cost_matches_hand_calculation():
    result = rank([CAR, TAXI, BIKE, TRANSIT])
    by_id = {entry["route_id"]: entry for entry in result["ranking"]}
    # car: 21 min in vehicle + 1.26 / (30/60) = 2.5 money minutes
    assert by_id["rt_c"]["generalized_minutes"] == 23.5
    # bicycle: 35 min x 1.5
    assert by_id["rt_b"]["generalized_minutes"] == 52.5
    # transit: 23 in vehicle + 8 walk x 2 + 4 wait x 1.5 + 1 transfer x 8, fare unknown
    assert by_id["rt_t"]["breakdown"] == {"in_vehicle": 23.0, "walk": 16.0, "cycle": 0.0, "wait": 6.0, "transfers": 8.0, "money": 0.0, "weather": 0.0}
    assert by_id["rt_t"]["generalized_minutes"] == 53.0
    assert [entry["route_id"] for entry in result["ranking"]] == ["rt_c", "rt_b", "rt_t", "rt_x"]
    assert result["scoring_profile"] == "balanced@1"


def test_cheapest_is_only_claimed_when_provable():
    result = rank([CAR, TAXI, TRANSIT])
    assert not any("CHEAPEST" in entry["reason_codes"] for entry in result["ranking"]), "unknown transit fare makes cheapest undecidable"
    result = rank([CAR, TAXI, BIKE, TRANSIT])
    cheapest = [entry["route_id"] for entry in result["ranking"] if "CHEAPEST" in entry["reason_codes"]]
    assert cheapest == ["rt_b"], "a free option is cheapest whatever the unknowns"
    assert "COST_UNKNOWN" in next(e for e in result["ranking"] if e["route_id"] == "rt_t")["caveats"]


def test_hard_constraints_exclude_rather_than_down_rank():
    result = rank([CAR, TAXI, BIKE, WALK, TRANSIT], {"limits": {"max_walk_m": 800, "max_transfers": 0}, "exclude_modes": ["taxi"]})
    excluded = {entry["route_id"]: entry["violated"] for entry in result["excluded"]}
    assert excluded == {"rt_x": ["EXCLUDED_MODE"], "rt_w": ["LIMIT:max_walk_m"], "rt_t": ["LIMIT:max_transfers"]}
    assert [entry["route_id"] for entry in result["ranking"]] == ["rt_c", "rt_b"]


def test_avoid_tolls_excludes_tolled_route_and_flags_unverifiable_stairs():
    tolled = dict(CAR, route_id="rt_toll", attributes={"has_toll": True, "has_ferry": False, "has_motorway": False})
    result = rank([tolled, WALK], {"avoid": ["tolls", "stairs"]})
    assert result["excluded"] == [{"route_id": "rt_toll", "mode_label": "car", "violated": ["AVOID:tolls"]}]
    assert result["ranking"][0]["unverified"] == ["AVOID:stairs"]


def test_max_cost_is_unverifiable_when_cost_is_unknown():
    violated, unverified = decision.violations(TRANSIT, cost(TRANSIT), {"limits": {"max_cost": 5}})
    assert violated == [] and unverified == ["LIMIT:max_cost"]
    violated, _ = decision.violations(TAXI, cost(TAXI), {"limits": {"max_cost": 5}})
    assert violated == ["LIMIT:max_cost"]


def test_priorities_change_coefficients_first_one_wins():
    coefficients, profile = decision.coefficients_for({"priorities": ["least_walking", "fastest"]})
    assert coefficients["k_walk"] == 5.0 and coefficients["transfer_penalty_min"] == 0.0 and profile == "least_walking+fastest@1"
    coefficients, _ = decision.coefficients_for({"priorities": ["public_transport_preferred"], "traveller": {"with_children": True}})
    assert coefficients["k_vehicle"]["car"] == 1.5 and coefficients["k_walk"] == 3.0 and coefficients["transfer_penalty_min"] == 15.0
    assert decision.BASE_COEFFICIENTS["k_vehicle"]["car"] == 1.0, "base table must not be mutated"


def test_soft_preference_does_not_force_an_outcome():
    result = rank([CAR, TRANSIT], {"priorities": ["public_transport_preferred"]})
    assert result["ranking"][0]["route_id"] == "rt_c"
    assert result["ranking"][0]["breakdown"]["in_vehicle"] == 31.5


def test_without_value_of_time_money_is_not_scored_and_says_so():
    result = rank([CAR, TAXI], {"priorities": ["cheapest"]}, vot=None)
    codes = [warning["code"] for warning in result["warnings"]]
    assert codes == ["MONEY_NOT_SCORED", "PREFERENCE_NOT_APPLIED"]
    assert all(entry["breakdown"]["money"] == 0 for entry in result["ranking"])
    assert result["ranking"][0]["route_id"] == "rt_c", "exact ties resolve to the lower stated cost"


def test_weather_penalty_uses_wet_outdoor_minutes():
    costs = {s["route_id"]: cost(s) for s in (CAR, BIKE)}
    weather = {"rt_b": {"exposure": {"outdoor_minutes": 35, "wet_outdoor_minutes": 35}}}
    result = decision.rank([CAR, BIKE], costs, {}, 30.0, weather)
    assert next(e for e in result["ranking"] if e["route_id"] == "rt_b")["breakdown"]["weather"] == 35.0


def test_ev_range_flag():
    long_drive = summary("rt_long", "car", 260_000, 9000)
    violated, _ = decision.violations(long_drive, None, {"vehicle": {"fuel_type": "electric", "ev_range_km": 300}})
    assert violated == ["EXCEEDS_EV_RANGE"]
    violated, _ = decision.violations(long_drive, None, {"vehicle": {"fuel_type": "petrol", "ev_range_km": 300}})
    assert violated == []


def test_elevation_stats_on_a_simple_hill():
    samples = [100 + i * 3 for i in range(21)] + [160 - i * 1.5 for i in range(1, 21)]
    stats = decision.elevation_stats(samples, 30, 5)
    assert stats["total_ascent_m"] == 60 and stats["total_descent_m"] == 30
    assert stats["max_elevation_m"] == 160 and stats["min_elevation_m"] == 100
    assert stats["max_grade_pct"] == 10.0
    assert stats["steep_sections"] == [{"start_m": 0, "end_m": 600, "avg_grade_pct": 10.0}]
    assert len(stats["profile"]) == 5 and stats["profile"][0] == [0, 100] and stats["profile"][-1] == [1200, 130.0]


def test_elevation_noise_below_threshold_is_ignored():
    samples = [100, 101, 100, 102, 100, 101, 100, 99, 100]
    stats = decision.elevation_stats(samples, 30, 0)
    assert stats["total_ascent_m"] == 0 and stats["total_descent_m"] == 0 and stats["profile"] == []
