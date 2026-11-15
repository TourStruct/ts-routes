#!/usr/bin/env python3
"""Call a running API a few times and print what came back and how long it took.

    python3 scripts/smoke_test.py http://127.0.0.1:8080            # local server
    python3 scripts/smoke_test.py https://abc.execute-api.../prod API_KEY

Uses only the Python standard library. Exits with status 1 if any call fails.
"""

from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.request


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 1
    base = sys.argv[1].rstrip("/")
    key = sys.argv[2] if len(sys.argv) > 2 else None
    failures = 0

    def call(method: str, path: str, body: dict | None = None, expect: int = 200) -> dict:
        nonlocal failures
        headers = {"Content-Type": "application/json", "User-Agent": "tsroutes-smoke-test"}
        if key:
            headers["x-api-key"] = key
        request = urllib.request.Request(base + path, data=json.dumps(body).encode() if body is not None else None, headers=headers, method=method)
        started = time.perf_counter()
        try:
            with urllib.request.urlopen(request, timeout=40) as response:
                status, payload = response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            status, payload = error.code, json.loads(error.read() or b"{}")
        elapsed = (time.perf_counter() - started) * 1000
        ok = status == expect
        failures += 0 if ok else 1
        engine = payload.get("meta", {}).get("engine_ms")
        note = f", engine {engine} ms" if engine is not None else ""
        print(f"{'ok  ' if ok else 'FAIL'} {method:4} {path:28} HTTP {status}  {elapsed:7.0f} ms{note}")
        if not ok:
            print("     ", json.dumps(payload)[:300])
        return payload

    coverage = call("GET", "/v1/coverage")
    if not coverage.get("regions"):
        return 1
    region = coverage["regions"][0]
    print(f"     region {region['region']} ({region['name']}), map data of {region['data_version']['osm']}")

    # Find two real places without knowing the region: the two highest-ranked settlements for a broad search.
    min_lon, min_lat, max_lon, max_lat = region["bbox"]
    centre = {"lat": (min_lat + max_lat) / 2, "lon": (min_lon + max_lon) / 2}
    stations = call("POST", "/v1/places/nearby", {"near": centre, "categories": ["fuel", "parking", "bus_stop"], "radius_m": 5000, "limit": 20}).get("places", [])
    if len(stations) < 2:
        print("     fewer than two places near the centre of the region; pass a smaller region or test by hand")
        return 1
    origin = {"location_id": stations[0]["location_id"]}
    destination = {"location_id": stations[-1]["location_id"]}

    described = call("POST", "/v1/locations/resolve", {"point": centre})
    print(f"     centre of the region: {described['candidates'][0]['label']}")

    route = call("POST", "/v1/routes", {"origin": origin, "destination": destination, "mode": "car"})
    if route.get("routes"):
        first = route["routes"][0]
        print(f"     car route: {first['distance_m']} m, {first['duration_s']} s")
        call("GET", f"/v1/routes/{first['route_id']}?include=maneuvers")
        call("POST", "/v1/costs/estimate", {"route_ids": [first["route_id"]]})
    plan = call("POST", "/v1/journeys/plan", {"origin": origin, "destination": destination})
    for option in plan.get("options", []):
        print(f"     #{option['rank']} {option['mode_label']:8} {option['duration_s']:6} s  {option['reason_codes']}")
    call("POST", "/v1/routes", {"origin": {"lat": 0.0, "lon": 0.0}, "destination": destination, "mode": "car"}, expect=422)

    print("\nAll calls behaved as expected." if not failures else f"\n{failures} call(s) failed.")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
