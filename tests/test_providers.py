"""Optional providers, exercised against recorded-shape fixtures (no network)."""

import datetime as dt
import json
from zoneinfo import ZoneInfo

import pytest

import tsroutes.transit as transit_module
import tsroutes.weather as weather_module
from tsroutes.api import handle
from tsroutes.errors import ApiError
from tsroutes.service import App
from tsroutes.store import MemoryStore
from tsroutes.transit import TransitProvider, normalise
from tsroutes.weather import WeatherProvider

from conftest import NOW, TARIFFS, region_settings

# Shaped after the MOTIS 2 OpenAPI document (api/v6/plan): Itinerary, Leg, Place, FareTransfer.
ITINERARY = {
    "duration": 2100,
    "startTime": "2026-11-16T07:32:00Z",
    "endTime": "2026-11-16T08:07:00Z",
    "transfers": 1,
    "legs": [
        {"mode": "WALK", "from": {"name": "START", "lat": 42.5063, "lon": 1.5218}, "to": {"name": "Estació Nacional", "lat": 42.5047, "lon": 1.5214},
         "startTime": "2026-11-16T07:32:00Z", "endTime": "2026-11-16T07:36:00Z", "scheduledStartTime": "2026-11-16T07:32:00Z", "scheduledEndTime": "2026-11-16T07:36:00Z",
         "realTime": False, "scheduled": True, "duration": 240, "distance": 280.4, "legGeometry": {"points": "", "length": 0}},
        {"mode": "BUS", "from": {"name": "Estació Nacional", "lat": 42.5047, "lon": 1.5214}, "to": {"name": "Encamp", "lat": 42.5360, "lon": 1.5836},
         "startTime": "2026-11-16T07:36:00Z", "endTime": "2026-11-16T07:47:00Z", "scheduledStartTime": "2026-11-16T07:36:00Z", "scheduledEndTime": "2026-11-16T07:47:00Z",
         "realTime": False, "scheduled": True, "duration": 660, "displayName": "L2", "routeShortName": "L2", "headsign": "Encamp", "agencyName": "Bus Andorra",
         "intermediateStops": [{"name": "Escaldes", "lat": 42.51, "lon": 1.54, "arrival": "2026-11-16T07:40:00Z"}], "wheelchairAccessible": "ACCESSIBLE",
         "legGeometry": {"points": "", "length": 0}},
        {"mode": "BUS", "from": {"name": "Encamp", "lat": 42.5360, "lon": 1.5836}, "to": {"name": "Ordino", "lat": 42.5562, "lon": 1.5332},
         "startTime": "2026-11-16T07:53:00Z", "endTime": "2026-11-16T08:05:00Z", "scheduledStartTime": "2026-11-16T07:53:00Z", "scheduledEndTime": "2026-11-16T08:05:00Z",
         "realTime": False, "scheduled": True, "duration": 720, "displayName": "L6", "headsign": "Ordino", "agencyName": "Bus Andorra",
         "legGeometry": {"points": "", "length": 0}},
        {"mode": "WALK", "from": {"name": "Ordino", "lat": 42.5562, "lon": 1.5332}, "to": {"name": "END", "lat": 42.5565, "lon": 1.5335},
         "startTime": "2026-11-16T08:05:00Z", "endTime": "2026-11-16T08:07:00Z", "scheduledStartTime": "2026-11-16T08:05:00Z", "scheduledEndTime": "2026-11-16T08:07:00Z",
         "realTime": False, "scheduled": True, "duration": 120, "distance": 139.6, "legGeometry": {"points": "", "length": 0}},
    ],
}
ZONE = ZoneInfo("Europe/Andorra")


def test_transit_itinerary_is_normalised_without_inventing_fields():
    result = normalise(ITINERARY, ZONE)
    summary = result["summary"]
    assert summary["duration_s"] == 2100 and summary["transfers"] == 1
    assert summary["depart_at"] == "2026-11-16T08:32:00+01:00" and summary["arrive_at"] == "2026-11-16T09:07:00+01:00"
    assert summary["walk_distance_m"] == 420 and summary["walk_duration_s"] == 360
    assert summary["wait_duration_s"] == 2100 - (240 + 660 + 720 + 120)
    assert summary["distance_m"] is None, "the provider gives no distance for transit legs, so none is stated"
    assert summary["fare"] is None and summary["attributes"]["wheelchair"] == "unknown"
    assert summary["caveats"] == ["TIMETABLE_ONLY", "ACCESSIBILITY_UNKNOWN"]
    bus = result["legs"][1]
    assert bus["line"] == "L2" and bus["agency"] == "Bus Andorra" and bus["stops"][0]["name"] == "Escaldes"
    assert bus["depart_at"] == "2026-11-16T08:36:00+01:00"


