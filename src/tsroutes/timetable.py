"""Indicative public transport from a small timetable file kept in the repository.

Used only when no MOTIS server is configured and `config/transit/<region>.json` exists. It joins a walk or drive
from the origin to a station, one scheduled ride or two rides with one change at a listed station (or a short walk
between two stations the file links as an interchange), and a walk or drive to the destination. It is not a timetable
engine: at most one change, no live data, no fares.
Every answer carries the caveat INDICATIVE_TIMETABLE, and TIMETABLE_UNVERIFIED while the file says so.

A file holds `services` (one ride between two stations) and may hold `lines` (a train calling at `stops` in order:
either a frequency line with cumulative `minutes` per stop, or a timed line with `trips`, one clock time or null per stop).
Every line becomes the rides between each pair of its stops, and each ride remembers the stops it passes.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable

from .errors import ApiError
from .geo import haversine_m

# A station farther than this from the point is not offered. A file may set its own "max_access_m", a service or line its own.
MAX_ACCESS_M = 15_000
# Up to this many metres the first and last leg are walked; beyond it they are driven.
WALK_ACCESS_M = 1_500
# How many stations near each end are tried: the nearest few overall, and the nearest few of each line.
NEAR_STATIONS = 3
NEAR_PER_LINE = 2
# Time allowed to change vehicle at one station. An assumption, not a figure from the file.
TRANSFER_S = 10 * 60
# Time to be at the first station before the train or bus leaves (find the platform, buy a ticket). An assumption, not from the file.
BOARDING_S = 10 * 60
# For "arrive by": leave times are tried backwards from the target in steps of this size, up to a day.
ARRIVE_BY_STEP = dt.timedelta(minutes=15)
ARRIVE_BY_STEPS = 96
# A change is going back over the first ride when the end station lies on its way: the detour through it is at most this
# much longer than the straight line (only used for rides without a stop list, on a line that also serves the end directly).
ON_THE_WAY_RATIO = 1.2
# The same test on any ride: a change is going back when a ride's detour through the other end is at least this share of the
# straight distance between the two ends (riding 60 km south to catch a train that comes back north through the start).
DETOUR_SHARE = 0.25
# A change is also going back when the second ride passes a stop nearer the start than this share of the distance from the
# start to where that ride was boarded.
COME_BACK_SHARE = 0.8
# Each drive to or from a station is ranked as if it arrived this much later, so an all-rail trip that is a little slower comes first.
# An assumption, not a figure from the file.
CAR_PENALTY = dt.timedelta(minutes=15)

# Street leg: (from point, to point, mode) -> {"duration_s": int, "distance_m": int}. Raises ApiError when no route exists.
StreetLeg = Callable[[tuple[float, float], tuple[float, float], str], dict]


def _minutes(value: str) -> int:
    hour, minute = value.split(":")
    return int(hour) * 60 + int(minute)


def _hhmm(minutes: int) -> str:
    """A clock time; past midnight it keeps counting (24:10), so a late train stays on the day it set out."""
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _clock(value: str, day: dt.datetime) -> dt.datetime:
    return day.replace(hour=0, minute=0, second=0, microsecond=0) + dt.timedelta(minutes=_minutes(value))


def _point(value: tuple[float, float]) -> dict:
    """A WGS-84 point as the API writes it."""
    return {"lat": round(value[0], 6), "lon": round(value[1], 6)}


def _stamp(value: dt.datetime) -> str:
    return value.isoformat(timespec="seconds")


class _Edge:
    """One ride that can be taken: a service from one station to another, and the stops it passes on the way."""

    __slots__ = ("service", "start", "end", "passes")

    def __init__(self, service: dict, start: str, end: str, passes: tuple[str, ...] | None):
        self.service, self.start, self.end, self.passes = service, start, end, passes

    @property
    def line(self) -> str:
        return self.service.get("line") or self.service["id"]


def _line_services(line: dict) -> list[tuple[dict, str, str, tuple[str, ...]]]:
    """Every ride between two stops of a line, as (service, from, to, stops passed between them)."""
    stops = line["stops"]
    base = {key: line[key] for key in ("mode", "line", "note", "max_access_m") if key in line}
    found = []
    if line.get("trips"):
        # A timed line runs one way: each trip gives a clock time (or null) per stop; times past midnight count on (00:05 -> 24:05).
        for i in range(len(stops)):
            for j in range(i + 1, len(stops)):
                departures = []
                for trip in line["trips"]:
                    if trip[i] is None or trip[j] is None:
                        continue
                    at = _minutes(trip[i])
                    ride = _minutes(trip[j]) - at
                    if ride < 0:
                        ride += 24 * 60
                    departures.append({"at": _hhmm(at), "minutes": ride})
                if not departures:
                    continue
                departures.sort(key=lambda item: _minutes(item["at"]))
                rides = [item["minutes"] for item in departures]
                service = {**base, "id": f"{line['id']}:{stops[i]}:{stops[j]}", "from": stops[i], "to": stops[j], "departures": departures, "duration_min": [min(rides), max(rides)]}
                found.append((service, stops[i], stops[j], tuple(stops[i + 1 : j])))
        return found
    # A frequency line: cumulative minutes per stop, the same window and interval at every stop, shifted by the minutes from the end it leaves.
    minutes = line["minutes"]
    total = minutes[-1]
    first, last = (_minutes(value) for value in line["window"])
    for i in range(len(stops)):
        for j in range(len(stops)):
            if i == j or (j < i and not line.get("both_ways")):
                continue
            ride = abs(minutes[j] - minutes[i])
            offset = minutes[i] if j > i else total - minutes[i]
            # The window is the first and last departure from the line's first stop; `window_back` from its last stop, if given.
            low, high = (first, last) if j > i or not line.get("window_back") else (_minutes(line["window_back"][0]), _minutes(line["window_back"][1]))
            window = [_hhmm(low + offset), _hhmm(high + offset)]
            passes = tuple(stops[i + 1 : j]) if j > i else tuple(reversed(stops[j + 1 : i]))
            service = {**base, "id": f"{line['id']}:{stops[i]}:{stops[j]}", "from": stops[i], "to": stops[j], "window": window, "every_min": line["every_min"], "departures": None, "duration_min": [ride, ride]}
            found.append((service, stops[i], stops[j], passes))
    return found


class ScheduledTransit:
    def __init__(self, data: dict, street_leg: StreetLeg):
        self._stations = {station["id"]: station for station in data["stations"]}
        self._street = street_leg
        self._unverified = data.get("status") != "verified"
        self._max_access_m = data.get("max_access_m") or MAX_ACCESS_M
        # Rides that can be taken, in each usable direction.
        self._edges: list[_Edge] = []
        for service in data["services"]:
            if not (service.get("departures") or service.get("window")):
                continue
            self._edges.append(_Edge(service, service["from"], service["to"], None))
            if service.get("both_ways"):
                self._edges.append(_Edge(service, service["to"], service["from"], None))
        for line in data.get("lines", []):
            for service, start, end, passes in _line_services(line):
                self._edges.append(_Edge(service, start, end, passes))
        self._from: dict[str, list[_Edge]] = {}
        self._pair: dict[tuple[str, str], list[_Edge]] = {}
        for edge in self._edges:
            self._from.setdefault(edge.start, []).append(edge)
            self._pair.setdefault((edge.start, edge.end), []).append(edge)
        # Interchanges: two station entries a short walk apart, declared in the file, with the walk's minutes.
        self._walks: dict[str, dict[str, int]] = {}
        for link in data.get("interchanges", []):
            a, b = link["stations"]
            self._walks.setdefault(a, {})[b] = link["walk_min"]
            self._walks.setdefault(b, {})[a] = link["walk_min"]
        # The lines that call at each station, and how far each line's stations may be from the point.
        self._lines: dict[str, set[str]] = {}
        self._line_reach: dict[str, float] = {}
        for edge in self._edges:
            reach = edge.service.get("max_access_m") or self._max_access_m
            for station_id in (edge.start, edge.end):
                self._lines.setdefault(station_id, set()).add(edge.line)
            self._line_reach[edge.line] = reach
        self._line_stations: dict[str, set[str]] = {}
        for edge in self._edges:
            self._line_stations.setdefault(edge.line, set()).update((edge.start, edge.end))
        self._passed_cache: dict[int, frozenset[str]] = {}

    def _station_point(self, station_id: str) -> dict:
        """A station's point as the file gives it (matched to OpenStreetMap), for drawing the leg."""
        station = self._stations[station_id]
        return _point((station["lat"], station["lon"]))

    def _same_place(self, a: str, b: str) -> bool:
        return a == b or b in self._walks.get(a, {})

    def _reach(self, station_id: str) -> float:
        lines = self._lines.get(station_id)
        return max((self._line_reach[line] for line in lines), default=self._max_access_m) if lines else self._max_access_m

    def _near(self, point: tuple[float, float]) -> list[tuple[dict, float]]:
        """The nearest few stations overall, plus the nearest few of every line, each within its line's reach."""
        found = []
        for station in self._stations.values():
            metres = haversine_m(point[0], point[1], station["lat"], station["lon"])
            if metres <= self._reach(station["id"]):
                found.append((station, metres))
        found.sort(key=lambda item: item[1])
        chosen = {station["id"] for station, _ in found[:NEAR_STATIONS]}
        taken: dict[str, int] = {}
        for station, metres in found:
            for line in self._lines.get(station["id"], ()):
                if taken.get(line, 0) < NEAR_PER_LINE and metres <= self._line_reach[line]:
                    taken[line] = taken.get(line, 0) + 1
                    chosen.add(station["id"])
        return [item for item in found if item[0]["id"] in chosen]

    def _distance(self, a: str, b: str) -> float:
        one, two = self._stations[a], self._stations[b]
        return haversine_m(one["lat"], one["lon"], two["lat"], two["lon"])

    def _passes(self, edge: _Edge, station_id: str) -> bool:
        """Whether a ride goes through `station_id` (or a station linked to it) on its way."""
        if edge.passes is not None:
            return any(self._same_place(stop, station_id) for stop in edge.passes)
        # No stop list: the station lies on the ride's way, and the same line also runs there directly.
        if not any(other.line == edge.line for other in self._pair.get((edge.start, station_id), []) + self._pair.get((station_id, edge.end), [])):
            return False
        whole = self._distance(edge.start, edge.end)
        return self._distance(edge.start, station_id) < whole and self._distance(edge.start, station_id) + self._distance(station_id, edge.end) <= ON_THE_WAY_RATIO * whole

    def _passed(self, edge: _Edge) -> frozenset[str]:
        """The stations a ride goes through between its ends (with their interchange partners); for a ride without a stop list,
        the stations of its own line that lie on its way."""
        if id(edge) not in self._passed_cache:
            if edge.passes is not None:
                stops = set(edge.passes)
            else:
                stops = {other for other in self._line_stations[edge.line] if other not in (edge.start, edge.end) and self._on_the_way(edge.start, other, edge.end)}
            for stop in list(stops):
                stops.update(self._walks.get(stop, {}))
            self._passed_cache[id(edge)] = frozenset(stops)
        return self._passed_cache[id(edge)]

    def _on_the_way(self, a: str, via: str, b: str) -> bool:
        return self._distance(a, via) + self._distance(via, b) <= ON_THE_WAY_RATIO * self._distance(a, b)

    def _backtracks(self, first: _Edge, second: _Edge, start_id: str, end_id: str) -> bool:
        """A change that rides past the end and comes back, or comes back through the start, or changes for nothing."""
        if self._passes(first, end_id) or self._passes(second, start_id):
            return True
        if self._passed(first) & self._passed(second):
            return True  # both rides go through the same station: the change could have been made there
        straight = self._distance(start_id, end_id)
        if self._on_the_way(start_id, end_id, first.end) and self._distance(end_id, first.end) >= DETOUR_SHARE * straight:
            return True
        if self._on_the_way(second.start, start_id, end_id) and self._distance(second.start, start_id) >= DETOUR_SHARE * straight:
            return True
        if self._same_place(first.end, start_id) or self._same_place(second.start, end_id):
            return True
        # The second ride comes back towards the start: it passes a stop clearly nearer the start than where it was boarded
        # (BTS west from Nana to Phaya Thai, then the Airport Rail Link east again past Makkasan, a walk from Nana).
        boarded = self._distance(second.start, start_id)
        if any(self._distance(stop, start_id) < COME_BACK_SHARE * boarded for stop in self._passed(second) if stop in self._stations):
            return True
        # Two rides on one line that also runs straight through.
        return first.line == second.line and any(edge.line == first.line for edge in self._pair.get((start_id, end_id), []))

    def _paths(self, start_id: str, end_id: str, allow_change: bool) -> list[list[_Edge]]:
        """Every way from one station to another: one ride, or two rides with a change at a third station or an interchange."""
        paths = [[edge] for edge in self._pair.get((start_id, end_id), [])]
        if allow_change:
            for first in self._from.get(start_id, []):
                if first.end == end_id:
                    continue
                for change in (first.end, *self._walks.get(first.end, {})):
                    for second in self._pair.get((change, end_id), []):
                        if not self._backtracks(first, second, start_id, end_id):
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
        for offset in (-1, 0, 1):
            base = day + dt.timedelta(days=offset)
            if service.get("departures"):
                later = [slot for slot in self._departures_on(service, base) if slot[0] >= ready]
                if later:
                    return later[0][0], int((later[0][0] - ready).total_seconds()), later[0][1]
                continue
            first, last = _clock(service["window"][0], base), _clock(service["window"][1], base)
            if last < first:  # a window that ends after midnight ("05:00"-"00:30")
                last += dt.timedelta(days=1)
            if last < ready:
                continue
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
        return {"mode": mode, **leg, "from_point": _point(a), "to_point": _point(b)}

    def plan(self, origin: tuple[float, float], destination: tuple[float, float], when: dt.datetime, arrive_by: bool, num: int, max_transfers: int | None, wheelchair: bool) -> list[dict]:
        allow_change = max_transfers is None or max_transfers >= 1
        itineraries = []
        firsts: dict[str, dict | None] = {}
        lasts: dict[str, dict | None] = {}
        for start, start_m in self._near(origin):
            for end, end_m in self._near(destination):
                if self._same_place(start["id"], end["id"]):
                    continue
                paths = self._paths(start["id"], end["id"], allow_change)
                if not paths:
                    continue
                if start["id"] not in firsts:
                    firsts[start["id"]] = self._access(origin, (start["lat"], start["lon"]), start_m)
                if end["id"] not in lasts:
                    lasts[end["id"]] = self._access((end["lat"], end["lon"]), destination, end_m)
                first, last = firsts[start["id"]], lasts[end["id"]]
                if first is None or last is None:
                    continue
                for path in paths:
                    if len(path) == 2 and (self._drives_to_a_feeder(path, origin, destination, first, last) or self._rides_back(path, origin, destination, start_m, end_m)):
                        continue
                    itinerary = self._latest(path, first, last, when) if arrive_by else self._itinerary(path, first, last, when)
                    if itinerary and len(path) == 2:
                        itinerary = self._leave_later(path, first, last, itinerary, when)
                    if itinerary:
                        itineraries.append(itinerary)
        if not itineraries:
            raise ApiError("NO_ROUTE_FOUND", "The timetable file has no train or bus between the stations near these two points.", {"engine_reason": "NO_TRANSIT_CONNECTION"})
        return self._best(itineraries, arrive_by)[:num]

    def _drives_to_a_feeder(self, path: list[_Edge], origin, destination, first: dict, last: dict) -> bool:
        """A drive to a station only to ride on to a change station that could have been driven to directly (or from, at the far end)."""
        if first["mode"] == "car":
            change = self._stations[path[0].end]
            if haversine_m(origin[0], origin[1], change["lat"], change["lon"]) <= self._reach(change["id"]):
                return True
        if last["mode"] == "car":
            change = self._stations[path[1].start]
            if haversine_m(destination[0], destination[1], change["lat"], change["lon"]) <= self._reach(change["id"]):
                return True
        return False

    def _rides_back(self, path: list[_Edge], origin, destination, start_m: float, end_m: float) -> bool:
        """The first ride ends nearer the origin than the station it left (walk away to ride back), or the second ride
        starts nearer the destination than the station it reaches."""
        change = self._stations[path[0].end]
        if haversine_m(origin[0], origin[1], change["lat"], change["lon"]) < start_m:
            return True
        change = self._stations[path[1].start]
        return haversine_m(destination[0], destination[1], change["lat"], change["lon"]) < end_m

    @staticmethod
    def _best(itineraries: list[dict], arrive_by: bool) -> list[dict]:
        """Soonest first (latest leaving for arrive-by); then no drive, fewer changes, less walking. One per main ride and access kind."""

        def rank(item: dict):
            summary = item["summary"]
            drives = sum(1 for leg in (item["legs"][0], item["legs"][-1]) if leg["mode"] == "car")
            uses_car = drives > 0
            penalty = CAR_PENALTY * drives
            arrive = dt.datetime.fromisoformat(summary["arrive_at"]) + penalty
            depart = dt.datetime.fromisoformat(summary["depart_at"]) - penalty
            timing = (arrive,) if not arrive_by else (-depart.timestamp(), arrive)
            return (*timing, uses_car, summary["transfers"], summary["walk_distance_m"], _negate(summary["depart_at"]))

        kept, seen = [], set()
        for item in sorted(itineraries, key=rank):
            rides = [leg for leg in item["legs"] if leg.get("realtime") is False]
            main = max(rides, key=lambda leg: leg["duration_s"])
            key = (main.get("line"), main["from"], main["depart_at"], rides[-1].get("line"), item["legs"][0]["mode"], item["legs"][-1]["mode"])
            if key in seen:
                continue
            seen.add(key)
            kept.append(item)
        return kept

    def _leave_later(self, path: list[_Edge], first: dict, last: dict, itinerary: dict, leave: dt.datetime) -> dict:
        """With a change, leave late enough that the first ride arrives just in time for the second, not long before it."""
        legs = itinerary["legs"]
        second = legs[-2]
        slack = (dt.datetime.fromisoformat(second["depart_at"]) - dt.datetime.fromisoformat(legs[-3]["arrive_at"])).total_seconds() - TRANSFER_S
        if slack <= 60:
            return itinerary
        later = self._itinerary(path, first, last, leave + dt.timedelta(seconds=slack))
        if later and later["summary"]["arrive_at"] == itinerary["summary"]["arrive_at"]:
            return later
        return itinerary

    def _latest(self, path, first, last, target: dt.datetime) -> dict | None:
        """Arrive by `target`: the latest leaving time, found by trying leave times backwards in steps."""
        for step in range(ARRIVE_BY_STEPS):
            itinerary = self._itinerary(path, first, last, target - ARRIVE_BY_STEP * step)
            if itinerary and itinerary["summary"]["arrive_at"] <= _stamp(target):
                return itinerary
        return None

    def _itinerary(self, path: list[_Edge], first, last, leave: dt.datetime) -> dict | None:
        """Forward plan: leave the origin at `leave`, walk or drive to the first station, then ride on."""
        clock = leave + dt.timedelta(seconds=first["duration_s"])
        legs = [{"mode": first["mode"], "to": self._stations[path[0].start]["name"], "depart_at": _stamp(leave), "arrive_at": _stamp(clock), "duration_s": first["duration_s"], "distance_m": first["distance_m"], "from_point": first["from_point"], "to_point": first["to_point"], "shape": first.get("shape")}]
        estimated_wait = 0
        interchange_s = 0
        for index, edge in enumerate(path):
            service = edge.service
            if index and path[index - 1].end != edge.start:
                # A walk between two linked stations, counted on top of the change time.
                walk_s = self._walks[path[index - 1].end][edge.start] * 60
                interchange_s += walk_s
                legs.append({"mode": "walk", "from": self._stations[path[index - 1].end]["name"], "to": self._stations[edge.start]["name"], "depart_at": _stamp(clock), "arrive_at": _stamp(clock + dt.timedelta(seconds=walk_s)), "duration_s": walk_s, "distance_m": round(self._distance(path[index - 1].end, edge.start)), "from_point": self._station_point(path[index - 1].end), "to_point": self._station_point(edge.start)})
                clock += dt.timedelta(seconds=walk_s)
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
                    "from": self._stations[edge.start]["name"],
                    "to": self._stations[edge.end]["name"],
                    "depart_at": _stamp(depart),
                    "arrive_at": _stamp(clock),
                    "duration_s": ride_s,
                    "line": service.get("line"),
                    "from_point": self._station_point(edge.start),
                    "to_point": self._station_point(edge.end),
                    "via_points": [self._station_point(stop) for stop in edge.passes] if edge.passes else None,
                    "realtime": False,
                    "cancelled": False,
                    "stops": [],
                    "duration_range_min": service["duration_min"],
                }
            )
        arrive = clock + dt.timedelta(seconds=last["duration_s"])
        legs.append({"mode": last["mode"], "from": self._stations[path[-1].end]["name"], "depart_at": _stamp(clock), "arrive_at": _stamp(arrive), "duration_s": last["duration_s"], "distance_m": last["distance_m"], "from_point": last["from_point"], "to_point": last["to_point"], "shape": last.get("shape")})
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
            "walk_distance_m": sum(leg["distance_m"] for leg in walk) + sum(leg["distance_m"] for leg in legs[1:-1] if leg["mode"] == "walk"),
            "walk_duration_s": sum(leg["duration_s"] for leg in walk) + interchange_s,
            "wait_duration_s": max(0, total_s - moving_s),
            "transfers": len(path) - 1,
            "attributes": {"has_ferry": False, "realtime": False, "wheelchair": "unknown"},
            "fare": None,
            "caveats": caveats,
        }
        return {"summary": summary, "legs": legs}


def _negate(stamp: str) -> float:
    """A sort key that orders ISO times latest first."""
    return -dt.datetime.fromisoformat(stamp).timestamp()
