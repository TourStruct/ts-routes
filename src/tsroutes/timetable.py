"""Indicative public transport from a small timetable file kept in the repository.

Used only when no MOTIS server is configured and `config/transit/<region>.json` exists. It joins three legs:
a walk or drive from the origin to a station or bus stand, one scheduled ride, and a walk or drive to the
destination. The ride comes from the file. It is not a timetable engine: no transfers, no live data.
Every answer carries the caveats INDICATIVE_TIMETABLE and TIMETABLE_UNVERIFIED while the file says so.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable

from .errors import ApiError
from .geo import haversine_m

# A station farther than this from the point is not offered.
MAX_ACCESS_M = 15_000
# Up to this many metres the first and last leg are walked; beyond it they are driven.
WALK_ACCESS_M = 1_500
# How many stations near each end are tried.
NEAR_STATIONS = 3

# Street leg: (from point, to point, mode) -> {"duration_s": int, "distance_m": int}. Raises ApiError when no route exists.
StreetLeg = Callable[[tuple[float, float], tuple[float, float], str], dict]


def _clock(value: str, day: dt.datetime) -> dt.datetime:
    hour, minute = value.split(":")
    return day.replace(hour=int(hour), minute=int(minute), second=0, microsecond=0)


class ScheduledTransit:
    def __init__(self, data: dict, street_leg: StreetLeg):
        self._data = data
        self._stations = {station["id"]: station for station in data["stations"]}
        self._services = data["services"]
        self._street = street_leg
        self._unverified = data.get("status") != "verified"

    def _near(self, point: tuple[float, float]) -> list[tuple[dict, float]]:
        found = []
        for station in self._stations.values():
            metres = haversine_m(point[0], point[1], station["lat"], station["lon"])
            if metres <= MAX_ACCESS_M:
                found.append((station, metres))
        found.sort(key=lambda item: item[1])
        return found[:NEAR_STATIONS]

    def _rides(self, start_id: str, end_id: str) -> list[dict]:
        rides = []
        for service in self._services:
            forward = service["from"] == start_id and service["to"] == end_id
            backward = service.get("both_ways") and service["from"] == end_id and service["to"] == start_id
            if (forward or backward) and (service.get("departures") or service.get("window")):
                rides.append(service)
        return rides

    def _next_departure(self, service: dict, ready: dt.datetime) -> tuple[dt.datetime, int] | None:
        """The first departure at or after `ready`, and the estimated wait in seconds when the file states no fixed time."""
        wait = 0 if service.get("departures") else int(sum(service["every_min"]) / 2 * 60 / 2)
        for offset in (0, 1):
            later = [slot for slot in self._departures_on(service, ready + dt.timedelta(days=offset)) if slot >= ready]
            if later:
                return later[0], wait
        return None

    def _access(self, a: tuple[float, float], b: tuple[float, float], metres: float) -> dict | None:
        mode = "walk" if metres <= WALK_ACCESS_M else "car"
        try:
            leg = self._street(a, b, mode)
        except ApiError:
            return None
        return {"mode": mode, **leg}

    def plan(self, origin: tuple[float, float], destination: tuple[float, float], when: dt.datetime, arrive_by: bool, num: int, max_transfers: int | None, wheelchair: bool) -> list[dict]:
        itineraries = []
        for start, start_m in self._near(origin):
            for end, end_m in self._near(destination):
                if start["id"] == end["id"]:
                    continue
                for service in self._rides(start["id"], end["id"]):
                    itinerary = self._itinerary(service, start, end, origin, destination, start_m, end_m, when, arrive_by)
                    if itinerary:
                        itineraries.append(itinerary)
        itineraries.sort(key=lambda item: item["summary"]["arrive_at"])
        if not itineraries:
            raise ApiError("NO_ROUTE_FOUND", "The timetable file has no train or bus between the stations near these two points.", {"engine_reason": "NO_TRANSIT_CONNECTION"})
        return itineraries[:num]

    def _itinerary(self, service, start, end, origin, destination, start_m, end_m, when, arrive_by) -> dict | None:
        first = self._access(origin, (start["lat"], start["lon"]), start_m)
        last = self._access((end["lat"], end["lon"]), destination, end_m)
        if first is None or last is None:
            return None
        ride_s = round(sum(service["duration_min"]) / 2 * 60)
        if arrive_by:
            # Latest ride that still arrives in time, found by trying departures backwards from the target.
            target = when - dt.timedelta(seconds=last["duration_s"])
            candidates = [
                depart
                for offset in (-1, 0)
                for depart in self._departures_on(service, when + dt.timedelta(days=offset))
                if depart + dt.timedelta(seconds=ride_s) <= target
            ]
            if not candidates:
                return None
            ride_depart, wait_s = max(candidates), 0
        else:
            found = self._next_departure(service, when + dt.timedelta(seconds=first["duration_s"]))
            if found is None:
                return None
            ride_depart, wait_s = found[0] + dt.timedelta(seconds=found[1]), found[1]
        ride_arrive = ride_depart + dt.timedelta(seconds=ride_s)
        leave = ride_depart - dt.timedelta(seconds=first["duration_s"] + wait_s)
        arrive = ride_arrive + dt.timedelta(seconds=last["duration_s"])
        stamp = lambda value: value.isoformat(timespec="seconds")  # noqa: E731
        legs = [
            {"mode": first["mode"], "from": None, "to": start["name"], "depart_at": stamp(leave), "arrive_at": stamp(leave + dt.timedelta(seconds=first["duration_s"])), "duration_s": first["duration_s"], "distance_m": first["distance_m"]},
            {
                "mode": service["mode"],
                "from": start["name"],
                "to": end["name"],
                "depart_at": stamp(ride_depart),
                "arrive_at": stamp(ride_arrive),
                "duration_s": ride_s,
                "line": service.get("line"),
                "realtime": False,
                "cancelled": False,
                "stops": [],
                "duration_range_min": service["duration_min"],
            },
            {"mode": last["mode"], "from": end["name"], "to": None, "depart_at": stamp(ride_arrive), "arrive_at": stamp(arrive), "duration_s": last["duration_s"], "distance_m": last["distance_m"]},
        ]
        legs = [{key: value for key, value in leg.items() if value is not None} for leg in legs]
        walk = [leg for leg in (first, last) if leg["mode"] == "walk"]
        caveats = ["TIMETABLE_ONLY", "INDICATIVE_TIMETABLE"]
        if self._unverified:
            caveats.append("TIMETABLE_UNVERIFIED")
        if wait_s:
            caveats.append("WAIT_ESTIMATED")
        summary = {
            "mode_label": "transit",
            "distance_m": None,
            "duration_s": int((arrive - leave).total_seconds()),
            "depart_at": stamp(leave),
            "arrive_at": stamp(arrive),
            "walk_distance_m": sum(leg["distance_m"] for leg in walk),
            "walk_duration_s": sum(leg["duration_s"] for leg in walk),
            "wait_duration_s": wait_s,
            "transfers": 0,
            "attributes": {"has_ferry": False, "realtime": False, "wheelchair": "unknown"},
            "fare": None,
            "caveats": caveats,
        }
        return {"summary": summary, "legs": legs}

    def _departures_on(self, service: dict, day: dt.datetime) -> list[dt.datetime]:
        if service.get("departures"):
            return [_clock(value, day) for value in service["departures"]]
        first, last = _clock(service["window"][0], day), _clock(service["window"][1], day)
        headway = dt.timedelta(minutes=sum(service["every_min"]) / 2)
        slots, slot = [], first
        while slot <= last:
            slots.append(slot)
            slot += headway
        return slots
