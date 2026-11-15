#!/usr/bin/env python3
"""Write api/openapi.json from the request models and routing table, so the document cannot drift from the code.

    python scripts/gen_openapi.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from pydantic.json_schema import models_json_schema  # noqa: E402

from tsroutes import __version__  # noqa: E402
from tsroutes.api import ROUTES  # noqa: E402
from tsroutes.errors import CATALOGUE  # noqa: E402


def main() -> None:
    models = [model for _, _, _, model, _ in ROUTES if model is not None]
    _, definitions = models_json_schema([(model, "validation") for model in models], ref_template="#/components/schemas/{model}")
    schemas = definitions.get("$defs", {})
    schemas["Error"] = {
        "type": "object",
        "required": ["ok", "error"],
        "properties": {
            "ok": {"const": False},
            "error": {
                "type": "object",
                "required": ["code", "message", "retryable", "hint", "details"],
                "properties": {
                    "code": {"type": "string", "enum": sorted(CATALOGUE)},
                    "message": {"type": "string"},
                    "retryable": {"type": "boolean"},
                    "hint": {"type": "string"},
                    "details": {"type": "object"},
                },
            },
            "meta": {"type": "object"},
        },
    }
    schemas["Success"] = {
        "type": "object",
        "required": ["ok", "warnings"],
        "description": "Endpoint-specific fields next to ok, warnings and meta. See docs/api-reference.md for each shape.",
        "properties": {
            "ok": {"const": True},
            "warnings": {"type": "array", "items": {"type": "object", "properties": {"code": {"type": "string"}, "message": {"type": "string"}}}},
            "meta": {"type": "object"},
        },
        "additionalProperties": True,
    }

    statuses = sorted({status for status, _, _ in CATALOGUE.values()})
    error_responses = {str(status): {"description": ", ".join(sorted(code for code, (s, _, _) in CATALOGUE.items() if s == status)), "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Error"}}}} for status in statuses}
    view = {"name": "view", "in": "query", "required": False, "schema": {"type": "string", "enum": ["full", "compact"]}, "description": "compact: minutes and kilometres, no coordinates, no nulls. For token-limited callers."}

    paths: dict = {}
    for method, template, operation, model, summary in ROUTES:
        item: dict = {
            "operationId": operation,
            "summary": summary,
            "parameters": [view],
            "responses": {"200": {"description": "Success", "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Success"}}}}, **error_responses},
        }
        if method == "POST":
            item["requestBody"] = {"required": True, "content": {"application/json": {"schema": {"$ref": f"#/components/schemas/{model.__name__}"}}}}
        elif "{route_id}" in template:
            item["parameters"] = [
                {"name": "route_id", "in": "path", "required": True, "schema": schemas["RouteDetailsRequest"]["properties"]["route_id"]},
                {"name": "include", "in": "query", "required": False, "schema": {"type": "string"}, "description": "Comma-separated: maneuvers, geometry, stops."},
                view,
            ]
        paths.setdefault(template, {})[method.lower()] = item

    document = {
        "openapi": "3.1.0",
        "info": {
            "title": "TourStruct Routes API",
            "version": __version__,
            "description": "Journey planning on OpenStreetMap data. Every distance, duration and route comes from the Valhalla routing engine; callers never need to compute them. Each client authenticates with its own API key in the x-api-key header.",
            "license": {"name": "MIT"},
        },
        "servers": [
            {"url": "https://routes.tourstruct.net", "description": "Your own domain (config/project.json)"},
            {"url": "https://{api_id}.execute-api.{aws_region}.amazonaws.com/prod", "description": "The address AWS assigns", "variables": {"api_id": {"default": "your-api-id"}, "aws_region": {"default": "us-east-1"}}},
        ],
        "security": [{"ApiKey": []}],
        "paths": paths,
        "components": {"securitySchemes": {"ApiKey": {"type": "apiKey", "in": "header", "name": "x-api-key"}}, "schemas": dict(sorted(schemas.items()))},
    }
    out = ROOT / "api" / "openapi.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(document, indent=2) + "\n")
    print(f"{out.relative_to(ROOT)}: {len(paths)} paths, {len(schemas)} schemas")


if __name__ == "__main__":
    main()
