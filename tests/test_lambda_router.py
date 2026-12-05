"""Lambda entry point and the optional multi-region router (regional functions invoked in-process)."""

import base64
import json

import pytest

import tsroutes.lambda_handler as lambda_handler
from tsroutes import router
from tsroutes.api import handle
from tsroutes.service import App

from conftest import NOW, ROOT, region_settings


@pytest.fixture
def lambda_env(monkeypatch):
    if not (ROOT / "data" / "ad" / "tiles.tar").exists():
        pytest.skip("Region 'ad' is not built.")
    monkeypatch.setenv("TSROUTES_DATA_DIR", str(ROOT / "data" / "ad"))
    monkeypatch.setenv("TSROUTES_REGION_CONFIG", str(ROOT / "config" / "regions" / "ad.json"))
    monkeypatch.setenv("TSROUTES_HANDLE_SECRET", "lambda-test")
    monkeypatch.delenv("TSROUTES_TABLE", raising=False)
    monkeypatch.setattr(lambda_handler, "_app", None)
    yield
    monkeypatch.setattr(lambda_handler, "_app", None)


def test_rest_api_event(lambda_env):
    event = {"httpMethod": "POST", "path": "/v1/locations/resolve", "queryStringParameters": None, "body": json.dumps({"query": "Ordino"}), "isBase64Encoded": False, "requestContext": {"requestId": "req-1"}}
    response = lambda_handler.handler(event)
    body = json.loads(response["body"])
    assert response["statusCode"] == 200 and response["headers"]["Content-Type"] == "application/json"
    assert body["candidates"][0]["name"] == "Ordino" and body["meta"]["request_id"] == "req-1"


def test_http_api_event_base_path_and_warm_ping(lambda_env):
    event = {"version": "2.0", "rawPath": "/prod/v1/coverage", "requestContext": {"http": {"method": "GET"}, "requestId": "req-2"}}
    response = lambda_handler.handler(event)
    assert response["statusCode"] == 200 and json.loads(response["body"])["regions"][0]["region"] == "ad"
    warm = lambda_handler.handler({"warm": True})
    assert warm["warm"] is True and warm["preload"]["done"] is True
    assert warm["preload"]["loaded_mb"] == warm["preload"]["total_mb"] > 0
    # Once the archive is loaded, the next ping reads nothing.
    assert lambda_handler.handler({"warm": True})["preload"]["read_mb"] == 0


def test_warm_ping_preload_can_be_switched_off(lambda_env, monkeypatch):
    monkeypatch.setenv("TSROUTES_PRELOAD_SECONDS", "0")
    preload = lambda_handler.handler({"warm": True})["preload"]
    assert preload["read_mb"] == 0 and preload["loaded_mb"] == 0 and preload["done"] is False


def test_preload_carries_on_where_it_stopped(tmp_path, monkeypatch):
    from tsroutes import engine as engine_module

    archive = tmp_path / "tiles.tar"
    archive.write_bytes(b"x" * 10_000_000)
    monkeypatch.setattr(engine_module, "PRELOAD_CHUNK_BYTES", 4_000_000)
    engine = engine_module.Engine(archive)
    clock = iter([0.0, 0.0, 99.0])  # start, one chunk fits in the budget, then time is up
    monkeypatch.setattr(engine_module.time, "perf_counter", lambda: next(clock, 99.0))
    first = engine.preload(1.0)
    assert first["loaded_mb"] == 4.0 and first["done"] is False
    monkeypatch.setattr(engine_module.time, "perf_counter", lambda: 0.0)
    second = engine.preload(1.0)
    assert second["done"] is True and second["loaded_mb"] == 10.0 and second["read_mb"] == 6.0


def test_preload_without_an_archive_reads_nothing(tmp_path):
    from tsroutes.engine import Engine

    assert Engine(tmp_path / "missing.tar").preload(5.0) == {"done": False, "read_mb": 0, "total_mb": 0}


class _FakeEngine:
    def __init__(self, result):
        self.result = result

    def _get_actor(self):
        return None

    def preload(self, budget_s):
        return dict(self.result)


class _FakeApp:
    def __init__(self, result):
        self.engine = _FakeEngine(result)


class _Context:
    function_name = "tsroutes-cn"


def _warm_handler(result):
    sent = []
    handler = lambda_handler.make_handler(lambda: _FakeApp(result), send_next_ping=lambda context, hop: sent.append((context.function_name, hop)))
    return handler, sent


