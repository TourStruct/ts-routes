"""AWS Lambda entry point of a regional function.

It is invoked by the front-door function (or directly by API Gateway / a Function URL) with an
API Gateway proxy event. Next to the normal answer it returns one extra header with what the
request used, so the front door can attribute cost to the calling client.
"""

from __future__ import annotations

import json
import logging
import os
import time

from .api import handle
from .config import load_settings
from .service import App
from .store import DynamoStore, MemoryStore

logging.getLogger().setLevel(logging.INFO)
METRICS_HEADER = "x-tsroutes-metrics"
# Seconds each keep-warm ping spends reading the tile archive ahead of time. It stays well under
# the 29-second function timeout; set TSROUTES_PRELOAD_SECONDS=0 to switch preloading off.
PRELOAD_SECONDS = 20.0
# While the archive is not fully read, a ping sends the next one at once (asynchronously, to this same
# function) instead of waiting 5 minutes for the schedule. This many in a row at most, so it always stops.
PRELOAD_MAX_HOPS = 60


def continue_preload(context, hop: int) -> None:
    """Send the next keep-warm ping to this function now, without waiting for its answer."""
    import boto3

    payload = json.dumps({"warm": True, "preload_hop": hop}).encode()
    boto3.client("lambda").invoke(FunctionName=context.function_name, InvocationType="Event", Payload=payload)
_app: App | None = None


def get_app() -> App:
    global _app
    if _app is None:
        settings = load_settings()
        store = DynamoStore(settings.table) if settings.table else MemoryStore()
        _app = App(settings, store=store)
    return _app


def make_handler(get_application, send_next_ping=continue_preload):
    def handler(event: dict, context=None) -> dict:
        started = time.perf_counter()
        app = get_application()
        if event.get("warm"):
            # Scheduled keep-warm ping: touch the engine so the tile archive stays mapped, then
            # read the next part of the archive so the first long route in this copy is fast.
            app.engine._get_actor()
            budget_s = float(os.environ.get("TSROUTES_PRELOAD_SECONDS", PRELOAD_SECONDS))
            preload = app.engine.preload(budget_s)
            if preload["read_mb"]:
                logging.info("tile preload %s", json.dumps(preload))
            hop = int(event.get("preload_hop", 0)) + 1
            if preload["read_mb"] and not preload["done"] and context is not None and hop <= PRELOAD_MAX_HOPS:
                try:
                    send_next_ping(context, hop)
                    preload["next_ping"] = hop
                except Exception as exc:  # the 5-minute schedule carries on regardless
                    logging.warning("tile preload: next ping not sent: %s", exc)
            return {"warm": True, "preload": preload}

        if "httpMethod" in event:
            method, path = event["httpMethod"], event.get("path", "/")
        else:
            http = event.get("requestContext", {}).get("http", {})
            method, path = http.get("method", "GET"), event.get("rawPath", "/")
        request_id = event.get("requestContext", {}).get("requestId") or getattr(context, "aws_request_id", None)

        status, payload = handle(app, method, path, event.get("queryStringParameters") or {}, event.get("body"), request_id, bool(event.get("isBase64Encoded")))
        text = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
        metrics = dict(app.last_metrics)
        metrics["duration_ms"] = round((time.perf_counter() - started) * 1000, 1)
        metrics["memory_mb"] = int(getattr(context, "memory_limit_in_mb", 0) or 0)
        return {
            "statusCode": status,
            "headers": {"Content-Type": "application/json", "Cache-Control": "no-store", METRICS_HEADER: json.dumps(metrics, separators=(",", ":"))},
            "body": text,
        }

    return handler


handler = make_handler(get_app)
