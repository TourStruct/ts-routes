"""Decision engine: cost estimation, hard-constraint filtering and generalized-cost ranking.

Everything here is deterministic arithmetic over facts returned by the routing engine and
tariffs supplied in the region configuration. No amount is ever guessed: a missing tariff
produces a component with amount null and confidence "unavailable".
"""

from __future__ import annotations

PROFILE_VERSION = 1

BASE_COEFFICIENTS = {
    "k_vehicle": {"car": 1.0, "taxi": 1.0, "transit": 1.0},
    "k_walk": 2.0,
    "k_cycle": 1.5,
    "k_wait": 1.5,
    "transfer_penalty_min": 8.0,
    "k_weather": 1.0,
    "value_of_time_factor": 1.0,
    "score_money": True,
}

# What each soft priority changes. Applied so that the first-listed priority wins conflicts.
PRIORITY_OVERRIDES = {
    "fastest": {"k_walk": 1.0, "k_cycle": 1.0, "k_wait": 1.0, "transfer_penalty_min": 0.0, "score_money": False},
    "cheapest": {"value_of_time_factor": 0.3},
    "least_walking": {"k_walk": 5.0},
    "fewest_transfers": {"transfer_penalty_min": 20.0},
    "public_transport_preferred": {"k_vehicle": {"car": 1.5, "taxi": 1.5, "transit": 1.0}},
    "cycling_preferred": {"k_cycle": 0.8},
    "scenic": {},
}


def coefficients_for(preferences: dict) -> tuple[dict, str]:
    coefficients = {key: (dict(value) if isinstance(value, dict) else value) for key, value in BASE_COEFFICIENTS.items()}
    priorities = preferences.get("priorities") or []
    for priority in reversed(priorities):
        for key, value in PRIORITY_OVERRIDES[priority].items():
            coefficients[key] = dict(value) if isinstance(value, dict) else value
    traveller = preferences.get("traveller") or {}
    if traveller.get("with_children"):
        coefficients["k_walk"] = max(coefficients["k_walk"], 3.0)
        coefficients["transfer_penalty_min"] = max(coefficients["transfer_penalty_min"], 15.0)
    if traveller.get("heavy_luggage"):
        coefficients["k_walk"] = max(coefficients["k_walk"], 4.0)
        coefficients["transfer_penalty_min"] = max(coefficients["transfer_penalty_min"], 15.0)
    if traveller.get("wheelchair"):
        coefficients["k_walk"] = max(coefficients["k_walk"], 3.0)
    name = "+".join(priorities) if priorities else "balanced"
    return coefficients, f"{name}@{PROFILE_VERSION}"


def _money(value: float) -> float:
    return round(value + 1e-9, 2)


