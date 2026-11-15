"""Client keys, metering, cost estimates and the admin API."""

import datetime as dt
import importlib.util
import json
import os
import sys

import pytest

from tsroutes.platform import auth, pricing
from tsroutes.platform.admin import AdminApp
from tsroutes.platform.clients import ClientError, ClientRegistry
from tsroutes.platform.keys import ApiGatewayKeys, LocalKeys
from tsroutes.platform.project import ProjectError, load_project
from tsroutes.platform.table import DynamoPlatformTable, MemoryPlatformTable

from conftest import ROOT

PLANS = {"starter": {"requests_per_day": 3, "requests_per_second": 2, "burst": 5}, "pro": {"requests_per_day": 1000, "requests_per_second": 20, "burst": 50}}


class Clock:
    def __init__(self):
        self.now = dt.datetime(2026, 11, 16, 9, 0, tzinfo=dt.timezone.utc)

    def __call__(self):
        return self.now

    def advance(self, **kwargs):
        self.now += dt.timedelta(**kwargs)


# ------------------------------------------------------------------ sign-in

def test_password_is_hashed_and_verified():
    record = auth.new_login_record("admin", "correct horse")
    assert "correct horse" not in json.dumps(record) and len(record["password_scrypt"]) == 64
    assert auth.verify_password(record, "admin", "correct horse")
    assert not auth.verify_password(record, "admin", "wrong")
    assert not auth.verify_password(record, "root", "correct horse")


def test_session_tokens_expire_and_cannot_be_forged():
    record = auth.new_login_record("admin", "pw")
    token, expires = auth.issue_token(record, now=1000)
    assert expires == 1000 + auth.SESSION_SECONDS
    assert auth.check_token(record, token, now=2000)
    assert not auth.check_token(record, token, now=expires + 1)
    version, exp, signature = token.split(".")
    assert not auth.check_token(record, f"{version}.{int(exp) + 9999}.{signature}", now=2000)
    assert not auth.check_token(record, "garbage", now=2000)
    assert not auth.check_token(auth.new_login_record("admin", "pw"), token, now=2000), "a new password record signs everyone out"


def test_login_record_is_read_from_parameter_store():
    record = auth.new_login_record("admin", "pw")

    class FakeSsm:
        calls = 0

        def get_parameter(self, Name, WithDecryption):
            FakeSsm.calls += 1
            assert Name == "/tsroutes/console-login" and WithDecryption is True
            return {"Parameter": {"Value": json.dumps(record)}}

    login = auth.SsmLogin("/tsroutes/console-login", client=FakeSsm())
    assert login.load() == record and login.load() == record
    assert FakeSsm.calls == 1, "cached between requests"


# ------------------------------------------------------------------ pricing

def test_cost_estimate_matches_hand_calculation():
    counters = {"req": 1_000_000, "ok": 990_000, "e4": 10_000, "hit": 250_000, "inv": 1_000_000, "f_mbms": 1_000_000 * 120 * 256, "r_mbms": 1_000_000 * 100 * 2048, "f_ms": 120_000_000, "ddb_w": 1_000_000, "ddb_r": 200_000}
    cost = pricing.estimate(counters, pricing.DEFAULT_PRICES)
    parts = cost["breakdown_usd"]
    assert parts["api_gateway"] == 3.5
    assert parts["lambda_requests"] == 0.4
    assert parts["lambda_compute_front_door"] == pytest.approx(1e6 * 0.12 * 0.25 * 0.0000133334, abs=1e-6)
    assert parts["lambda_compute_regions"] == pytest.approx(1e6 * 0.1 * 2 * 0.0000133334, abs=1e-6)
    assert parts["dynamodb_writes"] == 1.25, "route records plus one metering write per request"
    assert parts["dynamodb_reads"] == 0.025
    assert cost["total_usd"] == pytest.approx(sum(parts.values()), abs=1e-5)
    assert cost["per_1000_requests_usd"] == pytest.approx(cost["total_usd"] / 1000, abs=1e-5)
    summary = pricing.summary(counters)
    assert summary["cache_hit_rate"] == 0.25 and summary["avg_response_ms"] == 120.0 and summary["client_errors"] == 10_000


