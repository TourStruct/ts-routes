"""AWS Lambda entry point of a regional function.

It is invoked by the front-door function (or directly by API Gateway / a Function URL) with an
API Gateway proxy event. Next to the normal answer it returns one extra header with what the
request used, so the front door can attribute cost to the calling client.
"""

from __future__ import annotations

import base64
import json
import logging
import time

from .api import handle
from .config import load_settings
from .service import App
from .store import DynamoStore, MemoryStore

logging.getLogger().setLevel(logging.INFO)
METRICS_HEADER = "x-tsroutes-metrics"
_app: App | None = None


def get_app() -> App:
    global _app
    if _app is None:
        settings = load_settings()
        store = DynamoStore(settings.table) if settings.table else MemoryStore()
        _app = App(settings, store=store)
    return _app


def make_handler(get_application):
    def handler(event: dict, context=None) -> dict:
        started = time.perf_counter()
        app = get_application()
        if event.get("warm"):
            # Scheduled keep-warm ping: touch the engine so the tile archive stays mapped.
            app.engine._get_actor()
            return {"warm": True}

        if "httpMethod" in event:
            method, path = event["httpMethod"], event.get("path", "/")
        else:
            http = event.get("requestContext", {}).get("http", {})
            method, path = http.get("method", "GET"), event.get("rawPath", "/")
        body = event.get("body")
        if body and event.get("isBase64Encoded"):
            body = base64.b64decode(body).decode()
        request_id = event.get("requestContext", {}).get("requestId") or getattr(context, "aws_request_id", None)

        status, payload = handle(app, method, path, event.get("queryStringParameters") or {}, body, request_id)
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
