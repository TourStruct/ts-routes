#!/usr/bin/env python3
"""Run the whole platform on your computer: API keys, the front door, regions and the admin console.

    python scripts/local_platform.py ad            one region
    python scripts/local_platform.py ie ad         several regions behind one address

    Admin console:  http://127.0.0.1:8080/admin     (the password is printed when the server starts)
    API:            http://127.0.0.1:8080/v1/...    (needs an x-api-key created in the console)

Everything is kept in memory and is gone when you stop the server. In AWS the same code runs
with API Gateway keys, DynamoDB and Parameter Store instead.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsroutes.config import load_settings  # noqa: E402
from tsroutes.lambda_handler import make_handler  # noqa: E402
from tsroutes.platform import auth  # noqa: E402
from tsroutes.platform.admin import AdminApp  # noqa: E402
from tsroutes.platform.front import serve  # noqa: E402
from tsroutes.platform.keys import LocalKeys  # noqa: E402
from tsroutes.platform.project import load_project  # noqa: E402
from tsroutes.platform.table import MemoryPlatformTable  # noqa: E402
from tsroutes.service import App  # noqa: E402

GATE_ERRORS = {
    "INVALID_API_KEY": (403, "FORBIDDEN", "Missing or invalid API key. Send it in the x-api-key header."),
    "QUOTA_EXCEEDED": (429, "RATE_LIMITED", "The daily request quota of this API key is used up."),
}


class LambdaContext:
    def __init__(self, memory_mb: int):
        self.memory_limit_in_mb = memory_mb
        self.aws_request_id = None


def build(regions: list[str], password: str | None = None, username: str = "admin"):
    project = load_project(ROOT)
    handlers, region_map = {}, {}
    for region in regions:
        env = dict(os.environ, TSROUTES_DATA_DIR=str(ROOT / "data" / region), TSROUTES_REGION_CONFIG=str(ROOT / "config" / "regions" / f"{region}.json"))
        app = App(load_settings(env))
        handlers[project.function_name(region)] = make_handler(lambda app=app: app)
        region_map[region] = {"function": project.function_name(region), "bbox": app.settings.manifest["bbox"]}

    table = MemoryPlatformTable()
    keys = LocalKeys(project.plans)
    password = password or auth.generate_password()
    admin = AdminApp(table, keys, project.plans, auth.StaticLogin(auth.new_login_record(username, password)), project.prices, project.name, project.slug)

    def invoke(function_name: str, event: dict) -> dict:
        return handlers[function_name](event, LambdaContext(2048))

    def api_request(method: str, path: str, query: dict, headers: dict, body: str | None) -> tuple[int, dict, str]:
        key_value = next((value for name, value in headers.items() if name.lower() == "x-api-key"), None)
        key_id, error = keys.admit(key_value)
        if error:
            status, code, message = GATE_ERRORS[error]
            return status, {"Content-Type": "application/json"}, json.dumps({"ok": False, "error": {"code": code, "message": message, "retryable": False, "hint": "", "details": {}}})
        event = {"httpMethod": method, "path": path, "queryStringParameters": query, "body": body, "requestContext": {"identity": {"apiKeyId": key_id}}}
        response = serve(event, region_map, table, invoke, memory_mb=256)
        return response["statusCode"], response.get("headers", {}), response["body"]

    return project, admin, api_request, password, username


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("regions", nargs="+")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--password", help="console password (default: a random one, printed at start)")
    args = parser.parse_args()
    project, admin, api_request, password, username = build(args.regions, args.password)

    class Handler(BaseHTTPRequestHandler):
        def _serve(self) -> None:
            parts = urlsplit(self.path)
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length).decode() if length else None
            query, headers = dict(parse_qsl(parts.query)), dict(self.headers.items())
            if parts.path.startswith("/admin"):
                status, out_headers, text = admin.handle(self.command, parts.path, query, headers, body, self.client_address[0])
            elif parts.path.startswith("/v1/"):
                status, out_headers, text = api_request(self.command, parts.path, query, headers, body)
            else:
                status, out_headers, text = 404, {"Content-Type": "application/json"}, json.dumps({"ok": False, "error": {"code": "NOT_FOUND", "message": "No such endpoint."}})
            data = text.encode()
            self.send_response(status)
            for name, value in out_headers.items():
                if name.lower() != "strict-transport-security":
                    self.send_header(name, value)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        do_GET = do_POST = do_DELETE = _serve

        def log_message(self, fmt, *values):
            sys.stderr.write("%s %s\n" % (self.command, self.path.split("?")[0]))

    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"{project.name}: regions {', '.join(args.regions)}")
    print(f"  Admin console  http://127.0.0.1:{args.port}/admin")
    print(f"  Username       {username}")
    print(f"  Password       {password}")
    print(f"  API            http://127.0.0.1:{args.port}/v1/coverage   (create a client in the console to get an API key)")
    server.serve_forever()


if __name__ == "__main__":
    main()
