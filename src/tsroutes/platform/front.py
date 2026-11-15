"""The front door: the one function behind the public API.

For every request it
  1. reads which API key API Gateway accepted,
  2. works out the region and forwards the request to that region's function,
  3. adds up what the request used, and
  4. writes one usage record for the key.

It never computes a route. Metering must never break a request: if the usage write fails, the
answer is still returned and the failure is logged.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import os
import time

from ..router import _invoke_lambda, route
from .table import DynamoPlatformTable, PlatformTable

log = logging.getLogger("tsroutes.front")
METRICS_HEADER = "x-tsroutes-metrics"
USAGE_TTL_SECONDS = 400 * 24 * 3600


def _pop_metrics(response: dict) -> dict | None:
    headers = response.get("headers") or {}
    raw = headers.pop(METRICS_HEADER, None)
    try:
        return json.loads(raw) if raw else None
    except ValueError:
        return None


def api_key_id(event: dict) -> str:
    identity = (event.get("requestContext") or {}).get("identity") or {}
    return identity.get("apiKeyId") or "unknown"


def serve(event: dict, regions: dict, table: PlatformTable | None, invoke=_invoke_lambda, memory_mb: int = 0, clock=None) -> dict:
    started = time.perf_counter()
    collected: list[dict] = []

    def metered_invoke(function_name: str, forwarded: dict) -> dict:
        response = invoke(function_name, forwarded)
        metrics = _pop_metrics(response)
        if metrics:
            collected.append(metrics)
        return response

    response = route(event, regions, metered_invoke)
    _pop_metrics(response)
    status = int(response.get("statusCode", 500))
    front_ms = (time.perf_counter() - started) * 1000

    counters: dict[str, int] = {
        "req": 1,
        "ok": 1 if status < 400 else 0,
        "e4": 1 if 400 <= status < 500 else 0,
        "e5": 1 if status >= 500 else 0,
        "inv": len(collected),
        "f_ms": round(front_ms),
        "f_mbms": round(front_ms * memory_mb),
    }
    if collected:
        counters["hit"] = 1 if all(item.get("cache") == "hit" for item in collected) else 0
        counters["r_ms"] = round(sum(item.get("duration_ms", 0) for item in collected))
        counters["r_mbms"] = round(sum(item.get("duration_ms", 0) * item.get("memory_mb", 0) for item in collected))
        counters["eng_ms"] = round(sum(item.get("engine_ms", 0) for item in collected))
        counters["ddb_r"] = sum(item.get("ddb_reads", 0) for item in collected)
        counters["ddb_w"] = sum(item.get("ddb_writes", 0) for item in collected)
        counters[f"op_{collected[0].get('op', 'unknown')}"] = 1
        for item in collected:
            name = f"rg_{item.get('region', 'unknown')}"
            counters[name] = counters.get(name, 0) + 1
    else:
        counters["op_rejected_by_front_door"] = 1

    if table is not None:
        day = (clock() if clock else dt.datetime.now(dt.timezone.utc)).strftime("%Y-%m-%d")
        try:
            table.add(f"usage#{api_key_id(event)}", day, {name: value for name, value in counters.items() if value}, USAGE_TTL_SECONDS)
        except Exception:
            log.exception("usage write failed")
    return response


_table: PlatformTable | None = None


def handler(event: dict, context=None) -> dict:
    global _table
    if event.get("warm"):
        return {"warm": True}
    if _table is None:
        _table = DynamoPlatformTable(os.environ["TSROUTES_PLATFORM_TABLE"])
    return serve(event, json.loads(os.environ["TSROUTES_REGIONS"]), _table, memory_mb=int(getattr(context, "memory_limit_in_mb", 0) or 0))