def test_unfinished_preload_sends_the_next_ping_at_once():
    handler, sent = _warm_handler({"done": False, "read_mb": 170.0, "loaded_mb": 170.0, "total_mb": 3768.5})
    assert handler({"warm": True}, _Context())["preload"]["next_ping"] == 1
    assert handler({"warm": True, "preload_hop": 4}, _Context())["preload"]["next_ping"] == 5
    assert sent == [("tsroutes-cn", 1), ("tsroutes-cn", 5)]


def test_no_next_ping_when_done_idle_off_or_at_the_hop_limit():
    done, sent_done = _warm_handler({"done": True, "read_mb": 20.0, "loaded_mb": 3768.5, "total_mb": 3768.5})
    done({"warm": True}, _Context())
    idle, sent_idle = _warm_handler({"done": False, "read_mb": 0, "loaded_mb": 0, "total_mb": 3768.5})  # preload switched off
    idle({"warm": True}, _Context())
    busy, sent_busy = _warm_handler({"done": False, "read_mb": 170.0, "loaded_mb": 170.0, "total_mb": 3768.5})
    busy({"warm": True, "preload_hop": lambda_handler.PRELOAD_MAX_HOPS}, _Context())
    busy({"warm": True}, None)  # no Lambda context, as in a local run
    assert sent_done == sent_idle == sent_busy == []


def test_a_failed_next_ping_does_not_fail_the_warm_ping():
    def refuse(context, hop):
        raise RuntimeError("AccessDenied")

    handler = lambda_handler.make_handler(lambda: _FakeApp({"done": False, "read_mb": 170.0, "loaded_mb": 170.0, "total_mb": 3768.5}), send_next_ping=refuse)
    answer = handler({"warm": True}, _Context())
    assert answer["warm"] is True and "next_ping" not in answer["preload"]


def test_bad_json_body_is_a_400(lambda_env):
    response = lambda_handler.handler({"httpMethod": "POST", "path": "/v1/routes", "body": "{not json", "requestContext": {}})
    assert response["statusCode"] == 400 and json.loads(response["body"])["error"]["code"] == "INVALID_INPUT"


def test_base64_bodies_are_decoded_and_bad_encoding_is_a_400(lambda_env):
    event = {"httpMethod": "POST", "path": "/v1/locations/resolve", "body": base64.b64encode(json.dumps({"query": "Ordino"}).encode()).decode(), "isBase64Encoded": True, "requestContext": {}}
    response = lambda_handler.handler(event)
    assert response["statusCode"] == 200 and json.loads(response["body"])["candidates"][0]["name"] == "Ordino"
    for bad in ("not-valid-base64!!!", base64.b64encode(b"\xff\xfe").decode()):
        response = lambda_handler.handler({**event, "body": bad})
        assert response["statusCode"] == 400 and json.loads(response["body"])["error"]["code"] == "INVALID_INPUT"


FAKE_REGIONS = {"ad": {"function": "f-ad", "bbox": [1.4, 42.4, 1.8, 42.7]}, "ie": {"function": "f-ie", "bbox": [-10.7, 51.3, -5.9, 55.5]}}


def _fake_response(status: int, body: dict) -> dict:
    return {"statusCode": status, "body": json.dumps(body)}


def test_router_rejects_bad_base64_without_invoking_a_region():
    invoked = []
    response = router.route({"httpMethod": "POST", "path": "/v1/routes", "body": "not-valid-base64!!!", "isBase64Encoded": True}, FAKE_REGIONS, lambda name, event: invoked.append(name))
    assert response["statusCode"] == 400 and json.loads(response["body"])["error"]["code"] == "INVALID_INPUT" and invoked == []


def test_router_reports_regions_that_failed_during_fan_out():
    def invoke(function_name, event):
        if function_name == "f-ie":
            raise RuntimeError("throttled")
        return _fake_response(200, {"ok": True, "regions": [{"region": "ad"}], "warnings": [], "meta": {"region": "ad"}})

    response = router.route({"httpMethod": "GET", "path": "/v1/coverage"}, FAKE_REGIONS, invoke)
    body = json.loads(response["body"])
    assert response["statusCode"] == 200 and [region["region"] for region in body["regions"]] == ["ad"]
    assert body["warnings"] == [{"code": "REGIONS_UNAVAILABLE", "message": "Some regions could not answer; results cover the other regions only.", "regions": ["ie"]}]
    assert body["meta"]["region"] == "ad"


