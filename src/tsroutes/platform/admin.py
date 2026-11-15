"""Admin console: the web page and the JSON API behind it.

Everything under /admin/api except `login` needs a session token. Sign-in is checked against
the login record in Parameter Store, and repeated failures from one address are locked out.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import os
import re
from pathlib import Path

from . import auth, pricing
from .clients import ClientError, ClientRegistry
from .keys import ApiGatewayKeys, KeyService
from .table import DynamoPlatformTable, PlatformTable

log = logging.getLogger("tsroutes.admin")
MAX_FAILED_LOGINS = 8
LOCKOUT_SECONDS = 15 * 60
CONSOLE_HTML = Path(__file__).with_name("console.html")
SECURITY_HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Strict-Transport-Security": "max-age=31536000",
}
CONTENT_SECURITY_POLICY = "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; img-src data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"


class AdminApp:
    def __init__(self, table: PlatformTable, keys: KeyService, plans: dict[str, dict], login, prices: dict[str, float] | None = None, project: str = "TourStruct Routes", key_prefix: str = "tsroutes", clock=None):
        self.table = table
        self.plans = plans
        self.login = login
        self.prices = {**pricing.DEFAULT_PRICES, **(prices or {})}
        self.project = project
        self._clock = clock or (lambda: dt.datetime.now(dt.timezone.utc))
        self.clients = ClientRegistry(table, keys, plans, key_prefix, self._clock)

    # ------------------------------------------------------------ usage

    def _range(self, query: dict) -> tuple[str, str, int]:
        try:
            days = max(1, min(90, int(query.get("days", "7"))))
        except ValueError:
            days = 7
        today = self._clock().date()
        return (today - dt.timedelta(days=days - 1)).isoformat(), today.isoformat(), days

    def _key_usage(self, key_id: str, start: str, end: str) -> list[tuple[str, dict[str, int]]]:
        return self.table.query_counters(f"usage#{key_id}", start, end)

    def _report(self, counters: dict[str, int]) -> dict:
        return {"usage": pricing.summary(counters), "cost": pricing.estimate(counters, self.prices)}

    def overview(self, query: dict) -> dict:
        start, end, days = self._range(query)
        total: dict[str, int] = {}
        by_day: dict[str, dict[str, int]] = {}
        clients = []
        for client in self.clients.list():
            counters: dict[str, int] = {}
            for key in client["keys"]:
                for day, row in self._key_usage(key["key_id"], start, end):
                    pricing.merge(counters, row)
                    pricing.merge(by_day.setdefault(day, {}), row)
            pricing.merge(total, counters)
            if client["status"] != "deleted" or counters.get("req"):
                clients.append({**{name: client[name] for name in ("client_id", "name", "plan", "status")}, "active_keys": sum(1 for key in client["keys"] if key["status"] != "retired"), **self._report(counters)})
        clients.sort(key=lambda item: -item["usage"]["requests"])
        series = []
        for offset in range(days):
            day = (dt.date.fromisoformat(start) + dt.timedelta(days=offset)).isoformat()
            row = by_day.get(day, {})
            series.append({"day": day, "requests": row.get("req", 0), "served_from_cache": row.get("hit", 0), "errors": row.get("e4", 0) + row.get("e5", 0), "cost_usd": pricing.estimate(row, self.prices)["total_usd"]})
        return {
            "project": self.project,
            "range": {"from": start, "to": end, "days": days},
            "totals": self._report(total),
            "clients": clients,
            "days": series,
            "operations": dict(sorted(((name[3:], value) for name, value in total.items() if name.startswith("op_")), key=lambda item: -item[1])),
            "regions": dict(sorted(((name[3:], value) for name, value in total.items() if name.startswith("rg_")), key=lambda item: -item[1])),
        }

    def client_detail(self, client_id: str, query: dict) -> dict:
        start, end, days = self._range(query)
        client = self.clients.get(client_id)
        total: dict[str, int] = {}
        by_day: dict[str, dict[str, int]] = {}
        keys = []
        for key in client["keys"]:
            counters: dict[str, int] = {}
            for day, row in self._key_usage(key["key_id"], start, end):
                pricing.merge(counters, row)
                pricing.merge(by_day.setdefault(day, {}), row)
            pricing.merge(total, counters)
            keys.append({**key, "requests": counters.get("req", 0)})
        series = []
        for offset in range(days):
            day = (dt.date.fromisoformat(start) + dt.timedelta(days=offset)).isoformat()
            row = by_day.get(day, {})
            series.append({"day": day, "requests": row.get("req", 0), "served_from_cache": row.get("hit", 0), "errors": row.get("e4", 0) + row.get("e5", 0), "cost_usd": pricing.estimate(row, self.prices)["total_usd"]})
        return {
            "client": {**client, "keys": keys},
            "plan": self.plans.get(client["plan"]),
            "range": {"from": start, "to": end, "days": days},
            **self._report(total),
            "days": series,
            "operations": dict(sorted(((name[3:], value) for name, value in total.items() if name.startswith("op_")), key=lambda item: -item[1])),
        }

    def settings(self) -> dict:
        return {
            "project": self.project,
            "plans": {name: {key: value for key, value in plan.items() if key != "id"} for name, plan in self.plans.items()},
            "prices_usd": self.prices,
            "notes": [
                "Costs are estimates from list prices and from what the functions measure about themselves. They are not your AWS bill.",
                "The free tier is ignored, so a small deployment usually pays less than shown.",
                "Shared costs are not split between clients: image storage, keep-warm pings and logs.",
                "'Served from cache' counts answers that a warm copy of a regional function already had in memory.",
            ],
        }

    # ------------------------------------------------------------ sign-in

    def _sign_in(self, body: dict, source: str) -> tuple[int, dict]:
        attempts_key = (f"login#{source}", "fail")
        attempts = self.table.get_doc(*attempts_key) or {"count": 0}
        if attempts["count"] >= MAX_FAILED_LOGINS:
            return 429, {"error": {"code": "LOCKED_OUT", "message": "Too many failed sign-ins from this address. Try again in 15 minutes."}}
        record = self.login.load()
        if not auth.verify_password(record, str(body.get("username", "")), str(body.get("password", ""))):
            self.table.put_doc(*attempts_key, {"count": attempts["count"] + 1}, LOCKOUT_SECONDS)
            return 401, {"error": {"code": "BAD_CREDENTIALS", "message": "Wrong username or password."}}
        self.table.delete(*attempts_key)
        token, expires = auth.issue_token(record, self._clock().timestamp())
        return 200, {"token": token, "expires_at": dt.datetime.fromtimestamp(expires, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "username": record["username"], "project": self.project}

    def _signed_in(self, headers: dict) -> bool:
        value = next((item for name, item in headers.items() if name.lower() == "authorization"), "")
        if not value.startswith("Bearer "):
            return False
        return auth.check_token(self.login.load(), value[7:], self._clock().timestamp())

    # ------------------------------------------------------------ HTTP

    def handle(self, method: str, path: str, query: dict | None, headers: dict | None, body: str | None, source: str = "local") -> tuple[int, dict, str]:
        query, headers = query or {}, headers or {}
        index = path.find("/admin")
        path = (path[index:] if index >= 0 else path).rstrip("/") or "/admin"
        if method == "GET" and path == "/admin":
            page_headers = {**SECURITY_HEADERS, "Content-Type": "text/html; charset=utf-8", "Content-Security-Policy": CONTENT_SECURITY_POLICY}
            return 200, page_headers, CONSOLE_HTML.read_text()

        status, payload = self._api(method, path, query, headers, body, source)
        return status, {**SECURITY_HEADERS, "Content-Type": "application/json"}, json.dumps(payload, separators=(",", ":"))

    def _api(self, method: str, path: str, query: dict, headers: dict, body: str | None, source: str) -> tuple[int, dict]:
        try:
            data = json.loads(body) if body else {}
            if not isinstance(data, dict):
                raise ValueError
        except ValueError:
            return 400, {"error": {"code": "INVALID_INPUT", "message": "The request body must be a JSON object."}}
        try:
            if (method, path) == ("POST", "/admin/api/login"):
                return self._sign_in(data, source)
            if not self._signed_in(headers):
                return 401, {"error": {"code": "NOT_SIGNED_IN", "message": "Sign in first."}}

            if (method, path) == ("GET", "/admin/api/overview"):
                return 200, self.overview(query)
            if (method, path) == ("GET", "/admin/api/settings"):
                return 200, self.settings()
            if (method, path) == ("GET", "/admin/api/clients"):
                self.clients.sweep()
                return 200, {"clients": self.clients.list(), "plans": list(self.plans)}
            if (method, path) == ("POST", "/admin/api/clients"):
                client, value = self.clients.create(str(data.get("name", "")), str(data.get("contact", "")), str(data.get("plan", "")))
                return 201, {"client": client, "api_key": value}

            match = re.fullmatch(r"/admin/api/clients/([a-z0-9-]{1,40})(?:/(rotate|suspend|resume|plan|keys/([A-Za-z0-9]{1,40})/retire))?", path)
            if match:
                client_id, action, key_id = match.groups()
                if action is None and method == "GET":
                    return 200, self.client_detail(client_id, query)
                if action is None and method == "DELETE":
                    return 200, {"client": self.clients.delete(client_id)}
                if method == "POST" and action == "rotate":
                    try:
                        grace = int(data.get("grace_hours", 0))
                    except (TypeError, ValueError):
                        raise ClientError(400, "INVALID_INPUT", "grace_hours must be a whole number.") from None
                    client, value = self.clients.rotate(client_id, grace)
                    return 201, {"client": client, "api_key": value}
                if method == "POST" and action == "suspend":
                    return 200, {"client": self.clients.suspend(client_id)}
                if method == "POST" and action == "resume":
                    return 200, {"client": self.clients.resume(client_id)}
                if method == "POST" and action == "plan":
                    return 200, {"client": self.clients.change_plan(client_id, str(data.get("plan", "")))}
                if method == "POST" and key_id:
                    return 200, {"client": self.clients.retire_key(client_id, key_id)}
            return 404, {"error": {"code": "NOT_FOUND", "message": "No such admin endpoint."}}
        except ClientError as error:
            return error.status, {"error": {"code": error.code, "message": error.message}}
        except Exception:
            log.exception("admin request failed")
            return 500, {"error": {"code": "INTERNAL_ERROR", "message": "Unexpected error. See the function's logs."}}


_app: AdminApp | None = None


def get_app() -> AdminApp:
    global _app
    if _app is None:
        plans = json.loads(os.environ["TSROUTES_PLANS"])
        prefix = os.environ.get("TSROUTES_PREFIX", "tsroutes")
        _app = AdminApp(
            table=DynamoPlatformTable(os.environ["TSROUTES_PLATFORM_TABLE"]),
            keys=ApiGatewayKeys(plans, tags={"project": prefix}, plan_name_prefix=prefix),
            plans=plans,
            login=auth.SsmLogin(os.environ["TSROUTES_LOGIN_PARAMETER"]),
            prices=json.loads(os.environ.get("TSROUTES_PRICES", "{}")),
            project=os.environ.get("TSROUTES_PROJECT_NAME", "TourStruct Routes"),
            key_prefix=prefix,
        )
    return _app


def handler(event: dict, context=None) -> dict:
    app = get_app()
    if event.get("action") == "sweep":
        return {"retired": app.clients.sweep()}
    identity = (event.get("requestContext") or {}).get("identity") or {}
    status, headers, body = app.handle(
        event.get("httpMethod", "GET"),
        event.get("path", "/admin"),
        event.get("queryStringParameters") or {},
        event.get("headers") or {},
        event.get("body"),
        identity.get("sourceIp", "unknown"),
    )
    return {"statusCode": status, "headers": headers, "body": body}
