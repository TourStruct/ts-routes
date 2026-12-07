"""The indicative timetable layer: pure logic with a stand-in street engine, plus the shipped Sri Lanka file."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import pytest

from tsroutes.errors import ApiError
from tsroutes.geo import haversine_m
from tsroutes.timetable import ScheduledTransit

ROOT = Path(__file__).resolve().parent.parent
ZONE = dt.timezone(dt.timedelta(hours=5, minutes=30))
COLOMBO_FORT = (6.9337, 79.8500)
KANDY = (7.2896, 80.6322)


def street(a, b, mode):
    metres = round(((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5 * 111_000)
    return {"duration_s": round(metres / (1.4 if mode == "walk" else 8)), "distance_m": metres}


@pytest.fixture(scope="module")
def data() -> dict:
    return json.loads((ROOT / "config" / "transit" / "lk.json").read_text())


@pytest.fixture(scope="module")
def transit(data) -> ScheduledTransit:
    return ScheduledTransit(data, street)


def test_shipped_file_is_consistent(data):
    ids = {station["id"] for station in data["stations"]}
    assert data["status"] == "not-verified"
    untimed = [service["id"] for service in data["services"] if not (service.get("departures") or service.get("window"))]
    assert untimed == []  # Peradeniya now rides on the Main Line trains, which carry their own times
    for service in data["services"]:
        assert service["from"] in ids and service["to"] in ids
        low, high = service["duration_min"]
        assert 0 < low <= high
    for station in data["stations"]:
        assert 5.5 < station["lat"] < 10.0 and 79.0 < station["lon"] < 82.2


def test_next_train_from_colombo_fort_to_kandy(transit):
    when = dt.datetime(2026, 12, 7, 6, 0, tzinfo=ZONE)
    first = [item for item in transit.plan(COLOMBO_FORT, KANDY, when, False, 9, None, False) if item["legs"][1]["mode"] == "rail"][0]
    assert first["summary"]["mode_label"] == "transit"
    assert [leg["mode"] for leg in first["legs"]] == ["walk", "rail", "walk"]
    assert first["legs"][1]["depart_at"].startswith("2026-12-07T07:00")
    assert "INDICATIVE_TIMETABLE" in first["summary"]["caveats"]
    assert "TIMETABLE_UNVERIFIED" in first["summary"]["caveats"]


def test_late_request_rolls_to_next_day(transit):
    when = dt.datetime(2026, 12, 7, 20, 0, tzinfo=ZONE)
    trains = [item for item in transit.plan(COLOMBO_FORT, KANDY, when, False, 9, None, False) if item["legs"][1]["mode"] == "rail"]
    # Tonight's Night Mail 1045 passes Peradeniya Junction without going into Kandy; the first train that does is tomorrow's 05:55.
    assert trains[0]["legs"][1]["depart_at"].startswith("2026-12-07T20:30") and trains[0]["legs"][1]["to"] == "Peradeniya"
    assert [item for item in trains if item["legs"][1]["to"] == "Kandy"][0]["legs"][1]["depart_at"].startswith("2026-12-08T05:55")


def test_far_access_is_driven(transit):
    far = (6.9, 79.95)
    first = transit.plan(far, KANDY, dt.datetime(2026, 12, 7, 6, 0, tzinfo=ZONE), False, 1, None, False)[0]
    assert first["legs"][0]["mode"] == "car"


def test_rail_is_offered_back_to_colombo_now_the_main_line_has_down_trains(transit):
    found = transit.plan(KANDY, COLOMBO_FORT, dt.datetime(2026, 12, 7, 6, 0, tzinfo=ZONE), False, 9, None, False)
    rail = [item for item in found if item["legs"][1]["mode"] == "rail"]
    assert rail and rail[0]["legs"][1]["depart_at"].startswith("2026-12-07T06:15")  # train 1030, Kandy 06:15
    assert any(item["legs"][1]["mode"] == "bus" for item in found)


def test_no_service_between_unconnected_stations(transit):  # Ella to Pottuvil: the Pottuvil bus only runs to Colombo
    with pytest.raises(ApiError) as caught:
        transit.plan((6.8756, 81.0472), (6.8726, 81.8337), dt.datetime(2026, 12, 7, 6, 0, tzinfo=ZONE), False, 1, None, False)
    assert caught.value.code == "NO_ROUTE_FOUND"


def test_bus_has_estimated_wait_and_runs_both_ways(transit):
    pettah, kandy_bus = (6.9355, 79.8548), (7.2913, 80.6335)
    for a, b in ((pettah, kandy_bus), (kandy_bus, pettah)):
        found = transit.plan(a, b, dt.datetime(2026, 12, 7, 9, 0, tzinfo=ZONE), False, 5, None, False)
        bus = [item for item in found if item["legs"][1]["mode"] == "bus"]
        assert bus and "WAIT_ESTIMATED" in bus[0]["summary"]["caveats"]


def test_arrive_by_leaves_in_time(transit):
    when = dt.datetime(2026, 12, 7, 12, 0, tzinfo=ZONE)
    first = transit.plan(COLOMBO_FORT, KANDY, when, True, 1, None, False)[0]
    assert first["summary"]["arrive_at"] <= when.isoformat(timespec="seconds")


def test_sri_lanka_end_to_end_through_the_api(data):
    """Real street engine: a walk to Colombo Fort, the train, and a drive from Kandy station."""
    import copy

    from conftest import NOW, region_settings
    from tsroutes.service import App

    settings = region_settings("lk")
    settings.region = {**copy.deepcopy(settings.region), "timetable": data}
    app = App(settings, clock=lambda: NOW)
    answer = app.get_multi_modal_route({"origin": {"lat": 6.9350, "lon": 79.8490}, "destination": {"lat": 7.2896, "lon": 80.6322}, "time": {"type": "depart_at", "local_datetime": "2026-12-07T05:00"}})
    assert answer["itineraries"], answer
    best = answer["itineraries"][0]
    assert best["mode_label"] == "transit" and "INDICATIVE_TIMETABLE" in best["caveats"]


def _two_ride_data() -> dict:
    stations = [
        {"id": "a", "name": "A", "mode": "rail", "lat": 6.0, "lon": 80.0},
        {"id": "h", "name": "Hub", "mode": "rail", "lat": 6.5, "lon": 80.0},
        {"id": "b", "name": "B", "mode": "rail", "lat": 7.0, "lon": 80.0},
    ]
    services = [
        {"id": "a-h", "mode": "rail", "line": "L1", "from": "a", "to": "h", "departures": ["08:00"], "duration_min": [60, 60]},
        {"id": "h-b", "mode": "rail", "line": "L2", "from": "h", "to": "b", "departures": ["09:05", "09:30"], "duration_min": [30, 30]},
    ]
    return {"status": "indicative", "stations": stations, "services": services}


def test_one_change_waits_for_a_connection_that_allows_the_transfer_time():
    transit = ScheduledTransit(_two_ride_data(), street)
    when = dt.datetime(2026, 12, 7, 7, 0, tzinfo=ZONE)
    found = transit.plan((6.0, 80.0), (7.0, 80.0), when, False, 1, None, False)[0]
    assert found["summary"]["transfers"] == 1
    assert [leg["mode"] for leg in found["legs"]] == ["walk", "rail", "rail", "walk"]
    assert found["legs"][1]["arrive_at"].startswith("2026-12-07T09:00")
    assert found["legs"][2]["depart_at"].startswith("2026-12-07T09:30")  # 09:05 leaves inside the 10 minute change
    assert "TRANSFER_TIME_ASSUMED" in found["summary"]["caveats"]
    assert found["summary"]["wait_duration_s"] == 40 * 60  # 30 minutes at the hub plus 10 minutes of boarding time at the start


def test_no_change_allowed_means_no_two_ride_trip():
    transit = ScheduledTransit(_two_ride_data(), street)
    with pytest.raises(ApiError):
        transit.plan((6.0, 80.0), (7.0, 80.0), dt.datetime(2026, 12, 7, 7, 0, tzinfo=ZONE), False, 1, 0, False)


def test_arrive_by_with_a_change():
    transit = ScheduledTransit(_two_ride_data(), street)
    when = dt.datetime(2026, 12, 7, 10, 30, tzinfo=ZONE)
    found = transit.plan((6.0, 80.0), (7.0, 80.0), when, True, 1, None, False)[0]
    assert found["summary"]["arrive_at"] <= when.isoformat(timespec="seconds")
    assert found["summary"]["transfers"] == 1


def test_real_file_joins_negombo_to_kandy_through_colombo():
    transit_data = json.loads((ROOT / "config" / "transit" / "lk.json").read_text())
    transit = ScheduledTransit(transit_data, street)
    negombo = next(s for s in transit_data["stations"] if s["id"] == "negombo-bus")
    kandy = next(s for s in transit_data["stations"] if s["id"] == "kandy-bus")
    found = transit.plan((negombo["lat"], negombo["lon"]), (kandy["lat"], kandy["lon"]), dt.datetime(2026, 12, 7, 9, 0, tzinfo=ZONE), False, 5, None, False)
    assert any(item["summary"]["transfers"] == 1 for item in found)


def test_panadura_to_kelaniya_through_colombo_fort_uses_each_trains_own_minutes(data):
    transit = ScheduledTransit(data, street)
    panadura, kelaniya = (6.7124, 79.9046), (6.9611, 79.8945)
    options = transit.plan(panadura, kelaniya, dt.datetime(2026, 12, 7, 9, 0, tzinfo=ZONE), False, 5, None, False)
    assert {item["summary"]["transfers"] for item in options} == {0, 1}  # train then a drive, or two trains with a change
    found = next(item for item in options if item["summary"]["transfers"] == 1)
    rides = [leg for leg in found["legs"] if leg["mode"] == "rail"]
    assert [ride["from"] for ride in rides] == ["Panadura", "Colombo Fort"]
    assert [ride["to"] for ride in rides] == ["Colombo Fort", "Kelaniya"]
    assert rides[0]["depart_at"].startswith("2026-12-07T09:15") and rides[0]["duration_s"] == 58 * 60  # 09:03 is missed after the walk and boarding time; the 09:15 slow train takes 58 minutes
    assert rides[1]["depart_at"] >= rides[0]["arrive_at"]


def test_traveller_is_at_the_station_ten_minutes_before_the_first_ride(transit):
    when = dt.datetime(2026, 12, 7, 6, 0, tzinfo=ZONE)
    first = [item for item in transit.plan(COLOMBO_FORT, KANDY, when, False, 9, None, False) if item["legs"][1]["mode"] == "rail"][0]
    leave = dt.datetime.fromisoformat(first["legs"][0]["depart_at"])
    ride_departs = dt.datetime.fromisoformat(first["legs"][1]["depart_at"])
    assert ride_departs - leave >= dt.timedelta(seconds=first["legs"][0]["duration_s"]) + dt.timedelta(minutes=10)


def test_a_drive_to_or_from_a_station_carries_the_no_live_traffic_caveat(transit):
    far = (6.9, 79.95)
    drive = transit.plan(far, KANDY, dt.datetime(2026, 12, 7, 6, 0, tzinfo=ZONE), False, 1, None, False)[0]
    assert drive["legs"][0]["mode"] == "car" and "NO_LIVE_TRAFFIC" in drive["summary"]["caveats"]
    walk_only = transit.plan(COLOMBO_FORT, KANDY, dt.datetime(2026, 12, 7, 6, 0, tzinfo=ZONE), False, 9, None, False)
    rail = [item for item in walk_only if item["legs"][0]["mode"] == "walk" and item["legs"][-1]["mode"] == "walk"][0]
    assert "NO_LIVE_TRAFFIC" not in rail["summary"]["caveats"]


# China: frequency-only high-speed lines between large-city stations.
SHANGHAI = dt.timezone(dt.timedelta(hours=8))


@pytest.fixture(scope="module")
def cn_data() -> dict:
    return json.loads((ROOT / "config" / "transit" / "cn.json").read_text())


def _cn_point(data: dict, station_id: str) -> tuple[float, float]:
    station = next(s for s in data["stations"] if s["id"] == station_id)
    return station["lat"], station["lon"]


def test_china_file_is_consistent(cn_data):
    ids = {station["id"] for station in cn_data["stations"]}
    assert cn_data["status"] == "not-verified" and cn_data["time_zone"] == "Asia/Shanghai"
    assert len(ids) == len(cn_data["stations"])
    for station in cn_data["stations"]:
        assert 18.0 < station["lat"] < 54.0 and 73.0 < station["lon"] < 135.0
        assert station["osm"].startswith(("node/", "way/"))
    for service in cn_data["services"]:
        assert service["from"] in ids and service["to"] in ids
        assert not service["departures"] and service["window"] and service["both_ways"]
        low, high = service["duration_min"]
        assert 0 < low <= high
        assert service["window"][0] < service["window"][1]


def test_china_beijing_to_shanghai_is_one_ride_with_an_estimated_wait(cn_data):
    transit = ScheduledTransit(cn_data, street)
    found = transit.plan(_cn_point(cn_data, "beijing-south"), _cn_point(cn_data, "shanghai-hongqiao"), dt.datetime(2026, 12, 7, 8, 0, tzinfo=SHANGHAI), False, 3, None, False)
    best = found[0]
    assert best["summary"]["transfers"] == 0
    assert [leg["mode"] for leg in best["legs"]] == ["walk", "rail", "walk"]
    assert best["legs"][1]["duration_range_min"] == [270, 360]
    for caveat in ("INDICATIVE_TIMETABLE", "TIMETABLE_UNVERIFIED", "WAIT_ESTIMATED"):
        assert caveat in best["summary"]["caveats"]


def test_china_beijing_to_chengdu_changes_once(cn_data):
    transit = ScheduledTransit(cn_data, street)
    found = transit.plan(_cn_point(cn_data, "beijing-west"), _cn_point(cn_data, "chengdu-east"), dt.datetime(2026, 12, 7, 7, 30, tzinfo=SHANGHAI), False, 3, None, False)
    assert found[0]["summary"]["transfers"] == 1
    assert "TRANSFER_TIME_ASSUMED" in found[0]["summary"]["caveats"]


def test_china_late_evening_rolls_to_the_next_morning(cn_data):
    transit = ScheduledTransit(cn_data, street)
    found = transit.plan(_cn_point(cn_data, "guangzhou-south"), _cn_point(cn_data, "shenzhen-north"), dt.datetime(2026, 12, 7, 23, 0, tzinfo=SHANGHAI), False, 1, 0, False)
    assert found[0]["legs"][1]["depart_at"].startswith("2026-12-08T06:")


def test_china_city_centre_reaches_a_station_up_to_thirty_km_away(cn_data):
    """Guangzhou Tianhe is about 17 km from Guangzhou South: beyond Sri Lanka's 15 km, inside China's 30 km."""
    assert cn_data["max_access_m"] == 30_000
    transit = ScheduledTransit(cn_data, street)
    found = transit.plan((23.135, 113.327), (22.541, 114.058), dt.datetime(2026, 12, 8, 8, 0, tzinfo=SHANGHAI), False, 5, None, False)
    assert found
    rides = {(leg["from"], leg["to"]) for item in found for leg in item["legs"] if leg["mode"] == "rail"}
    assert ("Guangzhou East (广州东站)", "Shenzhen (深圳站, Luohu)") in rides or ("Guangzhou South (广州南站)", "Shenzhen Futian (福田站)") in rides


def test_a_file_without_its_own_limit_keeps_fifteen_km():
    data = _two_ride_data()
    transit = ScheduledTransit(data, street)
    with pytest.raises(ApiError):
        transit.plan((5.8, 80.0), (7.0, 80.0), dt.datetime(2026, 12, 7, 7, 0, tzinfo=ZONE), False, 1, None, False)  # about 22 km from A


# Japan: frequency-only Shinkansen, limited-express lines and highway buses.
TOKYO_ZONE = dt.timezone(dt.timedelta(hours=9))


@pytest.fixture(scope="module")
def jp_data() -> dict:
    return json.loads((ROOT / "config" / "transit" / "jp.json").read_text())


def test_japan_file_is_consistent(jp_data):
    ids = {station["id"] for station in jp_data["stations"]}
    assert jp_data["status"] == "not-verified" and jp_data["time_zone"] == "Asia/Tokyo"
    assert len(ids) == len(jp_data["stations"])
    for station in jp_data["stations"]:
        assert 24.0 < station["lat"] < 46.0 and 122.0 < station["lon"] < 146.0
        assert station["osm"].startswith(("node/", "way/")) and station["position"] == "OpenStreetMap"
    assert len({service["id"] for service in jp_data["services"]}) == len(jp_data["services"])
    for service in jp_data["services"]:
        assert service["from"] in ids and service["to"] in ids
        assert not service["departures"] and service["window"] and service["both_ways"]
        low, high = service["duration_min"]
        assert 0 < low <= high
        assert service["window"][0] < service["window"][1]


def test_japan_tokyo_to_kyoto_is_one_shinkansen_ride(jp_data):
    transit = ScheduledTransit(jp_data, street)
    found = transit.plan(_cn_point(jp_data, "tokyo"), _cn_point(jp_data, "kyoto"), dt.datetime(2026, 12, 7, 8, 0, tzinfo=TOKYO_ZONE), False, 3, None, False)
    best = found[0]
    assert best["summary"]["transfers"] == 0
    assert best["legs"][1]["line"] == "Tokaido Shinkansen"
    for caveat in ("INDICATIVE_TIMETABLE", "TIMETABLE_UNVERIFIED", "WAIT_ESTIMATED"):
        assert caveat in best["summary"]["caveats"]


def test_japan_hiroshima_to_miyajimaguchi_and_kyoto_to_nara(jp_data):
    transit = ScheduledTransit(jp_data, street)
    when = dt.datetime(2026, 12, 7, 9, 0, tzinfo=TOKYO_ZONE)
    miyajima = transit.plan(_cn_point(jp_data, "hiroshima"), _cn_point(jp_data, "miyajimaguchi"), when, False, 1, 0, False)
    assert miyajima[0]["legs"][1]["line"] == "JR Sanyo Line"
    nara = transit.plan(_cn_point(jp_data, "kyoto"), _cn_point(jp_data, "nara"), when, False, 3, 0, False)
    assert {item["legs"][1]["line"] for item in nara} >= {"JR Nara Line"}


def test_japan_tokyo_to_takayama_changes_once_at_nagoya(jp_data):
    transit = ScheduledTransit(jp_data, street)
    found = transit.plan(_cn_point(jp_data, "tokyo"), _cn_point(jp_data, "takayama"), dt.datetime(2026, 12, 7, 7, 30, tzinfo=TOKYO_ZONE), False, 3, None, False)
    assert found[0]["summary"]["transfers"] == 1
    assert "TRANSFER_TIME_ASSUMED" in found[0]["summary"]["caveats"]


def test_japan_shirakawago_is_a_bus_and_rolls_to_the_next_morning(jp_data):
    transit = ScheduledTransit(jp_data, street)
    found = transit.plan(_cn_point(jp_data, "takayama"), _cn_point(jp_data, "shirakawago-bus"), dt.datetime(2026, 12, 7, 19, 0, tzinfo=TOKYO_ZONE), False, 1, 0, False)
    assert found[0]["legs"][1]["mode"] == "bus"
    assert found[0]["legs"][1]["depart_at"].startswith("2026-12-08T08:")


# Malaysia: KTMB ETS and East Coast trains with each train's own clock time and minutes, KLIA Ekspres and express buses by interval.
KL_ZONE = dt.timezone(dt.timedelta(hours=8))


@pytest.fixture(scope="module")
def my_data() -> dict:
    return json.loads((ROOT / "config" / "transit" / "my.json").read_text())


def test_malaysia_file_is_consistent(my_data):
    ids = {station["id"] for station in my_data["stations"]}
    assert my_data["status"] == "not-verified" and my_data["time_zone"] == "Asia/Kuala_Lumpur"
    assert len(ids) == len(my_data["stations"])
    for station in my_data["stations"]:
        assert 0.8 < station["lat"] < 7.4 and 99.6 < station["lon"] < 104.6  # peninsular Malaysia; no Singapore station
        assert not (1.15 < station["lat"] < 1.45 and 103.6 < station["lon"] < 104.1)  # Singapore, south of the Johor Strait
        assert station["osm"].startswith(("node/", "way/")) and station["position"] == "OpenStreetMap"
    assert len({service["id"] for service in my_data["services"]}) == len(my_data["services"])
    for service in my_data["services"]:
        assert service["from"] in ids and service["to"] in ids
        low, high = service["duration_min"]
        assert 0 < low <= high
        if service["departures"]:  # a timetabled train runs one way only, each departure with its own minutes
            assert not service.get("both_ways")
            assert all(low <= item["minutes"] <= high for item in service["departures"])
        else:
            assert service["window"] and service["both_ways"]


def test_malaysia_kl_sentral_to_ipoh_takes_the_next_ets_and_its_own_minutes(my_data):
    transit = ScheduledTransit(my_data, street)
    found = transit.plan(_cn_point(my_data, "kl-sentral"), _cn_point(my_data, "ipoh"), dt.datetime(2026, 12, 7, 11, 30, tzinfo=KL_ZONE), False, 1, 0, False)
    ride = found[0]["legs"][1]
    assert ride["line"] == "KTM ETS"
    assert ride["depart_at"].startswith("2026-12-07T11:40") and ride["arrive_at"].startswith("2026-12-07T13:41")  # EX9108, the express
    assert "WAIT_ESTIMATED" not in found[0]["summary"]["caveats"]


def test_malaysia_kl_to_butterworth_and_kl_to_melaka(my_data):
    transit = ScheduledTransit(my_data, street)
    when = dt.datetime(2026, 12, 7, 9, 0, tzinfo=KL_ZONE)
    north = transit.plan(_cn_point(my_data, "kl-sentral"), _cn_point(my_data, "butterworth"), when, False, 1, 0, False)
    assert north[0]["legs"][1]["line"] == "KTM ETS" and north[0]["legs"][1]["depart_at"].startswith("2026-12-07T11:40")
    melaka = transit.plan(_cn_point(my_data, "tbs"), _cn_point(my_data, "melaka-sentral"), when, False, 1, 0, False)
    assert melaka[0]["legs"][1]["mode"] == "bus" and "WAIT_ESTIMATED" in melaka[0]["summary"]["caveats"]


def test_malaysia_jungle_line_overnight_train_arrives_the_next_morning(my_data):
    transit = ScheduledTransit(my_data, street)
    found = transit.plan(_cn_point(my_data, "gemas"), _cn_point(my_data, "wakaf-bharu"), dt.datetime(2026, 12, 7, 20, 0, tzinfo=KL_ZONE), False, 1, 0, False)
    ride = found[0]["legs"][1]
    assert ride["depart_at"].startswith("2026-12-07T21:25") and ride["arrive_at"].startswith("2026-12-08T10:07")


# Klang Valley urban rail: lines with stop lists, interchanges between station entries, and one-change trips that never double back.
HOTEL_ROYAL_KL = (3.14525, 101.71239)
IPOH_OLD_TOWN = (4.5965, 101.0790)


def _station(data: dict, station_id: str) -> dict:
    return next(s for s in data["stations"] if s["id"] == station_id)


def test_malaysia_lines_and_interchanges_are_consistent(my_data):
    ids = {station["id"] for station in my_data["stations"]}
    for line in my_data["lines"]:
        assert set(line["stops"]) <= ids and len(set(line["stops"])) == len(line["stops"])
        if line.get("trips"):
            assert all(len(trip) == len(line["stops"]) for trip in line["trips"])
        else:
            assert line["minutes"][0] == 0 and line["minutes"] == sorted(line["minutes"]) and len(line["minutes"]) == len(line["stops"])
            assert line["both_ways"] and line["window"] and line["every_min"]
    for link in my_data["interchanges"]:
        a, b = (_station(my_data, station_id) for station_id in link["stations"])
        assert haversine_m(a["lat"], a["lon"], b["lat"], b["lon"]) <= 400 and 3 <= link["walk_min"] <= 10


def test_malaysia_hotel_near_bukit_bintang_takes_the_monorail_to_the_ets(my_data):
    transit = ScheduledTransit(my_data, street)
    best = transit.plan(HOTEL_ROYAL_KL, IPOH_OLD_TOWN, dt.datetime(2026, 12, 10, 9, 0, tzinfo=KL_ZONE), False, 3, None, False)[0]
    assert [leg["mode"] for leg in best["legs"]] == ["walk", "rail", "walk", "rail", "walk"]
    monorail, walk, ets = best["legs"][1:4]
    assert monorail["line"] == "KL Monorail" and monorail["from"] == "Bukit Bintang (Monorail)" and monorail["to"] == "KL Sentral (Monorail)"
    assert walk["to"] == "KL Sentral" and ets["line"] == "KTM ETS" and ets["to"] == "Ipoh"
    assert best["legs"][0]["distance_m"] < 400 and best["summary"]["transfers"] == 1


def test_malaysia_one_change_trips_never_ride_past_the_end_and_back(my_data):
    transit = ScheduledTransit(my_data, street)
    for leave in ("2026-12-10T06:00", "2026-12-10T09:00", "2026-12-10T13:00"):
        found = transit.plan(HOTEL_ROYAL_KL, IPOH_OLD_TOWN, dt.datetime.fromisoformat(leave).replace(tzinfo=KL_ZONE), False, 20, None, False)
        stations = {leg.get("to") for item in found for leg in item["legs"]} | {leg.get("from") for item in found for leg in item["legs"]}
        assert not stations & {"Taiping", "Kuala Kangsar", "Butterworth", "Seremban", "Pulau Sebang/Tampin"}, leave


def test_a_change_past_the_end_is_refused_but_a_genuine_change_is_kept():
    stations = [
        {"id": "a", "name": "A", "mode": "rail", "lat": 3.0, "lon": 101.0},
        {"id": "b", "name": "B", "mode": "rail", "lat": 4.0, "lon": 101.0},
        {"id": "c", "name": "C", "mode": "rail", "lat": 4.5, "lon": 101.0},
        {"id": "d", "name": "D", "mode": "rail", "lat": 4.0, "lon": 102.0},
    ]
    services = [
        {"id": "a-b", "mode": "rail", "line": "Main", "from": "a", "to": "b", "departures": ["10:00"], "duration_min": [60, 60]},
        {"id": "a-c", "mode": "rail", "line": "Main", "from": "a", "to": "c", "departures": ["08:00"], "duration_min": [80, 80]},
        {"id": "c-b", "mode": "rail", "line": "Main", "from": "c", "to": "b", "departures": ["09:30"], "duration_min": [20, 20]},
        {"id": "b-d", "mode": "rail", "line": "Branch", "from": "b", "to": "d", "departures": ["11:30"], "duration_min": [60, 60]},
    ]
    transit = ScheduledTransit({"status": "indicative", "stations": stations, "services": services}, street)
    when = dt.datetime(2026, 12, 7, 7, 0, tzinfo=KL_ZONE)
    to_b = transit.plan((3.0, 101.0), (4.0, 101.0), when, False, 9, None, False)
    assert [item["summary"]["transfers"] for item in to_b] == [0]  # A-C-B arrives 09:50, earlier, but rides past B and back
    to_d = transit.plan((3.0, 101.0), (4.0, 102.0), when, False, 9, None, False)
    assert to_d[0]["summary"]["transfers"] == 1 and [leg["to"] for leg in to_d[0]["legs"][1:3]] == ["B", "D"]


def test_an_interchange_walk_joins_two_station_entries():
    stations = [
        {"id": "x", "name": "X", "mode": "rail", "lat": 3.00, "lon": 101.00},
        {"id": "hub-metro", "name": "Hub (Metro)", "mode": "rail", "lat": 3.05, "lon": 101.00},
        {"id": "hub", "name": "Hub", "mode": "rail", "lat": 3.0518, "lon": 101.00},
        {"id": "far", "name": "Far", "mode": "rail", "lat": 4.0, "lon": 101.0},
    ]
    data = {
        "status": "indicative",
        "stations": stations,
        "services": [{"id": "hub-far", "mode": "rail", "line": "Intercity", "from": "hub", "to": "far", "departures": ["10:00"], "duration_min": [90, 90]}],
        "lines": [{"id": "metro", "mode": "rail", "line": "Metro", "stops": ["x", "hub-metro"], "minutes": [0, 12], "both_ways": True, "window": ["06:00", "23:30"], "every_min": [4, 8]}],
        "interchanges": [{"stations": ["hub-metro", "hub"], "walk_min": 4}],
    }
    found = ScheduledTransit(data, street).plan((3.0, 101.0), (4.0, 101.0), dt.datetime(2026, 12, 7, 9, 0, tzinfo=KL_ZONE), False, 1, None, False)[0]
    assert [leg["mode"] for leg in found["legs"]] == ["walk", "rail", "walk", "rail", "walk"]
    assert found["legs"][2]["from"] == "Hub (Metro)" and found["legs"][2]["to"] == "Hub" and found["legs"][2]["duration_s"] == 240
    assert found["legs"][1]["duration_s"] == 12 * 60 and found["legs"][3]["depart_at"].startswith("2026-12-07T10:00")


def test_malaysia_kl_sentral_to_klcc_rides_the_lrt(my_data):
    transit = ScheduledTransit(my_data, street)
    best = transit.plan((3.1340, 101.6865), (3.1580, 101.7119), dt.datetime(2026, 12, 10, 9, 0, tzinfo=KL_ZONE), False, 3, None, False)[0]
    ride = best["legs"][1]
    assert ride["line"] == "LRT Kelana Jaya Line" and ride["from"] == "KL Sentral (LRT)" and ride["to"] == "KLCC (LRT)"
    assert ride["duration_s"] == 11 * 60 and "car" not in {leg["mode"] for leg in best["legs"]}


def test_malaysia_komuter_rides_each_trains_own_times(my_data):
    transit = ScheduledTransit(my_data, street)
    tanjung_malim = next(s for s in my_data["stations"] if s["name"] == "Tanjung Malim (KTM Komuter)")
    found = transit.plan(_cn_point(my_data, "kl-sentral"), (tanjung_malim["lat"], tanjung_malim["lon"]), dt.datetime(2026, 12, 10, 9, 55, tzinfo=KL_ZONE), False, 1, 0, False)
    ride = found[0]["legs"][1]
    assert ride["line"].startswith("KTM Komuter Tanjung Malim") and ride["depart_at"].startswith("2026-12-10T10:10") and ride["arrive_at"].startswith("2026-12-10T11:35")


def test_a_window_that_ends_after_midnight_still_runs(my_data):
    transit = ScheduledTransit(my_data, street)
    found = transit.plan(_cn_point(my_data, "klia-t1"), _cn_point(my_data, "kl-sentral"), dt.datetime(2026, 12, 10, 9, 0, tzinfo=KL_ZONE), False, 5, 0, False)
    assert "KLIA Ekspres" in {item["legs"][1]["line"] for item in found}  # window 05:00-00:00


def test_with_a_change_the_traveller_leaves_late_enough_for_the_connection(my_data):
    transit = ScheduledTransit(my_data, street)
    found = transit.plan(HOTEL_ROYAL_KL, IPOH_OLD_TOWN, dt.datetime(2026, 12, 10, 6, 0, tzinfo=KL_ZONE), False, 5, None, False)
    monorail = next(item for item in found if item["legs"][1].get("line") == "KL Monorail")
    walk, ets = monorail["legs"][2], monorail["legs"][3]
    assert ets["depart_at"].startswith("2026-12-10T07:20")
    gap = dt.datetime.fromisoformat(ets["depart_at"]) - dt.datetime.fromisoformat(walk["arrive_at"])
    assert gap <= dt.timedelta(minutes=12)  # the ten minute change, not a 45 minute wait at KL Sentral


def test_no_walk_away_to_ride_back_to_the_station_next_to_the_start(my_data):
    transit = ScheduledTransit(my_data, street)
    found = transit.plan((3.1340, 101.6865), (4.5975, 101.0901), dt.datetime(2026, 12, 10, 9, 0, tzinfo=KL_ZONE), False, 10, None, False)
    for item in found:
        rides = [leg for leg in item["legs"] if leg.get("realtime") is False]
        assert rides[0]["from"] != "Kuala Lumpur (KTM Komuter)"  # 1 km from the start, only to ride back to KL Sentral beside it


def test_no_change_after_both_rides_pass_the_same_station(my_data):
    transit = ScheduledTransit(my_data, street)
    found = transit.plan(_cn_point(my_data, "kl-sentral"), _cn_point(my_data, "jerantut"), dt.datetime(2026, 12, 10, 7, 0, tzinfo=KL_ZONE), False, 10, None, False)
    changes = {leg["to"] for item in found for leg in item["legs"][1:2]}
    assert "JB Sentral (Johor Bahru)" not in changes and "Segamat" not in changes  # both rides would pass Gemas
    assert "Gemas" in changes


# Every leg carries its points, so a client can place the stations and draw the trip.


def _at(station: dict) -> dict:
    return {"lat": round(station["lat"], 6), "lon": round(station["lon"], 6)}


def street_with_shape(a, b, mode):
    return {**street(a, b, mode), "shape": f"shape:{mode}"}


def test_every_leg_carries_its_points_and_access_legs_their_street_line(my_data):
    transit = ScheduledTransit(my_data, street_with_shape)
    best = transit.plan(HOTEL_ROYAL_KL, IPOH_OLD_TOWN, dt.datetime(2026, 12, 10, 9, 0, tzinfo=KL_ZONE), False, 3, None, False)[0]
    first, monorail, walk, ets, last = best["legs"]
    bukit_bintang, kl_sentral_monorail = _station(my_data, "bukit-bintang-monorail"), _station(my_data, "kl-sentral-monorail")
    assert first["from_point"] == {"lat": HOTEL_ROYAL_KL[0], "lon": HOTEL_ROYAL_KL[1]}
    assert first["to_point"] == monorail["from_point"] == _at(bukit_bintang)
    assert monorail["to_point"] == walk["from_point"] == _at(kl_sentral_monorail)
    assert walk["to_point"] == ets["from_point"] and ets["to_point"] == last["from_point"]
    assert last["to_point"] == {"lat": IPOH_OLD_TOWN[0], "lon": IPOH_OLD_TOWN[1]}
    # The monorail's stops between Bukit Bintang and KL Sentral, in the order it calls at them.
    assert monorail["via_points"] == [
        _at(_station(my_data, stop))
        for stop in ("imbi-monorail", "hang-tuah-monorail", "maharajalela-monorail", "tun-sambanthan-monorail")
    ]
    assert "via_points" not in ets  # a service without a stop list draws straight between its two stations
    assert first["shape"] == last["shape"] == "shape:walk" and "shape" not in walk  # an interchange walk has no street line


def test_legs_without_a_street_line_leave_shape_out():
    transit = ScheduledTransit(_two_ride_data(), street)
    found = transit.plan((6.0, 80.0), (7.0, 80.0), dt.datetime(2026, 12, 7, 7, 0, tzinfo=ZONE), False, 1, None, False)[0]
    assert all("shape" not in leg for leg in found["legs"])
    assert found["legs"][1]["to_point"] == found["legs"][2]["from_point"] == {"lat": 6.5, "lon": 80.0}


# Thailand: SRT trains at each train's own time (Thai Tracks), Bangkok urban rail as frequency lines, interchanges with walks.
BKK_ZONE = dt.timezone(dt.timedelta(hours=7))
SIAM_SQUARE_HOTEL = (13.7445, 100.5326)
SUKHUMVIT_SOI_11 = (13.7437, 100.5546)


@pytest.fixture(scope="module")
def th_data() -> dict:
    return json.loads((ROOT / "config" / "transit" / "th.json").read_text())


def _th_plan(th_data, a, b, when, count=3):
    return ScheduledTransit(th_data, street).plan(a, b, dt.datetime.fromisoformat(when).replace(tzinfo=BKK_ZONE), False, count, None, False)


def test_thailand_file_is_consistent(th_data):
    ids = {station["id"] for station in th_data["stations"]}
    assert th_data["status"] == "not-verified" and th_data["time_zone"] == "Asia/Bangkok" and not th_data["services"]
    assert len(ids) == len(th_data["stations"])
    for station in th_data["stations"]:
        assert 5.6 < station["lat"] < 20.5 and 97.3 < station["lon"] < 105.7
        assert station["osm"].startswith(("node/", "way/")) and station["position"] == "OpenStreetMap"
    for line in th_data["lines"]:
        assert set(line["stops"]) <= ids and len(set(line["stops"])) == len(line["stops"])
        if line.get("trips"):
            assert all(len(trip) == len(line["stops"]) and sum(t is not None for t in trip) >= 2 for trip in line["trips"])
        else:
            assert line["minutes"][0] == 0 and line["minutes"] == sorted(line["minutes"]) and len(line["minutes"]) == len(line["stops"])
            assert line["both_ways"] and line["window"] and line["every_min"]
    for link in th_data["interchanges"]:
        a, b = (_station(th_data, station_id) for station_id in link["stations"])
        assert haversine_m(a["lat"], a["lon"], b["lat"], b["lon"]) <= 400 and 3 <= link["walk_min"] <= 10


def test_thailand_srt_lines_keep_every_train_in_stop_order(th_data):
    # A timed line lists its stops in the order every one of its trains calls: clock times rise, past midnight at most once.
    for line in (line for line in th_data["lines"] if line.get("trips")):
        for trip in line["trips"]:
            clock = [int(t[:-3]) * 60 + int(t[-2:]) for t in trip if t is not None]
            assert sum(b < a for a, b in zip(clock, clock[1:])) <= 1, (line["id"], trip)
            assert clock[-1] - clock[0] + (1440 if clock[-1] < clock[0] else 0) < 1440


def test_thailand_central_bangkok_to_chiang_mai_takes_the_morning_special_express(th_data):
    best = _th_plan(th_data, SIAM_SQUARE_HOTEL, (18.7877, 98.9933), "2026-12-10T07:00")[0]
    ride = [leg for leg in best["legs"] if leg["mode"] == "rail"][-1]
    assert ride["line"] == "SRT Northern Line" and ride["from"] == "Krung Thep Aphiwat Central" and ride["to"] == "Chiang Mai"
    assert ride["depart_at"].startswith("2026-12-10T07:30") and ride["arrive_at"].startswith("2026-12-10T17:50")  # Special Express 7
    assert ride["from_point"] and ride["to_point"] and ride["via_points"]


def test_thailand_evening_to_chiang_mai_rides_the_mrt_to_krung_thep_aphiwat(th_data):
    found = _th_plan(th_data, SIAM_SQUARE_HOTEL, (18.7877, 98.9933), "2026-12-10T16:00")
    mrt = next(item for item in found if any(leg.get("line") == "MRT Blue Line" for leg in item["legs"]))
    lines = [leg.get("line") for leg in mrt["legs"] if leg["mode"] == "rail"]
    assert lines == ["MRT Blue Line", "SRT Northern Line"] and mrt["summary"]["transfers"] == 1
    walk = next(leg for leg in mrt["legs"] if leg["mode"] == "walk" and leg.get("from") == "Bang Sue (MRT)")
    assert walk["to"] == "Krung Thep Aphiwat Central"


def test_thailand_sukhumvit_to_suvarnabhumi_on_the_airport_rail_link_never_doubles_back(th_data):
    found = _th_plan(th_data, SUKHUMVIT_SOI_11, (13.6900, 100.7501), "2026-12-10T09:00", 10)
    assert found[0]["legs"][1]["line"] == "Airport Rail Link" and found[0]["legs"][1]["to"] == "Suvarnabhumi Airport"
    for item in found:  # never west to Phaya Thai and back east past Makkasan
        assert not any(leg.get("to") in ("Phaya Thai (BTS)", "Phaya Thai (Airport Rail Link)") for leg in item["legs"]), item["legs"]


def test_thailand_day_trips_to_ayutthaya_kanchanaburi_and_pattaya(th_data):
    ayutthaya = _th_plan(th_data, SIAM_SQUARE_HOTEL, (14.3571, 100.5676), "2026-12-10T08:00")[0]
    assert [leg["to"] for leg in ayutthaya["legs"] if leg["mode"] == "rail"][-1] == "Ayutthaya"
    kwai = _th_plan(th_data, SIAM_SQUARE_HOTEL, (14.0408, 99.5037), "2026-12-10T06:00")[0]
    ride = kwai["legs"][1]
    assert ride["from"] == "Thon Buri" and ride["depart_at"].startswith("2026-12-10T07:45") and ride["to"].startswith("River Kwai Bridge")
    pattaya = _th_plan(th_data, SIAM_SQUARE_HOTEL, (12.9270, 100.8722), "2026-12-10T06:00")[0]
    assert pattaya["legs"][1]["from"] == "Bangkok (Hua Lamphong)" and pattaya["legs"][1]["to"] == "Pattaya"


# Sri Lanka Main Line: per-train lines Colombo Fort - Kandy / Peradeniya Junction - Hatton - Nanu Oya - Haputale - Ella - Badulla, both ways.
KANDY_PT = (7.2894, 80.6322)
ELLA_PT = (6.8761, 81.0475)
NANU_OYA_PT = (6.9423, 80.7439)
HATTON_PT = (6.8933, 80.5981)
HAPUTALE_PT = (6.7683, 80.9576)


def rail_legs(transit, origin, destination, hour, num=6):
    when = dt.datetime(2026, 12, 8, hour, 0, tzinfo=ZONE)
    return [[leg for leg in item["legs"] if leg["mode"] == "rail"] for item in transit.plan(origin, destination, when, False, num, None, False)]


def test_lk_main_line_lines_are_consistent(data):
    ids = {station["id"] for station in data["stations"]}
    assert len(data["lines"]) == 7
    for line in data["lines"]:
        assert set(line["stops"]) <= ids
        for trip in line["trips"]:
            assert len(trip) == len(line["stops"]) and sum(time is not None for time in trip) >= 2
    for station in ("ohiya", "idalgashinna", "demodara"):
        assert station in ids


def test_lk_kandy_to_ella_rides_the_kandy_trains_without_leaving_the_line(transit):
    first = rail_legs(transit, KANDY_PT, ELLA_PT, 6)[0]
    assert len(first) == 1 and first[0]["from"] == "Kandy"
    assert first[0]["depart_at"].startswith("2026-12-08T08:55")
    ella = [legs for legs in rail_legs(transit, KANDY_PT, ELLA_PT, 6) if legs[-1]["to"] == "Ella"]
    assert ella and ella[0][0]["arrive_at"].startswith("2026-12-08T16:18")


def test_lk_ella_trains_are_offered_from_nanu_oya_hatton_and_back_to_kandy(transit):
    assert any(legs[-1]["to"] == "Ella" for legs in rail_legs(transit, NANU_OYA_PT, ELLA_PT, 6))
    assert any(legs[0]["from"] == "Hatton" and legs[-1]["to"] == "Haputale" for legs in rail_legs(transit, HATTON_PT, HAPUTALE_PT, 6))
    back = [legs for legs in rail_legs(transit, ELLA_PT, KANDY_PT, 5) if legs[-1]["to"] == "Kandy"]
    assert back and back[0][0]["depart_at"].startswith("2026-12-08T06:51")


def test_lk_colombo_fort_to_kandy_and_galle_still_work(transit):
    kandy = [legs for legs in rail_legs(transit, COLOMBO_FORT, KANDY_PT, 6) if legs and legs[-1]["to"] == "Kandy"]
    assert kandy and kandy[0][0]["depart_at"].startswith("2026-12-08T07:00")
    assert rail_legs(transit, COLOMBO_FORT, (6.0329, 80.2168), 6)[0][0]["line"] == "Coast Line"