def test_no_requests_means_no_per_request_cost():
    cost = pricing.estimate({}, pricing.DEFAULT_PRICES)
    assert cost["total_usd"] == 0 and cost["per_request_usd"] is None


# ------------------------------------------------------------------ clients and keys

@pytest.fixture
def registry():
    clock = Clock()
    keys = LocalKeys(PLANS)
    return ClientRegistry(MemoryPlatformTable(), keys, PLANS, "tsroutes", clock), keys, clock


def test_each_client_gets_its_own_key(registry):
    clients, keys, _ = registry
    acme, acme_key = clients.create("Acme Travel", "dev@acme.example", "starter")
    globex, globex_key = clients.create("Globex", "", "pro")
    assert acme_key != globex_key and acme["client_id"] != globex["client_id"]
    assert acme["client_id"].startswith("acme-travel-") and acme["keys"][0]["label"] == f"...{acme_key[-4:]}"
    assert acme_key not in json.dumps(acme), "only the last four characters are stored"
    assert keys.admit(acme_key)[0] == acme["keys"][0]["key_id"] and keys.admit("made-up") == (None, "INVALID_API_KEY")
    assert [client["name"] for client in clients.list()] == ["Acme Travel", "Globex"]


def test_rotate_immediately_retires_the_old_key(registry):
    clients, keys, _ = registry
    client, old_key = clients.create("Acme", "", "pro")
    client, new_key = clients.rotate(client["client_id"], grace_hours=0)
    assert [key["status"] for key in client["keys"]] == ["retired", "active"]
    assert keys.admit(old_key) == (None, "INVALID_API_KEY") and keys.admit(new_key)[0] == client["keys"][1]["key_id"]


def test_rotate_with_grace_keeps_both_keys_until_the_sweep(registry):
    clients, keys, clock = registry
    client, old_key = clients.create("Acme", "", "pro")
    client, new_key = clients.rotate(client["client_id"], grace_hours=24)
    assert [key["status"] for key in client["keys"]] == ["retiring", "active"]
    assert client["keys"][0]["retire_at"] == "2026-11-17T09:00:00Z"
    assert keys.admit(old_key)[0] and keys.admit(new_key)[0], "both keys work during the grace period"
    clock.advance(hours=23)
    assert clients.sweep() == 0 and keys.admit(old_key)[0]
    clock.advance(hours=2)
    assert clients.sweep() == 1
    assert keys.admit(old_key) == (None, "INVALID_API_KEY") and keys.admit(new_key)[0]
    assert clients.get(client["client_id"])["keys"][0]["status"] == "retired"


def test_suspend_resume_change_plan_and_delete(registry):
    clients, keys, _ = registry
    client, key = clients.create("Acme", "", "starter")
    client_id = client["client_id"]
    assert clients.suspend(client_id)["status"] == "suspended" and keys.admit(key) == (None, "INVALID_API_KEY")
    with pytest.raises(ClientError) as error:
        clients.rotate(client_id)
    assert error.value.code == "CLIENT_NOT_ACTIVE"
    assert clients.resume(client_id)["status"] == "active" and keys.admit(key)[0]

    assert clients.change_plan(client_id, "pro")["plan"] == "pro" and keys.keys[client["keys"][0]["key_id"]]["plan"] == "pro"
    with pytest.raises(ClientError):
        clients.change_plan(client_id, "platinum")

    deleted = clients.delete(client_id)
    assert deleted["status"] == "deleted" and all(item["status"] == "retired" for item in deleted["keys"])
    assert keys.admit(key) == (None, "INVALID_API_KEY") and keys.keys == {}


