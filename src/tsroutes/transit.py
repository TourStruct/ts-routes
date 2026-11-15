"""Optional public-transport adapter for a MOTIS 2 compatible server (API v6 `plan`).

A timetable router cannot run inside Lambda next to the street engine, so transit is delegated
to a server you point the function at: your own MOTIS instance, or a community service whose
usage policy you meet. When no server is configured the mode is reported as not available.
All times, lines, stops and fares are copied from the provider's response.
"""

from __future__ import annotations

import datetime as dt

from .errors import ApiError
from .http import get_json

STREET_LEG_MODES = {"WALK": "walk", "BIKE": "bicycle", "CAR": "car", "CAR_PARKING": "car", "CAR_DROPOFF": "car", "RENTAL": "rental", "ODM": "taxi", "FLEX": "flex"}


def _parse(value: str) -> dt.datetime:
    return dt.datetime.fromisoformat(value.replace("Z", "+00:00"))


def _fare(itinerary: dict) -> tuple[dict | None, str | None]:
    """Total fare only when the provider leaves no choice between products; otherwise unknown."""
    transfers = itinerary.get("fareTransfers")
    if not transfers:
        return None, None
    total, currency = 0.0, None
    for transfer in transfers:
        if transfer.get("transferProducts"):
            return None, "The provider returned transfer fare products that need a ticket choice."
        for leg_options in transfer.get("effectiveFareLegProducts", []):
            for products in leg_options:
                if len(products) != 1:
                    return None, "The provider returned several ticket options; no single fare can be stated."
                product = products[0]
                if currency not in (None, product["currency"]):
                    return None, "Fares are in mixed currencies."
                currency = product["currency"]
                total += product["amount"]
    if currency is None:
        return None, None
    return {"amount": round(total, 2), "currency": currency, "basis": "provider fare products"}, None


def normalise(itinerary: dict, zone) -> dict:
    start, end = _parse(itinerary["startTime"]).astimezone(zone), _parse(itinerary["endTime"]).astimezone(zone)
    legs = []
    walk_m = walk_s = moving_s = 0
    has_ferry = realtime = False
    accessible: list[str | None] = []
    for leg in itinerary["legs"]:
        raw_mode = leg["mode"]
        is_street = raw_mode in STREET_LEG_MODES
        mode = STREET_LEG_MODES.get(raw_mode, raw_mode.lower())
        leg_start, leg_end = _parse(leg["startTime"]).astimezone(zone), _parse(leg["endTime"]).astimezone(zone)
        duration = int(leg.get("duration", (leg_end - leg_start).total_seconds()))
        item = {
            "mode": mode,
            "from": leg["from"].get("name"),
            "to": leg["to"].get("name"),
            "depart_at": leg_start.isoformat(timespec="seconds"),
            "arrive_at": leg_end.isoformat(timespec="seconds"),
            "duration_s": duration,
        }
        if leg.get("distance") is not None:
            item["distance_m"] = round(leg["distance"])
        moving_s += duration
        if mode == "walk":
            walk_s += duration
            walk_m += round(leg.get("distance") or 0)
        if not is_street:
            item["line"] = leg.get("displayName") or leg.get("routeShortName") or leg.get("routeLongName")
            item["headsign"] = leg.get("headsign")
            item["agency"] = leg.get("agencyName")
            item["realtime"] = bool(leg.get("realTime"))
            item["cancelled"] = bool(leg.get("cancelled"))
            item["stops"] = [
                {"name": stop.get("name"), "arrive_at": _parse(stop["arrival"]).astimezone(zone).isoformat(timespec="seconds") if stop.get("arrival") else None}
                for stop in leg.get("intermediateStops", [])
            ]
            realtime = realtime or item["realtime"]
            has_ferry = has_ferry or raw_mode == "FERRY"
            accessible.append(leg.get("wheelchairAccessible"))
        legs.append({key: value for key, value in item.items() if value is not None})

    duration_s = int(itinerary["duration"])
    if accessible and all(value == "ACCESSIBLE" for value in accessible):
        wheelchair = "accessible"
    elif any(value == "NOT_ACCESSIBLE" for value in accessible):
        wheelchair = "not_accessible"
    else:
        wheelchair = "unknown"
    fare, fare_note = _fare(itinerary)
    caveats = [] if realtime else ["TIMETABLE_ONLY"]
    if wheelchair == "unknown":
        caveats.append("ACCESSIBILITY_UNKNOWN")
    summary = {
        "mode_label": "transit",
        # The provider reports distance for street legs only, so no total distance is stated.
        "distance_m": None,
        "duration_s": duration_s,
        "depart_at": start.isoformat(timespec="seconds"),
        "arrive_at": end.isoformat(timespec="seconds"),
        "walk_distance_m": walk_m,
        "walk_duration_s": walk_s,
        "wait_duration_s": max(0, duration_s - moving_s),
        "transfers": int(itinerary["transfers"]),
        "attributes": {"has_ferry": has_ferry, "realtime": realtime, "wheelchair": wheelchair},
        "fare": fare,
        "caveats": caveats,
    }
    if fare_note:
        summary["fare_note"] = fare_note
    return {"summary": summary, "legs": legs}


class TransitProvider:
    def __init__(self, base_url: str, contact: str = "", timeout_s: float = 8.0):
        self._base = base_url
        self._contact = contact
        self._timeout = timeout_s

    def plan(self, origin: tuple[float, float], destination: tuple[float, float], when: dt.datetime, arrive_by: bool, num: int, max_transfers: int | None, wheelchair: bool) -> list[dict]:
        response = get_json(
            f"{self._base}/api/v6/plan",
            {
                "fromPlace": f"{origin[0]},{origin[1]}",
                "toPlace": f"{destination[0]},{destination[1]}",
                "time": when.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "arriveBy": "true" if arrive_by else "false",
                "numItineraries": num,
                "maxItineraries": num,
                "maxTransfers": max_transfers,
                "pedestrianProfile": "WHEELCHAIR" if wheelchair else None,
                "withFares": "true",
                "detailedTransfers": "false",
            },
            self._timeout,
            self._contact,
        )
        itineraries = response.get("itineraries") or []
        if not itineraries:
            raise ApiError("NO_ROUTE_FOUND", "The transit provider found no public-transport connection in its search window.", {"engine_reason": "NO_TRANSIT_CONNECTION"})
        return [normalise(itinerary, when.tzinfo) for itinerary in itineraries[:num]]
