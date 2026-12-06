"""Indicative public transport from a small timetable file kept in the repository.

Used only when no MOTIS server is configured and `config/transit/<region>.json` exists. It joins a walk or drive
from the origin to a station, one scheduled ride or two rides with one change at a listed station, and a walk or
drive to the destination. It is not a timetable engine: at most one change, no live data, no fares.
Every answer carries the caveat INDICATIVE_TIMETABLE, and TIMETABLE_UNVERIFIED while the file says so.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable

from .errors import ApiError
from .geo import haversine_m

# A station farther than this from the point is not offered. A file may set its own "max_access_m".
MAX_ACCESS_M = 15_000
# Up to this many metres the first and last leg are walked; beyond it they are driven.
WALK_ACCESS_M = 1_500
# How many stations near each end are tried.
NEAR_STATIONS = 3
# Time allowed to change vehicle at one station. An assumption, not a figure from the file.
TRANSFER_S = 10 * 60
# Time to be at the first station before the train or bus leaves (find the platform, buy a ticket). An assumption, not from the file.
BOARDING_S = 10 * 60
# For "arrive by": leave times are tried backwards from the target in steps of this size, up to a day.
ARRIVE_BY_STEP = dt.timedelta(minutes=15)
ARRIVE_BY_STEPS = 96

# Street leg: (from point, to point, mode) -> {"duration_s": int, "distance_m": int}. Raises ApiError when no route exists.
StreetLeg = Callable[[tuple[float, float], tuple[float, float], str], dict]


def _clock(value: str, day: dt.datetime) -> dt.datetime:
    hour, minute = value.split(":")
    return day.replace(hour=int(hour), minute=int(minute), second=0, microsecond=0)


def _stamp(value: dt.datetime) -> str:
    return value.isoformat(timespec="seconds")


class ScheduledTransit:
    def __init__(self, data: dict, street_leg: StreetLeg):
        self._stations = {station["id"]: station for station in data["stations"]}
        self._street = street_leg
        self._unverified = data.get("status") != "verified"
        self._max_access_m = data.get("max_access_m") or MAX_ACCESS_M
        # Services that can be ridden, as (service, from id, to id) in each usable direction.
        self._edges: list[tuple[dict, str, str]] = []
        for service in data["services"]:
            if not (service.get("departures") or service.get("window")):
                continue
            self._edges.append((service, service["from"], service["to"]))
            if service.get("both_ways"):
                self._edges.append((service, service["to"], service["from"]))

    def _near(self, point: tuple[float, float]) -> list[tuple[dict, float]]:
        found = []
        for station in self._stations.values():
            metres = haversine_m(point[0], point[1], station["lat"], station["lon"])
            if metres <= self._max_access_m:
                found.append((station, metres))
        found.sort(key=lambda item: item[1])
        return found[:NEAR_STATIONS]

    def _paths(self, start_id: str, end_id: str, allow_change: bool) -> list[list[tuple[dict, str, str]]]:
        """Every way from one station to another: one ride, or two rides with a change at a third station."""
        paths = [[edge] for edge in self._edges if edge[1] == start_id and edge[2] == end_id]
        if allow_change:
            for first in (edge for edge in self._edges if edge[1] == start_id and edge[2] != end_id):
                for second in (edge for edge in self._edges if edge[1] == first[2] and edge[2] == end_id):
                    paths.append([first, second])
        return paths

    @staticmethod
    def _departures_on(service: dict, day: dt.datetime) -> list[tuple[dt.datetime, int | None]]:
        """Fixed departures on `day`, each with its own ride minutes when the file gives them (`{"at": "HH:MM", "minutes": N}`)."""
        found = []
        for value in service["departures"]:
            clock, minutes = (value, None) if isinstance(value, str) else (value["at"], value.get("minutes"))
            found.append((_clock(clock, day), minutes))
        return found

    def _depart_after(self, service: dict, ready: dt.datetime) -> tuple[dt.datetime, int, int | None] | None:
        """The ride's departure when a traveller is ready at `ready`, the wait for it in seconds, and that train's own minutes if known."""
        day = ready.replace(hour=0, minute=0, second=0, microsecond=0)
        for offset in (0, 1):
            base = day + dt.timedelta(days=offset)
            if service.get("departures"):
                later = [slot for slot in self._departures_on(service, base) if slot[0] >= ready]
                if later:
                    return later[0][0], int((later[0][0] - ready).total_seconds()), later[0][1]
                continue
            first, last = _clock(service["window"][0], base), _clock(service["window"][1], base)
            average_wait = dt.timedelta(minutes=sum(service["every_min"]) / 4)  # half the average headway
            depart = max(ready + average_wait, first)
            if depart <= last:
                return depart, int((depart - ready).total_seconds()), None
        return None

    def _access(self, a: tuple[float, float], b: tuple[float, float], metres: float) -> dict | None:
        mode = "walk" if metres <= WALK_ACCESS_M else "car"
        try:
            leg = self._street(a, b, mode)
        except ApiError:
            return None
        return {"mode": mode, **leg}

    def plan(self, origin: tuple[float, float], destination: tuple[float, float], when: dt.datetime, arrive_by: bool, num: int, max_transfers: int | None, wheelchair: bool) -> list[dict]:
        allow_change = max_transfers is None or max_transfers >= 1
        itineraries = []
        for start, start_m in self._near(origin):
            for end, end_m in self._near(destination):
                if start["id"] == end["id"]:
                    continue
                paths = self._paths(start["id"], end["id"], allow_change)
                if not paths:
                    continue
                first = self._access(origin, (start["lat"], start["lon"]), start_m)
                last = self._access((end["lat"], end["lon"]), destination, end_m)
                if first is None or last is None:
                    continue
                for path in paths:
                    itinerary = self._latest(path, first, last, when) if arrive_by else self._itinerary(path, first, last, when)
                    if itinerary:
                        itineraries.append(itinerary)
        itineraries.sort(key=lambda item: item["summary"]["arrive_at"])
        if not itineraries:
            raise ApiError("NO_ROUTE_FOUND", "The timetable file has no train or bus between the stations near these two points.", {"engine_reason": "NO_TRANSIT_CONNECTION"})
        return itineraries[:num]

    def _latest(self, path, first, last, target: dt.datetime) -> dict | None:
        """Arrive by `target`: the latest leaving time, found by trying leave times backwards in steps."""
        for step in range(ARRIVE_BY_STEPS):
            itinerary = self._itinerary(path, first, last, target - ARRIVE_BY_STEP * step)
            if itinerary and itinerary["summary"]["arrive_at"] <= _stamp(target):
                return itinerary
        return None

    def _itinerary(self, path, first, last, leave: dt.datetime) -> dict | None:
        """Forward plan: leave the origin at `leave`, walk or drive to the first station, then ride on."""
        clock = leave + dt.timedelta(seconds=first["duration_s"])
        legs = [{"mode": first["mode"], "to": self._stations[path[0][1]]["name"], "depart_at": _stamp(leave), "arrive_at": _stamp(clock), "duration_s": first["duration_s"], "distance_m": first["distance_m"]}]
        estimated_wait = 0
        for index, (service, from_id, to_id) in enumerate(path):
            ready = clock + dt.timedelta(seconds=TRANSFER_S if index else BOARDING_S)
            found = self._depart_after(service, ready)
            if found is None:
                return None
            depart, wait_s, own_minutes = found
            if not service.get("departures"):
                estimated_wait += wait_s
            ride_s = own_minutes * 60 if own_minutes else round(sum(service["duration_min"]) / 2 * 60)
            clock = depart + dt.timedelta(seconds=ride_s)
            legs.append(
                {
                    "mode": service["mode"],
                    "from": self._stations[from_id]["name"],
                    "to": self._stations[to_id]["name"],
                    "depart_at": _stamp(depart),
                    "arrive_at": _stamp(clock),
                    "duration_s": ride_s,
                    "line": service.get("line"),
                    "realtime": False,
                    "cancelled": False,
                    "stops": [],
                    "duration_range_min": service["duration_min"],
                }
            )
        arrive = clock + dt.timedelta(seconds=last["duration_s"])
        legs.append({"mode": last["mode"], "from": self._stations[path[-1][2]]["name"], "depart_at": _stamp(clock), "arrive_at": _stamp(arrive), "duration_s": last["duration_s"], "distance_m": last["distance_m"]})
        legs = [{key: value for key, value in leg.items() if value is not None} for leg in legs]
        # The traveller leaves when the first ride needs them to: close up any slack before it, but keep the boarding time.
        slack = int((dt.datetime.fromisoformat(legs[1]["depart_at"]) - dt.datetime.fromisoformat(legs[0]["arrive_at"])).total_seconds())
        leave_at = dt.datetime.fromisoformat(legs[0]["depart_at"]) + dt.timedelta(seconds=max(0, slack - BOARDING_S))
        legs[0]["depart_at"] = _stamp(leave_at)
        legs[0]["arrive_at"] = _stamp(leave_at + dt.timedelta(seconds=first["duration_s"]))
        walk = [leg for leg in (first, last) if leg["mode"] == "walk"]
        total_s = int((arrive - leave_at).total_seconds())
        moving_s = first["duration_s"] + last["duration_s"] + sum(leg["duration_s"] for leg in legs[1:-1])
        caveats = ["TIMETABLE_ONLY", "INDICATIVE_TIMETABLE"]
        if self._unverified:
            caveats.append("TIMETABLE_UNVERIFIED")
        if estimated_wait:
            caveats.append("WAIT_ESTIMATED")
        if len(path) == 2:
            caveats.append("TRANSFER_TIME_ASSUMED")
        if "car" in (first["mode"], last["mode"]):
            # The engine's road time carries no live traffic, so a drive to or from a station is a best case.
            caveats.append("NO_LIVE_TRAFFIC")
        summary = {
            "mode_label": "transit",
            "distance_m": None,
            "duration_s": total_s,
            "depart_at": _stamp(leave_at),
            "arrive_at": _stamp(arrive),
            "walk_distance_m": sum(leg["distance_m"] for leg in walk),
            "walk_duration_s": sum(leg["duration_s"] for leg in walk),
            "wait_duration_s": max(0, total_s - moving_s),
            "transfers": len(path) - 1,
            "attributes": {"has_ferry": False, "realtime": False, "wheelchair": "unknown"},
            "fare": None,
            "caveats": caveats,
        }
        return {"summary": summary, "legs": legs}
