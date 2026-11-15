"""Shared fixtures. Integration tests run the real routing engine on the Andorra test region.

Build it once (about ten seconds):  python scripts/build_region.py ad
"""

from __future__ import annotations

import copy
import datetime as dt
import json
from pathlib import Path

import pytest

from tsroutes.api import handle
from tsroutes.config import Settings
from tsroutes.service import App

ROOT = Path(__file__).resolve().parent.parent
NOW = dt.datetime(2026, 11, 16, 7, 0, tzinfo=dt.timezone.utc)

TARIFFS = {
    "value_of_time_per_hour": 20.0,
    "fuel": {"petrol_per_litre": 1.5, "diesel_per_litre": 1.4, "electricity_per_kwh": 0.3},
    "consumption_per_100km": {"petrol": 7.5, "diesel": 6.0, "hybrid": 4.5, "electric": 17.0},
    "taxi": {"flag_fall": 3.0, "per_km": 1.2, "per_minute": 0.4, "minimum_fare": 6.0, "range_pct": 20, "as_of": "test"},
}


def region_settings(region: str, tariffs: dict | None = None) -> Settings:
    data_dir = ROOT / "data" / region
    if not (data_dir / "tiles.tar").exists():
        pytest.skip(f"Region '{region}' is not built. Run: python scripts/build_region.py {region}")
    config = json.loads((ROOT / "config" / "regions" / f"{region}.json").read_text())
    if tariffs is not None:
        config["tariffs"] = copy.deepcopy(tariffs)
    return Settings(data_dir=data_dir, region=config, manifest=json.loads((data_dir / "manifest.json").read_text()), secret="test-secret")


@pytest.fixture(scope="session")
def app() -> App:
    return App(region_settings("ad", TARIFFS), clock=lambda: NOW)


@pytest.fixture(scope="session")
def bare_app() -> App:
    """Region exactly as shipped: no tariffs, no providers."""
    return App(region_settings("ad"), clock=lambda: NOW)


@pytest.fixture(scope="session")
def call(app):
    def _call(method: str, path: str, body: dict | None = None, query: dict | None = None, target: App | None = None):
        status, payload = handle(target or app, method, path, query or {}, json.dumps(body) if body is not None else None)
        return status, payload

    return _call


@pytest.fixture(scope="session")
def places(call) -> dict:
    """Handles for a few well-known places in Andorra."""
    found = {}
    for key, query in {"capital": "Andorra la Vella", "pas": "Pas de la Casa", "ordino": "Ordino", "encamp": "Encamp"}.items():
        status, payload = call("POST", "/v1/locations/resolve", {"query": query, "limit": 1})
        assert status == 200, payload
        found[key] = {"location_id": payload["candidates"][0]["location_id"]}
    return found