def test_plan_quota_is_enforced_at_the_door(registry):
    clients, keys, _ = registry
    _, key = clients.create("Small", "", "starter")
    assert [keys.admit(key)[1] for _ in range(4)] == [None, None, None, "QUOTA_EXCEEDED"]


def test_invalid_client_input_is_rejected(registry):
    clients, _, _ = registry
    for name, contact, plan in [("", "", "pro"), ("x" * 81, "", "pro"), ("ok", "c" * 121, "pro"), ("ok", "", "nope")]:
        with pytest.raises(ClientError) as error:
            clients.create(name, contact, plan)
        assert error.value.status == 400
    with pytest.raises(ClientError) as error:
        clients.get("missing")
    assert error.value.status == 404


@pytest.fixture
def aws():
    boto3 = pytest.importorskip("boto3")
    moto = pytest.importorskip("moto")
    os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-1")
    os.environ.setdefault("AWS_ACCESS_KEY_ID", "testing")
    os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "testing")
    with moto.mock_aws():
        yield boto3


def test_dynamo_platform_table(aws):
    client = aws.client("dynamodb", region_name="us-east-1")
    client.create_table(
        TableName="tsroutes-platform",
        KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}, {"AttributeName": "sk", "KeyType": "RANGE"}],
        AttributeDefinitions=[{"AttributeName": "pk", "AttributeType": "S"}, {"AttributeName": "sk", "AttributeType": "S"}],
        BillingMode="PAY_PER_REQUEST",
    )
    table = DynamoPlatformTable("tsroutes-platform", client)
    table.put_doc("client#a", "meta", {"client_id": "a", "name": "A"})
    table.put_doc("client#b", "meta", {"client_id": "b", "name": "B"})
    table.put_doc("login#1.2.3.4", "fail", {"count": 2}, 900)
    assert table.get_doc("client#a", "meta") == {"client_id": "a", "name": "A"} and table.get_doc("client#zz", "meta") is None
    assert sorted(doc["client_id"] for doc in table.scan_docs("client#")) == ["a", "b"]

    assert table.add("usage#k1", "2026-11-15", {"req": 1, "op_plan_journey": 1}, 1000) == {"req": 1, "op_plan_journey": 1}
    table.add("usage#k1", "2026-11-15", {"req": 2, "hit": 1}, 1000)
    table.add("usage#k1", "2026-11-16", {"req": 5}, 1000)
    table.add("usage#k2", "2026-11-16", {"req": 9}, 1000)
    assert table.query_counters("usage#k1", "2026-11-15", "2026-11-16") == [("2026-11-15", {"req": 3, "op_plan_journey": 1, "hit": 1}), ("2026-11-16", {"req": 5})]
    assert table.query_counters("usage#k1", "2026-11-16", "2026-11-30") == [("2026-11-16", {"req": 5})]
    assert table.scan_docs("client#") and all("req" not in doc for doc in table.scan_docs("usage#")), "counter rows are not documents"
    table.delete("client#a", "meta")
    assert table.get_doc("client#a", "meta") is None


def test_api_gateway_keys_against_simulated_api_gateway(aws):
    api = aws.client("apigateway", region_name="us-east-1")
    plans = {name: {**plan, "id": api.create_usage_plan(name=f"tsroutes-{name}")["id"]} for name, plan in PLANS.items()}
    keys = ApiGatewayKeys(plans, client=api, tags={"project": "tsroutes"})

    key_id, value = keys.create("tsroutes-acme-1", "starter", "Acme (key 1)")
    stored = api.get_api_key(apiKey=key_id, includeValue=True)
    assert stored["value"] == value and stored["enabled"] is True and stored["name"] == "tsroutes-acme-1"
    assert [item["id"] for item in api.get_usage_plan_keys(usagePlanId=plans["starter"]["id"])["items"]] == [key_id]

    keys.set_enabled(key_id, False)
    assert api.get_api_key(apiKey=key_id)["enabled"] is False
    keys.change_plan(key_id, "starter", "pro")
    assert api.get_usage_plan_keys(usagePlanId=plans["starter"]["id"])["items"] == []
    assert [item["id"] for item in api.get_usage_plan_keys(usagePlanId=plans["pro"]["id"])["items"]] == [key_id]

    keys.delete(key_id)
    keys.delete(key_id)  # deleting twice is harmless
    assert api.get_api_keys()["items"] == []

    # In AWS the function is given plan names only and finds the usage plans by name.
    by_name = ApiGatewayKeys(PLANS, client=api, plan_name_prefix="tsroutes")
    key_id, _ = by_name.create("tsroutes-globex-1", "pro")
    assert key_id in [item["id"] for item in api.get_usage_plan_keys(usagePlanId=plans["pro"]["id"])["items"]]
    assert key_id not in [item["id"] for item in api.get_usage_plan_keys(usagePlanId=plans["starter"]["id"])["items"]]
    with pytest.raises(RuntimeError, match="does not exist"):
        ApiGatewayKeys({"gold": {}}, client=api, plan_name_prefix="tsroutes").create("x", "gold")