def test_transit_fare_is_stated_only_when_unambiguous():
    single = dict(ITINERARY, fareTransfers=[{"effectiveFareLegProducts": [[[{"name": "Single", "amount": 1.9, "currency": "EUR"}]], [[{"name": "Single", "amount": 1.9, "currency": "EUR"}]]]}])
    assert normalise(single, ZONE)["summary"]["fare"] == {"amount": 3.8, "currency": "EUR", "basis": "provider fare products"}
    choice = dict(ITINERARY, fareTransfers=[{"effectiveFareLegProducts": [[[{"name": "Single", "amount": 1.9, "currency": "EUR"}, {"name": "Day", "amount": 5.0, "currency": "EUR"}]]]}])
    summary = normalise(choice, ZONE)["summary"]
    assert summary["fare"] is None and "several ticket options" in summary["fare_note"]


def test_accessibility_is_three_valued():
    legs = [dict(leg) for leg in ITINERARY["legs"]]
    legs[2]["wheelchairAccessible"] = "ACCESSIBLE"
    assert normalise(dict(ITINERARY, legs=legs), ZONE)["summary"]["attributes"]["wheelchair"] == "accessible"
    legs[2]["wheelchairAccessible"] = "NOT_ACCESSIBLE"
    assert normalise(dict(ITINERARY, legs=legs), ZONE)["summary"]["attributes"]["wheelchair"] == "not_accessible"


@pytest.fixture
def transit_app(monkeypatch):
    calls = []

    def fake_get_json(url, params, timeout_s, contact=""):
        calls.append((url, params, contact))
        return {"itineraries": [ITINERARY], "direct": []}

    monkeypatch.setattr(transit_module, "get_json", fake_get_json)
    settings = region_settings("ad", TARIFFS)
    app = App(settings, transit=TransitProvider("https://transit.example", "me@example.org"), clock=lambda: NOW)
    return app, calls


def post(app, path, body, query=None):
    return handle(app, "POST", path, query or {}, json.dumps(body))


def test_multimodal_endpoint_and_plan_with_transit(transit_app):
    app, calls = transit_app
    origin, destination = {"lat": 42.5063, "lon": 1.5218}, {"lat": 42.5565, "lon": 1.5335}
    status, body = post(app, "/v1/routes/multimodal", {"origin": origin, "destination": destination, "time": {"type": "depart_at", "local_datetime": "2026-11-16T08:30"}, "wheelchair": True})
    assert status == 200
    url, params, contact = calls[0]
    assert url == "https://transit.example/api/v6/plan" and contact == "me@example.org"
    assert params["fromPlace"] == "42.5063,1.5218" and params["time"] == "2026-11-16T07:30:00Z" and params["arriveBy"] == "false"
    assert params["pedestrianProfile"] == "WHEELCHAIR"
    itinerary = body["itineraries"][0]
    assert itinerary["route_id"].startswith("rt_ad_") and itinerary["mode_label"] == "transit" and len(itinerary["legs"]) == 4
    assert "stops" not in itinerary["legs"][1]

    status, details = handle(app, "GET", f"/v1/routes/{itinerary['route_id']}", {"include": "stops"}, None)
    assert status == 200 and details["route"]["legs"][1]["stops"][0]["name"] == "Escaldes"

    status, plan = post(app, "/v1/journeys/plan", {"origin": origin, "destination": destination, "max_options": 5})
    assert status == 200
    transit = next(option for option in plan["options"] if option["mode_label"] == "transit")
    assert transit["cost"]["completeness"] == "unknown" and "COST_UNKNOWN" in transit["caveats"]
    # 23 min riding + 6 min walking x 2 + 6 min waiting x 1.5 + 1 transfer x 8 = 52
    assert transit["generalized_minutes"] == 52.0
    assert not any("CHEAPEST" in option["reason_codes"] for option in plan["options"] if option["mode_label"] in ("car", "taxi", "transit"))

    status, verdict = post(app, "/v1/routes/validate", {"route_id": itinerary["route_id"], "preferences": {"traveller": {"wheelchair": True}}})
    checks = {check["check"]: check["status"] for check in verdict["checks"]}
    assert checks["accessibility"] == "unknown" and checks["schedule"] == "unknown"

    status, limited = post(app, "/v1/routes/multimodal", {"origin": origin, "destination": destination, "max_walk_m": 100})
    assert limited["itineraries"] == [] and limited["filtered_out"][0]["reason"] == "LIMIT:max_walk_m"