def estimate_cost(summary: dict, tariffs: dict, currency: str, adults: int = 1, children: int = 0, fuel_type: str | None = None, consumption: float | None = None) -> dict:
    """Cost one route. Returns total, completeness and the components with their basis."""
    mode = summary["mode_label"]
    distance_km = (summary["distance_m"] or 0) / 1000
    components: list[dict] = []
    low = high = None

    if mode in ("walk", "bicycle"):
        components.append({"type": "none", "amount": 0.0, "basis": "No fare, fuel or toll applies to this mode.", "confidence": "known"})
    elif mode == "car":
        fuel = fuel_type or "petrol"
        price_key = {"petrol": "petrol_per_litre", "hybrid": "petrol_per_litre", "diesel": "diesel_per_litre", "electric": "electricity_per_kwh"}[fuel]
        price = (tariffs.get("fuel") or {}).get(price_key)
        rate = consumption or (tariffs.get("consumption_per_100km") or {}).get(fuel)
        unit = "kWh" if fuel == "electric" else "L"
        if price is None or rate is None:
            components.append({"type": "fuel", "amount": None, "basis": f"No {fuel} price is configured for this region.", "confidence": "unavailable"})
        else:
            source = "stated by caller" if consumption else "region default"
            components.append(
                {
                    "type": "fuel",
                    "amount": _money(distance_km * rate / 100 * price),
                    "basis": f"{distance_km:.1f} km x {rate:g} {unit}/100km ({source}) x {price:g} {currency}/{unit} (region tariff)",
                    "confidence": "estimated",
                }
            )
        if summary["attributes"].get("has_toll"):
            components.append({"type": "tolls", "amount": None, "basis": "The route uses a toll road. Toll prices are not in OpenStreetMap.", "confidence": "unavailable"})
        else:
            components.append({"type": "tolls", "amount": 0.0, "basis": "The route uses no toll road.", "confidence": "known"})
        components.append({"type": "parking", "amount": None, "basis": "No parking price data.", "confidence": "unavailable"})
    elif mode == "taxi":
        taxi = tariffs.get("taxi")
        if not taxi:
            components.append({"type": "taxi_fare", "amount": None, "basis": "No taxi tariff is configured for this region.", "confidence": "unavailable"})
        else:
            fare = taxi["flag_fall"] + taxi["per_km"] * distance_km + taxi.get("per_minute", 0.0) * summary["duration_s"] / 60
            fare = max(fare, taxi.get("minimum_fare", 0.0))
            spread = taxi.get("range_pct", 20) / 100
            low, high = _money(fare * (1 - spread)), _money(fare * (1 + spread))
            as_of = f", tariff as of {taxi['as_of']}" if taxi.get("as_of") else ""
            components.append(
                {
                    "type": "taxi_fare",
                    "amount": _money(fare),
                    "basis": f"flag fall + {distance_km:.1f} km + {summary['duration_s'] / 60:.0f} min at the region tariff{as_of}; one vehicle for the party",
                    "confidence": "estimated",
                }
            )
            if summary["attributes"].get("has_toll"):
                components.append({"type": "tolls", "amount": None, "basis": "The route uses a toll road. Toll prices are not in OpenStreetMap.", "confidence": "unavailable"})
    elif mode == "transit":
        fare = summary.get("fare")
        if fare and fare.get("amount") is not None and fare.get("currency") == currency:
            people = adults + children
            components.append(
                {
                    "type": "transit_fare",
                    "amount": _money(fare["amount"] * people),
                    "basis": f"{fare['amount']:g} {currency} per person from the transit provider x {people}; child fares are not modelled",
                    "confidence": "published" if children == 0 else "estimated",
                }
            )
        else:
            components.append({"type": "transit_fare", "amount": None, "basis": "The transit provider returned no fare for this itinerary.", "confidence": "unavailable"})

    known = [c["amount"] for c in components if c["amount"] is not None]
    missing = [c for c in components if c["amount"] is None]
    # A total made only of known zeros next to missing components would read as "free"; report unknown instead.
    if not known or (missing and sum(known) == 0):
        completeness, total = "unknown", {"point": None, "min": None, "max": None}
    else:
        point = _money(sum(known))
        completeness = "partial" if missing else "complete"
        if low is not None:
            others = point - next(c["amount"] for c in components if c["type"] == "taxi_fare")
            total = {"point": point, "min": _money(low + others), "max": _money(high + others)}
        else:
            total = {"point": point, "min": point, "max": point}
    return {"route_id": summary["route_id"], "currency": currency, "total": total, "completeness": completeness, "components": components}


def combine_costs(costs: list[dict], summaries: list[dict], currency: str) -> dict:
    completeness = "complete"
    if any(cost["completeness"] == "unknown" for cost in costs):
        completeness = "unknown"
    elif any(cost["completeness"] == "partial" for cost in costs):
        completeness = "partial"
    if completeness == "unknown":
        total = {"point": None, "min": None, "max": None}
    else:
        total = {key: _money(sum(cost["total"][key] for cost in costs)) for key in ("point", "min", "max")}
    return {
        "currency": currency,
        "total": total,
        "completeness": completeness,
        "duration_s": sum(s["duration_s"] for s in summaries),
        "distance_m": None if any(s["distance_m"] is None for s in summaries) else sum(s["distance_m"] for s in summaries),
    }


def time_components(summary: dict) -> dict:
    """Split a route's duration into in-vehicle, walking, cycling and waiting minutes."""
    mode = summary["mode_label"]
    minutes = summary["duration_s"] / 60
    parts = {"in_vehicle": 0.0, "walk": 0.0, "cycle": 0.0, "wait": 0.0}
    if mode == "walk":
        parts["walk"] = minutes
    elif mode == "bicycle":
        parts["cycle"] = minutes
    elif mode in ("car", "taxi"):
        parts["in_vehicle"] = minutes
    else:
        parts["walk"] = summary.get("walk_duration_s", 0) / 60
        parts["wait"] = summary.get("wait_duration_s", 0) / 60
        parts["in_vehicle"] = max(0.0, minutes - parts["walk"] - parts["wait"])
    return parts


