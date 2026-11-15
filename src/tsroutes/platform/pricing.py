"""Turn usage counters into an estimated AWS cost.

This is an estimate from published list prices and from what the functions measure about
themselves. It is not your bill: it ignores the free tier, rounds differently from AWS, and
leaves out costs that do not belong to any one client (image storage, keep-warm pings, logs).
"""

from __future__ import annotations

# US list prices, us-east-1, arm64. Override them in config/project.json under "prices_usd".
DEFAULT_PRICES = {
    "api_gateway_per_million_requests": 3.50,
    "lambda_per_million_requests": 0.20,
    "lambda_per_gb_second": 0.0000133334,
    "dynamodb_per_million_writes": 0.625,
    "dynamodb_per_million_reads": 0.125,
}

COUNTERS = ("req", "ok", "e4", "e5", "hit", "inv", "f_ms", "f_mbms", "r_ms", "r_mbms", "eng_ms", "ddb_r", "ddb_w")


def empty_counters() -> dict[str, int]:
    return {name: 0 for name in COUNTERS}


def merge(total: dict[str, int], row: dict[str, int]) -> dict[str, int]:
    for name, value in row.items():
        total[name] = total.get(name, 0) + value
    return total


def estimate(counters: dict[str, int], prices: dict[str, float]) -> dict:
    """Cost of the usage described by `counters`, split by AWS service."""
    requests = counters.get("req", 0)
    gateway = requests * prices["api_gateway_per_million_requests"] / 1e6
    # One front-door invocation per request, plus one per regional function called.
    invocations = (requests + counters.get("inv", 0)) * prices["lambda_per_million_requests"] / 1e6
    front_compute = counters.get("f_mbms", 0) / 1024 / 1000 * prices["lambda_per_gb_second"]
    region_compute = counters.get("r_mbms", 0) / 1024 / 1000 * prices["lambda_per_gb_second"]
    # Route records written by the regional functions, plus one metering write per request.
    writes = (counters.get("ddb_w", 0) + requests) * prices["dynamodb_per_million_writes"] / 1e6
    reads = counters.get("ddb_r", 0) * prices["dynamodb_per_million_reads"] / 1e6
    breakdown = {
        "api_gateway": gateway,
        "lambda_requests": invocations,
        "lambda_compute_front_door": front_compute,
        "lambda_compute_regions": region_compute,
        "dynamodb_writes": writes,
        "dynamodb_reads": reads,
    }
    total = sum(breakdown.values())
    return {
        "total_usd": round(total, 6),
        "per_request_usd": round(total / requests, 8) if requests else None,
        "per_1000_requests_usd": round(total / requests * 1000, 5) if requests else None,
        "breakdown_usd": {name: round(value, 6) for name, value in breakdown.items()},
    }


def summary(counters: dict[str, int]) -> dict:
    """Friendly names for the console."""
    requests = counters.get("req", 0)
    return {
        "requests": requests,
        "succeeded": counters.get("ok", 0),
        "client_errors": counters.get("e4", 0),
        "server_errors": counters.get("e5", 0),
        "served_from_cache": counters.get("hit", 0),
        "cache_hit_rate": round(counters.get("hit", 0) / requests, 4) if requests else None,
        "region_invocations": counters.get("inv", 0),
        "avg_response_ms": round(counters.get("f_ms", 0) / requests, 1) if requests else None,
        "engine_ms": counters.get("eng_ms", 0),
        "dynamodb_reads": counters.get("ddb_r", 0),
        "dynamodb_writes": counters.get("ddb_w", 0) + requests,
    }