def test_router_fan_out_treats_not_found_as_no_results_but_not_outages():
    not_found = _fake_response(404, {"ok": False, "error": {"code": "LOCATION_NOT_FOUND"}})
    unavailable = _fake_response(503, {"ok": False, "error": {"code": "UPSTREAM_UNAVAILABLE"}})
    found = _fake_response(200, {"ok": True, "candidates": [{"confidence": 0.9}], "warnings": [], "meta": {"region": "ad"}})
    request = {"httpMethod": "POST", "path": "/v1/locations/resolve", "body": json.dumps({"query": "Ordino"})}

    response = router.route(request, FAKE_REGIONS, lambda name, event: found if name == "f-ad" else not_found)
    body = json.loads(response["body"])
    assert response["statusCode"] == 200 and body["warnings"] == [] and body["meta"]["region"] == "ad,ie"

    response = router.route(request, FAKE_REGIONS, lambda name, event: not_found if name == "f-ad" else unavailable)
    assert response["statusCode"] == 503, "a missing region must not be reported as 'not found'"


@pytest.fixture(scope="module")
def two_regions():
    apps = {name: App(region_settings(name), clock=lambda: NOW) for name in ("ad", "ie")}
    config = {name: {"function": f"tsroutes-{name}", "bbox": app.settings.manifest["bbox"]} for name, app in apps.items()}
    invoked = []

    def invoke(function_name, event):
        invoked.append(function_name)
        status, payload = handle(apps[function_name.removeprefix("tsroutes-")], event["httpMethod"], event["path"], event.get("queryStringParameters") or {}, event.get("body"))
        return {"statusCode": status, "body": json.dumps(payload)}

    def send(method, path, body=None):
        invoked.clear()
        response = router.route({"httpMethod": method, "path": path, "body": json.dumps(body) if body is not None else None}, config, invoke)
        return response["statusCode"], json.loads(response["body"]), list(invoked)

    return send


def test_router_sends_coordinates_to_the_right_region(two_regions):
    status, body, invoked = two_regions("POST", "/v1/routes", {"origin": {"lat": 53.3498, "lon": -6.2603}, "destination": {"lat": 53.2949, "lon": -6.1339}, "mode": "car"})
    assert status == 200 and invoked == ["tsroutes-ie"] and body["routes"][0]["route_id"].startswith("rt_ie_")
    route_id = body["routes"][0]["route_id"]
    status, body, invoked = two_regions("GET", f"/v1/routes/{route_id}")
    assert status == 200 and invoked == ["tsroutes-ie"]
    status, body, invoked = two_regions("POST", "/v1/costs/estimate", {"route_ids": [route_id]})
    assert status == 200 and invoked == ["tsroutes-ie"]


def test_router_fans_out_searches_and_coverage(two_regions):
    status, body, invoked = two_regions("POST", "/v1/locations/resolve", {"query": "Ordino", "limit": 2})
    assert status == 200 and sorted(invoked) == ["tsroutes-ad", "tsroutes-ie"]
    assert body["candidates"][0]["location_id"].startswith("loc_ad_")
    status, body, invoked = two_regions("POST", "/v1/locations/resolve", {"query": "Galway", "limit": 1})
    assert body["candidates"][0]["location_id"].startswith("loc_ie_")
    status, body, invoked = two_regions("GET", "/v1/coverage")
    assert status == 200 and sorted(region["region"] for region in body["regions"]) == ["ad", "ie"]


def test_router_rejects_cross_region_and_out_of_coverage(two_regions):
    _, andorra, _ = two_regions("POST", "/v1/locations/resolve", {"query": "Ordino", "limit": 1})
    _, ireland, _ = two_regions("POST", "/v1/locations/resolve", {"query": "Galway", "limit": 1})
    request = {"origin": {"location_id": andorra["candidates"][0]["location_id"]}, "destination": {"location_id": ireland["candidates"][0]["location_id"]}, "mode": "car"}
    status, body, invoked = two_regions("POST", "/v1/routes", request)
    assert status == 422 and body["error"]["code"] == "CROSS_REGION_NOT_SUPPORTED" and invoked == []
    status, body, invoked = two_regions("POST", "/v1/routes", {"origin": {"lat": 35.68, "lon": 139.76}, "destination": {"lat": 35.6, "lon": 139.7}, "mode": "car"})
    assert status == 422 and body["error"]["code"] == "OUT_OF_COVERAGE" and invoked == []
    status, body, invoked = two_regions("POST", "/v1/routes/rank", {"route_ids": []})
    assert status == 400 and invoked == []
