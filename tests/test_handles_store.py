import os

import pytest

from tsroutes.errors import ApiError
from tsroutes.handles import check_route_id, make_location_id, make_route_id, parse_location_id, region_of
from tsroutes.store import DynamoStore, MemoryStore


def test_location_handle_round_trip():
    handle = make_location_id("ad", 42.506317, 1.521835, "s3cret")
    assert handle.startswith("loc_ad_") and len(handle) == len("loc_ad_") + 21
    assert parse_location_id(handle, "s3cret") == ("ad", 42.506317, 1.521835)
    assert region_of(handle) == "ad"


def test_location_handle_negative_coordinates():
    handle = make_location_id("au", -33.8908, 151.2743, "k")
    assert parse_location_id(handle, "k") == ("au", -33.8908, 151.2743)


@pytest.mark.parametrize("bad", ["", "loc_ad_short", "loc_ad_aaaaaaaaaaaaaaaaaaaaa", "rt_ad_aaaaaaaaaaaaaaaaaaaa", "42.5,1.5"])
def test_invented_location_handles_are_rejected(bad):
    with pytest.raises(ApiError) as error:
        parse_location_id(bad, "s3cret")
    assert error.value.code == "UNKNOWN_HANDLE"


def test_handle_is_bound_to_secret_and_region():
    handle = make_location_id("ad", 42.5, 1.5, "one")
    with pytest.raises(ApiError):
        parse_location_id(handle, "two")
    with pytest.raises(ApiError):
        parse_location_id(handle.replace("loc_ad_", "loc_ie_"), "one")


def test_route_id_is_deterministic_and_versioned():
    first = make_route_id("ad", {"a": 1, "b": [1, 2]}, {"osm": "2026-11-14"}, "k")
    assert first == make_route_id("ad", {"b": [1, 2], "a": 1}, {"osm": "2026-11-14"}, "k")
    assert first != make_route_id("ad", {"a": 1, "b": [1, 2]}, {"osm": "2026-11-21"}, "k")
    assert check_route_id(first) == "ad"
    with pytest.raises(ApiError):
        check_route_id("rt_made_up")


def test_memory_store_expiry():
    store = MemoryStore()
    store.put("k", {"v": 1}, 60)
    assert store.get("k") == {"v": 1}
    store.put("gone", {"v": 2}, -1)
    assert store.get("gone") is None
    assert store.get("missing") is None


@pytest.fixture
def dynamo_store():
    boto3 = pytest.importorskip("boto3")
    moto = pytest.importorskip("moto")
    os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-1")
    os.environ.setdefault("AWS_ACCESS_KEY_ID", "testing")
    os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "testing")
    with moto.mock_aws():
        client = boto3.client("dynamodb", region_name="us-east-1")
        client.create_table(
            TableName="tsroutes-test",
            KeySchema=[{"AttributeName": "id", "KeyType": "HASH"}],
            AttributeDefinitions=[{"AttributeName": "id", "AttributeType": "S"}],
            BillingMode="PAY_PER_REQUEST",
        )
        yield DynamoStore("tsroutes-test", client), client


def test_dynamo_store_round_trip_and_expiry(dynamo_store):
    store, client = dynamo_store
    record = {"kind": "street", "summary": {"distance_m": 1234, "name": "Carrer d'Àvila"}}
    store.put("rt_ad_x", record, 3600)
    assert store.get("rt_ad_x") == record
    item = client.get_item(TableName="tsroutes-test", Key={"id": {"S": "rt_ad_x"}})["Item"]
    assert set(item) == {"id", "body", "exp", "parts"} and item["parts"]["N"] == "1"
    assert len(item["body"]["B"]) < 1000, "a street route record must fit one write unit"
    store.put("old", record, -5)
    assert store.get("old") is None
    assert store.get("never") is None


def test_dynamo_store_splits_large_bodies(dynamo_store):
    store, client = dynamo_store
    big = {"blob": os.urandom(600_000).hex()}
    store.put("big", big, 3600)
    assert store.get("big") == big
    assert int(client.get_item(TableName="tsroutes-test", Key={"id": {"S": "big"}})["Item"]["parts"]["N"]) > 1
