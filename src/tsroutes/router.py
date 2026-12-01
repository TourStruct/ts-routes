"""Region routing, used by the front-door function.

Each region runs as its own Lambda function with its own data. The front door works out which
region a request belongs to and forwards the request unchanged. Callers never choose a region:

  * handles carry their region (loc_<region>_..., rt_<region>_...)
  * raw coordinates are matched against the regions' bounding boxes
  * text searches without a location hint are fanned out to every region and merged

Region map: {"ie": {"function": "<prefix>-ie", "bbox": [min_lon, min_lat, max_lon, max_lat]}, ...}
"""

from __future__ import annotations

import json
import logging
from concurrent.futures import ThreadPoolExecutor

from .errors import ApiError
from .geo import bbox_contains
from .handles import region_of
from .http import decode_body

log = logging.getLogger("tsroutes.router")
_lambda_client = None


def _invoke_lambda(function_name: str, event: dict) -> dict:
    global _lambda_client
    if _lambda_client is None:
        import boto3

        _lambda_client = boto3.client("lambda")
    response = _lambda_client.invoke(FunctionName=function_name, Payload=json.dumps(event).encode())
    payload = json.loads(response["Payload"].read())
    if response.get("FunctionError"):
        raise ApiError("UPSTREAM_UNAVAILABLE", "The regional function failed.", {"function": function_name})
    return payload


def _walk(value, regions: set[str], points: list[tuple[float, float]]) -> None:
    if isinstance(value, dict):
        if isinstance(value.get("lat"), (int, float)) and isinstance(value.get("lon"), (int, float)):
            points.append((value["lat"], value["lon"]))
        for item in value.values():
            _walk(item, regions, points)
    elif isinstance(value, list):
        for item in value:
            _walk(item, regions, points)
    elif isinstance(value, str):
        region = region_of(value)
        if region:
            regions.add(region)


def _respond(status: int, body: dict) -> dict:
    return {"statusCode": status, "headers": {"Content-Type": "application/json", "Cache-Control": "no-store"}, "body": json.dumps(body, separators=(",", ":"), ensure_ascii=False)}


def pick_regions(config: dict, method: str, path: str, body: dict | None) -> list[str]:
    """Regions a request must go to. More than one means fan-out (coverage, untargeted search)."""
    regions: set[str] = set()
    points: list[tuple[float, float]] = []
    _walk(body or {}, regions, points)
    for segment in path.split("/"):
        region = region_of(segment)
        if region:
            regions.add(region)
    for lat, lon in points:
        matches = [name for name, entry in config.items() if bbox_contains(entry["bbox"], lat, lon)]
        if not matches:
            raise ApiError("OUT_OF_COVERAGE", "A location is outside every region this API serves.", {"regions": sorted(config)})
        if regions & set(matches):
            continue
        regions.add(matches[0])

    unknown = regions - set(config)
    if unknown:
        raise ApiError("UNKNOWN_HANDLE", "A handle refers to a region this API does not serve.", {"regions": sorted(unknown)})
    if len(regions) > 1:
        raise ApiError("CROSS_REGION_NOT_SUPPORTED", "The request mixes locations or routes from different regions.", {"regions": sorted(regions)})
    if regions:
        return list(regions)
    if path.rstrip("/").endswith("/v1/coverage") or path.rstrip("/").endswith("/v1/locations/resolve"):
        return sorted(config)
    raise ApiError("INVALID_INPUT", "The request contains no location or route from which a region can be determined.", {"fields": [{"field": "(body)", "problem": "no location"}]})


def route(event: dict, config: dict, invoke=_invoke_lambda) -> dict:
    if "httpMethod" in event:
        method, path = event["httpMethod"], event.get("path", "/")
    else:
        method, path = event.get("requestContext", {}).get("http", {}).get("method", "GET"), event.get("rawPath", "/")

    def call(name: str) -> dict:
        try:
            return invoke(config[name]["function"], event)
        except ApiError as exc:
            return _respond(exc.status, exc.to_body())
        except Exception:
            log.exception("invoking region %s failed", name)
            error = ApiError("UPSTREAM_UNAVAILABLE", "The regional function could not be reached.", {"region": name})
            return _respond(error.status, error.to_body())

    try:
        raw = decode_body(event.get("body"), bool(event.get("isBase64Encoded")))
        try:
            body = json.loads(raw) if raw else None
        except json.JSONDecodeError:
            body = None
        targets = pick_regions(config, method, path, body if isinstance(body, dict) else None)
        if len(targets) == 1:
            return call(targets[0])

        with ThreadPoolExecutor(max_workers=min(8, len(targets))) as pool:
            responses = list(pool.map(call, targets))
        bodies = [json.loads(response["body"]) for response in responses]
        good = [(name, item) for name, item in zip(targets, bodies) if item.get("ok")]
        # A 4xx from one region (e.g. LOCATION_NOT_FOUND) only means "nothing here"; a 5xx means that region's answer is missing.
        failed = [name for name, response in zip(targets, responses) if int(response.get("statusCode", 500)) >= 500]
        if not good:
            return next((response for response in responses if int(response.get("statusCode", 500)) >= 500), responses[0])
        merged = dict(good[0][1])
        if "regions" in merged:
            merged["regions"] = [region for _, item in good for region in item["regions"]]
        if "candidates" in merged:
            limit = (body or {}).get("limit", 3)
            candidates = sorted((c for _, item in good for c in item["candidates"]), key=lambda c: -c.get("confidence", 0))
            merged["candidates"] = candidates[:limit]
            merged["needs_disambiguation"] = len(candidates) > 1 and candidates[0]["confidence"] - candidates[1]["confidence"] < 0.08
        if failed:
            merged["warnings"] = [
                *merged.get("warnings", []),
                {"code": "REGIONS_UNAVAILABLE", "message": "Some regions could not answer; results cover the other regions only.", "regions": failed},
            ]
        if "meta" in merged:
            merged["meta"] = {**merged["meta"], "region": ",".join(name for name in targets if name not in failed)}
        return _respond(200, merged)
    except ApiError as exc:
        return _respond(exc.status, exc.to_body())