def violations(summary: dict, cost: dict | None, preferences: dict) -> tuple[list[str], list[str]]:
    """Hard-constraint check. Returns (violated, unverifiable)."""
    violated: list[str] = []
    unverified: list[str] = []
    limits = preferences.get("limits") or {}
    attributes = summary.get("attributes", {})
    if summary["mode_label"] in (preferences.get("exclude_modes") or []):
        violated.append("EXCLUDED_MODE")
    if limits.get("max_walk_m") is not None and summary.get("walk_distance_m", 0) > limits["max_walk_m"]:
        violated.append("LIMIT:max_walk_m")
    if limits.get("max_transfers") is not None and summary.get("transfers", 0) > limits["max_transfers"]:
        violated.append("LIMIT:max_transfers")
    if limits.get("max_duration_min") is not None and summary["duration_s"] > limits["max_duration_min"] * 60:
        violated.append("LIMIT:max_duration_min")
    if limits.get("max_cost") is not None:
        if cost is None or cost["completeness"] == "unknown":
            unverified.append("LIMIT:max_cost")
        elif cost["total"]["point"] > limits["max_cost"]:
            violated.append("LIMIT:max_cost")
        elif cost["completeness"] == "partial":
            unverified.append("LIMIT:max_cost")
    flags = {"tolls": "has_toll", "ferries": "has_ferry", "motorways": "has_motorway", "stairs": "has_stairs", "unpaved": "has_unpaved"}
    for avoid in preferences.get("avoid") or []:
        if summary["mode_label"] == "transit" and avoid in ("tolls", "motorways", "unpaved"):
            continue
        value = attributes.get(flags[avoid])
        if value is True:
            violated.append(f"AVOID:{avoid}")
        elif value is None:
            unverified.append(f"AVOID:{avoid}")
    vehicle = preferences.get("vehicle") or {}
    if summary["mode_label"] == "car" and vehicle.get("fuel_type") == "electric" and vehicle.get("ev_range_km") and summary["distance_m"] / 1000 > vehicle["ev_range_km"] * 0.8:
        violated.append("EXCEEDS_EV_RANGE")
    return violated, unverified


def rank(summaries: list[dict], costs: dict[str, dict], preferences: dict, value_of_time_per_hour: float | None, weather: dict[str, dict] | None = None) -> dict:
    """Order routes by generalized cost in equivalent minutes under the preference profile."""
    coefficients, profile = coefficients_for(preferences)
    weather = weather or {}
    money_scored = bool(coefficients["score_money"] and value_of_time_per_hour)
    per_minute = (value_of_time_per_hour * coefficients["value_of_time_factor"] / 60) if money_scored else None

    eligible, excluded = [], []
    for summary in summaries:
        cost = costs.get(summary["route_id"])
        violated, unverified = violations(summary, cost, preferences)
        if violated:
            excluded.append({"route_id": summary["route_id"], "mode_label": summary["mode_label"], "violated": violated})
            continue
        parts = time_components(summary)
        mode = summary["mode_label"]
        k_vehicle = coefficients["k_vehicle"].get(mode, 1.0)
        breakdown = {
            "in_vehicle": round(parts["in_vehicle"] * k_vehicle, 1),
            "walk": round(parts["walk"] * coefficients["k_walk"], 1),
            "cycle": round(parts["cycle"] * coefficients["k_cycle"], 1),
            "wait": round(parts["wait"] * coefficients["k_wait"], 1),
            "transfers": round(summary.get("transfers", 0) * coefficients["transfer_penalty_min"], 1),
            "money": 0.0,
            "weather": 0.0,
        }
        caveats = list(summary.get("caveats", []))
        if per_minute and cost and cost["total"]["point"] is not None:
            breakdown["money"] = round(cost["total"]["point"] / per_minute, 1)
        if cost and cost["completeness"] != "complete":
            caveats.append("COST_UNKNOWN" if cost["completeness"] == "unknown" else "COST_PARTIAL")
        wet = (weather.get(summary["route_id"]) or {}).get("exposure", {}).get("wet_outdoor_minutes")
        if wet:
            breakdown["weather"] = round(wet * coefficients["k_weather"], 1)
        eligible.append(
            {
                "route_id": summary["route_id"],
                "mode_label": mode,
                "generalized_minutes": round(sum(breakdown.values()), 1),
                "breakdown": breakdown,
                "reason_codes": [],
                "caveats": sorted(set(caveats)),
                "unverified": unverified,
                "_summary": summary,
                "_cost": cost,
            }
        )

    # Exact ties go to the lower stated cost, then to a fixed mode order, so results are stable.
    mode_order = {"walk": 0, "bicycle": 1, "transit": 2, "car": 3, "taxi": 4}

    def stated_cost(item: dict) -> float:
        cost = item["_cost"]
        return cost["total"]["point"] if cost and cost["total"]["point"] is not None else float("inf")

    eligible.sort(key=lambda item: (item["generalized_minutes"], item["_summary"]["duration_s"], stated_cost(item), mode_order.get(item["mode_label"], 9), item["route_id"]))
    if eligible:
        eligible[0]["reason_codes"].append("LOWEST_GENERALIZED_COST")
        fastest = min(item["_summary"]["duration_s"] for item in eligible)
        for item in eligible:
            if item["_summary"]["duration_s"] == fastest:
                item["reason_codes"].append("FASTEST")
        walks = [item["_summary"].get("walk_distance_m", 0) for item in eligible]
        if len(eligible) > 1 and walks.count(min(walks)) == 1:
            eligible[walks.index(min(walks))]["reason_codes"].append("LEAST_WALKING")
        # "Cheapest" is only claimed when it is provable: a complete cost that no other option can undercut.
        complete = [item for item in eligible if item["_cost"] and item["_cost"]["completeness"] == "complete"]
        if complete and len(eligible) > 1:
            lowest = min(item["_cost"]["total"]["point"] for item in complete)
            everything_known = len(complete) == len(eligible)
            if everything_known or lowest == 0:
                for item in complete:
                    if item["_cost"]["total"]["point"] == lowest:
                        item["reason_codes"].append("CHEAPEST")
    for position, item in enumerate(eligible, start=1):
        item["rank"] = position
        del item["_summary"], item["_cost"]

    warnings = []
    priorities = preferences.get("priorities") or []
    if not money_scored and coefficients["score_money"]:
        warnings.append({"code": "MONEY_NOT_SCORED", "message": "No value of time is configured for this region, so cost does not influence the ranking."})
        if "cheapest" in priorities:
            warnings.append({"code": "PREFERENCE_NOT_APPLIED", "message": "'cheapest' could not be applied to the ranking; compare the cost fields directly."})
    return {"ranking": eligible, "excluded": excluded, "scoring_profile": profile, "coefficients": coefficients, "warnings": warnings}