def test_no_connection_is_an_explicit_error(monkeypatch):
    monkeypatch.setattr(transit_module, "get_json", lambda *args, **kwargs: {"itineraries": [], "direct": []})
    with pytest.raises(ApiError) as error:
        TransitProvider("https://transit.example").plan((42.5, 1.5), (42.55, 1.53), NOW.astimezone(ZONE), False, 3, None, False)
    assert error.value.code == "NO_ROUTE_FOUND" and error.value.details["engine_reason"] == "NO_TRANSIT_CONNECTION"


def hourly(day: str) -> dict:
    return {
        "hourly": {
            "time": [f"{day}T{hour:02d}:00" for hour in range(24)],
            "temperature_2m": [10 + hour * 0.5 for hour in range(24)],
            "precipitation_probability": [80 if hour == 7 else 10 for hour in range(24)],
            "precipitation": [1.5 if hour == 7 else 0.0 for hour in range(24)],
            "wind_speed_10m": [12.0] * 24,
            "weather_code": [61 if hour == 7 else 2 for hour in range(24)],
        }
    }


def test_weather_sampling_caching_and_horizon(monkeypatch):
    calls = []

    def fake_get_json(url, params, timeout_s, contact=""):
        calls.append(params)
        return hourly(params["start_date"])

    monkeypatch.setattr(weather_module, "get_json", fake_get_json)
    provider = WeatherProvider(MemoryStore())
    moment = dt.datetime.now(dt.timezone.utc).replace(hour=7, minute=20, second=0, microsecond=0) + dt.timedelta(days=1)
    sample = provider.sample(42.5063, 1.5218, moment)
    assert sample["precip_probability_pct"] == 80 and sample["condition"] == "rain" and sample["wet"] is True and sample["temp_c"] == 13.5
    assert calls[0]["latitude"] == 42.5 and calls[0]["longitude"] == 1.5
    provider.sample(42.52, 1.53, moment.replace(hour=9))
    assert len(calls) == 1, "same 0.1-degree cell and day is served from the cache"
    assert provider.sample(42.5, 1.5, moment + dt.timedelta(days=40)) is None, "beyond the forecast horizon nothing is stated"


def test_weather_endpoint_and_ranking_penalty(monkeypatch):
    monkeypatch.setattr(weather_module, "get_json", lambda url, params, timeout_s, contact="": hourly(params["start_date"]))
    start = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=1)).replace(hour=6, minute=10, second=0, microsecond=0)
    store = MemoryStore()
    app = App(region_settings("ad", TARIFFS), store=store, weather=WeatherProvider(store), clock=lambda: start)
    origin, destination = {"lat": 42.5063, "lon": 1.5218}, {"lat": 42.5360, "lon": 1.5836}
    local = start.astimezone(ZONE).strftime("%Y-%m-%dT%H:%M")
    _, body = post(app, "/v1/routes", {"origin": origin, "destination": destination, "mode": "bicycle", "time": {"type": "depart_at", "local_datetime": local}})
    route = body["routes"][0]
    status, weather = post(app, "/v1/weather/route", {"route_ids": [route["route_id"]]})
    report = weather["weather"][0]
    assert status == 200 and report["forecast_available"] is True and len(report["samples"]) == 3
    assert report["exposure"]["outdoor_minutes"] == round(route["duration_s"] / 60)
    assert 0 <= report["exposure"]["wet_outdoor_minutes"] <= report["exposure"]["outdoor_minutes"]

    _, ranked = post(app, "/v1/routes/rank", {"route_ids": [route["route_id"]]})
    assert ranked["ranking"][0]["breakdown"]["weather"] == float(report["exposure"]["wet_outdoor_minutes"])
    _, dry = post(app, "/v1/routes/rank", {"route_ids": [route["route_id"]], "use_weather": False})
    assert dry["ranking"][0]["breakdown"]["weather"] == 0.0