# ------------------------------------------------------------------ project settings

def test_project_settings_give_every_resource_a_prefix(tmp_path):
    project = load_project(ROOT)
    assert project.slug == "tsroutes" and project.hostname == "routes.tourstruct.net"
    assert project.login_parameter == "/tsroutes/console-login" and project.function_name("ie") == "tsroutes-ie" and project.platform_table == "tsroutes-platform"
    assert set(project.plans) == {"starter", "standard", "pro"}

    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "project.json").write_text(json.dumps({"slug": "Bad Slug", "plans": {"a1": {"requests_per_day": 1, "requests_per_second": 1, "burst": 1}}}))
    with pytest.raises(ProjectError, match="slug"):
        load_project(tmp_path)


# ------------------------------------------------------------------ whole platform, in memory, real engine

@pytest.fixture(scope="module")
def platform():
    if not (ROOT / "data" / "ad" / "tiles.tar").exists():
        pytest.skip("Region 'ad' is not built.")
    spec = importlib.util.spec_from_file_location("local_platform", ROOT / "scripts" / "local_platform.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["local_platform"] = module
    spec.loader.exec_module(module)
    project, admin, api_request, password, username = module.build(["ad"], password="console-pw")

    def admin_call(method, path, body=None, token=None, query=None, source="10.0.0.1"):
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        status, _, text = admin.handle(method, path, query or {}, headers, json.dumps(body) if body is not None else None, source)
        return status, json.loads(text)

    def api_call(method, path, body=None, key=None, query=None):
        status, headers, text = api_request(method, path, query or {}, {"x-api-key": key} if key else {}, json.dumps(body) if body is not None else None)
        return status, headers, json.loads(text)

    status, session = admin_call("POST", "/admin/api/login", {"username": username, "password": password})
    assert status == 200
    return admin, admin_call, api_call, session["token"]


def test_console_page_and_sign_in_rules(platform):
    admin, admin_call, _, token = platform
    status, headers, html = admin.handle("GET", "/prod/admin/", {}, {}, None)
    assert status == 200 and headers["Content-Type"].startswith("text/html") and "frame-ancestors 'none'" in headers["Content-Security-Policy"]
    assert "<title>Admin console</title>" in html and "http://" not in html and "https://" not in html, "the page loads nothing from other sites"

    assert admin_call("GET", "/admin/api/overview")[0] == 401
    assert admin_call("GET", "/admin/api/overview", token="v1.9999999999.forged")[0] == 401
    assert admin_call("GET", "/admin/api/overview", token=token)[0] == 200
    assert admin_call("POST", "/admin/api/login", {"username": "admin", "password": "nope"}, source="10.9.9.9")[1]["error"]["code"] == "BAD_CREDENTIALS"
    assert admin_call("GET", "/admin/api/nothing", token=token)[0] == 404


def test_repeated_bad_sign_ins_are_locked_out(platform):
    _, admin_call, _, _ = platform
    statuses = [admin_call("POST", "/admin/api/login", {"username": "admin", "password": "x"}, source="10.6.6.6")[0] for _ in range(9)]
    assert statuses == [401] * 8 + [429]
    assert admin_call("POST", "/admin/api/login", {"username": "admin", "password": "console-pw"}, source="10.6.6.6")[0] == 429, "even the right password waits out the lock"
    assert admin_call("POST", "/admin/api/login", {"username": "admin", "password": "console-pw"}, source="10.7.7.7")[0] == 200


def test_requests_are_metered_and_costed_per_client(platform):
    _, admin_call, api_call, token = platform
    _, made = admin_call("POST", "/admin/api/clients", {"name": "Acme Travel", "contact": "dev@acme.example", "plan": "pro"}, token)
    acme_id, acme_key = made["client"]["client_id"], made["api_key"]
    _, made = admin_call("POST", "/admin/api/clients", {"name": "Globex", "plan": "standard"}, token)
    globex_id, globex_key = made["client"]["client_id"], made["api_key"]

    assert api_call("GET", "/v1/coverage")[0] == 403, "no key, no entry"
    assert api_call("GET", "/v1/coverage", key="invented")[2]["error"]["code"] == "FORBIDDEN"

    route = {"origin": {"lat": 42.5063, "lon": 1.5218}, "destination": {"lat": 42.5562, "lon": 1.5332}, "mode": "car"}
    status, headers, body = api_call("POST", "/v1/routes", route, acme_key)
    assert status == 200 and body["meta"]["cache"] == "miss" and "x-tsroutes-metrics" not in {name.lower() for name in headers}
    status, _, body = api_call("POST", "/v1/routes", route, acme_key)
    assert status == 200 and body["meta"]["cache"] == "hit", "the same question in the same minute is answered from memory"
    assert api_call("POST", "/v1/journeys/plan", {"origin": route["origin"], "destination": route["destination"]}, acme_key)[0] == 200
    assert api_call("POST", "/v1/routes", {"origin": {"lat": 0, "lon": 0}, "destination": route["destination"], "mode": "car"}, acme_key)[0] == 422
    assert api_call("POST", "/v1/locations/resolve", {"query": "Ordino"}, globex_key)[0] == 200

    _, overview = admin_call("GET", "/admin/api/overview", token=token, query={"days": "1"})
    by_name = {client["name"]: client for client in overview["clients"]}
    acme, globex = by_name["Acme Travel"], by_name["Globex"]
    assert acme["usage"]["requests"] == 4 and acme["usage"]["served_from_cache"] == 1 and acme["usage"]["cache_hit_rate"] == 0.25
    assert acme["usage"]["client_errors"] == 1 and acme["usage"]["succeeded"] == 3
    assert globex["usage"]["requests"] == 1 and globex["usage"]["served_from_cache"] == 0
    assert overview["totals"]["usage"]["requests"] == 5
    assert overview["operations"]["get_route"] == 2 and overview["operations"]["plan_journey"] == 1 and overview["operations"]["resolve_location"] == 1
    assert overview["operations"]["rejected_by_front_door"] == 1, "the out-of-coverage request never reached a region"
    assert overview["regions"] == {"ad": 4}
    assert overview["days"][-1]["requests"] == 5 and len(overview["days"]) == 1

    # Cost: every request pays the gateway; clients that use more pay more.
    assert acme["cost"]["breakdown_usd"]["api_gateway"] == pytest.approx(4 * 3.5 / 1e6, abs=1e-6)
    assert acme["cost"]["total_usd"] > globex["cost"]["total_usd"] > 0
    assert acme["cost"]["per_request_usd"] == pytest.approx(acme["cost"]["total_usd"] / 4, abs=1e-6)
    assert overview["totals"]["cost"]["total_usd"] == pytest.approx(acme["cost"]["total_usd"] + globex["cost"]["total_usd"], abs=2e-6)
    # plan_journey wrote several route records; the car route wrote one; the cache hit wrote none.
    assert acme["usage"]["dynamodb_writes"] >= 4 + 1 + 3

    _, detail = admin_call("GET", f"/admin/api/clients/{acme_id}", token=token, query={"days": "7"})
    assert detail["usage"]["requests"] == 4 and detail["client"]["keys"][0]["requests"] == 4 and detail["plan"]["requests_per_day"] == 100000
    assert len(detail["days"]) == 7 and detail["days"][-1]["requests"] == 4


def test_rotation_and_suspension_through_the_admin_api(platform):
    _, admin_call, api_call, token = platform
    _, made = admin_call("POST", "/admin/api/clients", {"name": "Rotator", "plan": "pro"}, token)
    client_id, old_key = made["client"]["client_id"], made["api_key"]
    assert api_call("GET", "/v1/coverage", key=old_key)[0] == 200

    status, rotated = admin_call("POST", f"/admin/api/clients/{client_id}/rotate", {"grace_hours": 24}, token)
    new_key = rotated["api_key"]
    assert status == 201 and [key["status"] for key in rotated["client"]["keys"]] == ["retiring", "active"]
    assert api_call("GET", "/v1/coverage", key=old_key)[0] == 200 and api_call("GET", "/v1/coverage", key=new_key)[0] == 200

    old_key_id = rotated["client"]["keys"][0]["key_id"]
    status, after = admin_call("POST", f"/admin/api/clients/{client_id}/keys/{old_key_id}/retire", token=token)
    assert status == 200 and after["client"]["keys"][0]["status"] == "retired"
    assert api_call("GET", "/v1/coverage", key=old_key)[0] == 403 and api_call("GET", "/v1/coverage", key=new_key)[0] == 200

    _, detail = admin_call("GET", f"/admin/api/clients/{client_id}", token=token)
    assert detail["usage"]["requests"] == 4, "usage of the retired key still counts for the client"

    assert admin_call("POST", f"/admin/api/clients/{client_id}/suspend", token=token)[1]["client"]["status"] == "suspended"
    assert api_call("GET", "/v1/coverage", key=new_key)[0] == 403
    assert admin_call("POST", f"/admin/api/clients/{client_id}/rotate", {}, token)[0] == 409
    assert admin_call("POST", f"/admin/api/clients/{client_id}/resume", token=token)[1]["client"]["status"] == "active"
    assert admin_call("POST", f"/admin/api/clients/{client_id}/plan", {"plan": "starter"}, token)[1]["client"]["plan"] == "starter"
    assert admin_call("POST", f"/admin/api/clients/{client_id}/plan", {"plan": "nope"}, token)[0] == 400
    assert admin_call("POST", f"/admin/api/clients/{client_id}/rotate", {"grace_hours": "soon"}, token)[0] == 400

    assert admin_call("DELETE", f"/admin/api/clients/{client_id}", token=token)[1]["client"]["status"] == "deleted"
    assert api_call("GET", "/v1/coverage", key=new_key)[0] == 403
    _, listing = admin_call("GET", "/admin/api/clients", token=token)
    assert listing["clients"][-1]["status"] == "deleted" and listing["plans"] == ["starter", "standard", "pro"]


def test_settings_show_plans_and_prices_but_no_internal_ids(platform):
    _, admin_call, _, token = platform
    _, settings = admin_call("GET", "/admin/api/settings", token=token)
    assert settings["plans"]["standard"] == {"requests_per_day": 10000, "requests_per_second": 5, "burst": 20}
    assert settings["prices_usd"]["api_gateway_per_million_requests"] == 3.5 and len(settings["notes"]) == 4


def test_console_login_tool_writes_an_encrypted_parameter(aws, monkeypatch, capsys):
    spec = importlib.util.spec_from_file_location("console_login", ROOT / "scripts" / "console_login.py")
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    ssm = aws.client("ssm", region_name="us-east-1")

    monkeypatch.setattr(sys, "argv", ["console_login.py", "--aws-region", "us-east-1"])
    assert tool.main() == 0
    printed = capsys.readouterr().out
    password = next(line.split("Password:")[1].strip() for line in printed.splitlines() if "Password:" in line)
    parameter = ssm.get_parameter(Name="/tsroutes/console-login", WithDecryption=True)["Parameter"]
    record = json.loads(parameter["Value"])
    assert parameter["Type"] == "SecureString" and password not in parameter["Value"]
    assert auth.verify_password(record, "admin", password) and len(password) >= 20

    assert tool.main() == 0
    assert "already exists" in capsys.readouterr().out
    assert json.loads(ssm.get_parameter(Name="/tsroutes/console-login", WithDecryption=True)["Parameter"]["Value"]) == record, "running it again changes nothing"

    monkeypatch.setattr(sys, "argv", ["console_login.py", "--aws-region", "us-east-1", "--reset", "--username", "alice"])
    assert tool.main() == 0
    new_password = next(line.split("Password:")[1].strip() for line in capsys.readouterr().out.splitlines() if "Password:" in line)
    new_record = json.loads(ssm.get_parameter(Name="/tsroutes/console-login", WithDecryption=True)["Parameter"]["Value"])
    assert auth.verify_password(new_record, "alice", new_password) and not auth.verify_password(new_record, "admin", password)
    assert new_record["session_secret"] != record["session_secret"], "a reset signs everyone out"


def test_console_login_with_a_chosen_username_and_password(aws, monkeypatch, capsys):
    spec = importlib.util.spec_from_file_location("console_login", ROOT / "scripts" / "console_login.py")
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    ssm = aws.client("ssm", region_name="us-east-1")
    monkeypatch.setattr(tool.getpass, "getpass", lambda prompt: "a password I chose myself")

    monkeypatch.setattr(sys, "argv", ["console_login.py", "--aws-region", "us-east-1", "--username", "root", "--ask"])
    assert tool.main() == 0
    printed = capsys.readouterr().out
    assert "Username: root" in printed and "a password I chose myself" not in printed, "a typed password is never echoed"
    parameter = ssm.get_parameter(Name="/tsroutes/console-login", WithDecryption=True)["Parameter"]
    assert parameter["Type"] == "SecureString" and "a password I chose myself" not in parameter["Value"], "only a salted hash is stored"
    record = json.loads(parameter["Value"])
    assert auth.verify_password(record, "root", "a password I chose myself") and not auth.verify_password(record, "admin", "a password I chose myself")

    monkeypatch.setattr(tool.getpass, "getpass", lambda prompt: "short")
    monkeypatch.setattr(sys, "argv", ["console_login.py", "--aws-region", "us-east-1", "--reset", "--ask"])
    assert tool.main() == 1, "a short password is refused"
    for bad in ("", "ab", "has space", "x" * 40, "_underscore-first"):
        monkeypatch.setattr(sys, "argv", ["console_login.py", "--aws-region", "us-east-1", "--reset", "--username", bad])
        assert tool.main() == 1, bad
    assert json.loads(ssm.get_parameter(Name="/tsroutes/console-login", WithDecryption=True)["Parameter"]["Value"]) == record, "refused input changes nothing"


def test_a_copy_with_its_own_name_and_no_domain(tmp_path):
    """Someone running this in their own AWS account renames it and may have no domain."""
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "project.json").write_text(json.dumps({"name": "Acme Routes", "slug": "acmeroutes", "domain": "", "subdomain": "", "plans": {"basic": {"requests_per_day": 100, "requests_per_second": 1, "burst": 2}}}))
    project = load_project(tmp_path)
    assert project.hostname == "", "no domain: the address AWS assigns is used"
    assert project.login_parameter == "/acmeroutes/console-login" and project.function_name("nz") == "acmeroutes-nz" and project.platform_table == "acmeroutes-platform"
    assert project.prices == pricing.DEFAULT_PRICES and list(project.plans) == ["basic"]