def elevation_stats(samples: list[float], interval_m: float, max_points: int) -> dict:
    """Ascent, descent and steep sections from evenly spaced elevation samples.

    A 3 m hysteresis keeps terrain-model noise from inflating the totals.
    """
    if len(samples) < 2:
        return {"total_ascent_m": 0, "total_descent_m": 0, "min_elevation_m": None, "max_elevation_m": None, "max_grade_pct": 0.0, "steep_sections": [], "profile": []}
    threshold = 3.0
    ascent = descent = 0.0
    anchor = samples[0]
    for value in samples[1:]:
        delta = value - anchor
        if delta >= threshold:
            ascent += delta
            anchor = value
        elif delta <= -threshold:
            descent -= delta
            anchor = value

    window = max(1, round(120 / interval_m))
    grades = [(samples[i + window] - samples[i]) / (window * interval_m) * 100 for i in range(len(samples) - window)]
    max_grade = max((abs(g) for g in grades), default=0.0)

    # Steep sections: runs of consecutive windows at or above 6 % in one direction, at least 150 m long.
    steep: list[dict] = []
    run_start, run_sign = None, 0
    for index, grade in enumerate(grades + [0.0]):
        sign = (grade >= 6.0) - (grade <= -6.0)
        if sign != run_sign:
            if run_sign and run_start is not None:
                last = min(index - 1 + window, len(samples) - 1)
                # The last window can reach past the crest; trim steps that no longer climb (or drop).
                while last > run_start and (samples[last] - samples[last - 1]) * run_sign < 0.03 * interval_m:
                    last -= 1
                length = (last - run_start) * interval_m
                if length >= 150:
                    steep.append(
                        {
                            "start_m": round(run_start * interval_m),
                            "end_m": round(last * interval_m),
                            "avg_grade_pct": round((samples[last] - samples[run_start]) / length * 100, 1),
                        }
                    )
            run_start, run_sign = (index, sign) if sign else (None, 0)
    merged: list[dict] = []
    for section in steep:
        previous = merged[-1] if merged else None
        if previous and section["start_m"] <= previous["end_m"] and (section["avg_grade_pct"] > 0) == (previous["avg_grade_pct"] > 0):
            first, last = round(previous["start_m"] / interval_m), round(section["end_m"] / interval_m)
            previous["end_m"] = section["end_m"]
            previous["avg_grade_pct"] = round((samples[last] - samples[first]) / ((last - first) * interval_m) * 100, 1)
        else:
            merged.append(section)
    steep = sorted(sorted(merged, key=lambda item: item["start_m"] - item["end_m"])[:8], key=lambda item: item["start_m"])

    profile = []
    if max_points >= 2:
        step = (len(samples) - 1) / (min(max_points, len(samples)) - 1)
        indexes = sorted({round(i * step) for i in range(min(max_points, len(samples)))})
        profile = [[round(i * interval_m), round(samples[i], 1)] for i in indexes]
    return {
        "total_ascent_m": round(ascent),
        "total_descent_m": round(descent),
        "min_elevation_m": round(min(samples), 1),
        "max_elevation_m": round(max(samples), 1),
        "max_grade_pct": round(max_grade, 1),
        "steep_sections": steep,
        "profile": profile,
    }
