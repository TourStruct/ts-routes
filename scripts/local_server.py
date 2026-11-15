#!/usr/bin/env python3
"""Run the API on your computer against a region you built.

    python scripts/local_server.py ad            # http://127.0.0.1:8080/v1/coverage

Uses an in-memory store instead of DynamoDB. Optional providers are switched on with the same
environment variables as in AWS (TSROUTES_TRANSIT_URL, TSROUTES_WEATHER, TSROUTES_CONTACT).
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

from tsroutes.api import handle  # noqa: E402
from tsroutes.config import load_settings  # noqa: E402
from tsroutes.service import App  # noqa: E402


def build_app(region: str) -> App:
    env = dict(os.environ)
    env.setdefault("TSROUTES_DATA_DIR", str(ROOT / "data" / region))
    env.setdefault("TSROUTES_REGION_CONFIG", str(ROOT / "config" / "regions" / f"{region}.json"))
    return App(load_settings(env))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("region")
    parser.add_argument("--port", type=int, default=8080)
    args = parser.parse_args()
    app = build_app(args.region)

    class Handler(BaseHTTPRequestHandler):
        def _serve(self) -> None:
            parts = urlsplit(self.path)
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length).decode() if length else None
            status, payload = handle(app, self.command, parts.path, dict(parse_qsl(parts.query)), body)
            data = json.dumps(payload, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        do_GET = do_POST = _serve

        def log_message(self, fmt, *values):
            sys.stderr.write("%s %s\n" % (self.command, self.path))

    # One request at a time, like a Lambda execution environment.
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    server.daemon_threads = False
    print(f"Serving region '{args.region}' on http://127.0.0.1:{args.port}/v1/coverage")
    server.serve_forever()


if __name__ == "__main__":
    main()
