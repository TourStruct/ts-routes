"""API keys.

In AWS the keys are real API Gateway keys attached to a usage plan, so the gateway itself
rejects unknown or retired keys and enforces each plan's daily quota and rate limit before
any function runs. `LocalKeys` imitates that on a laptop.
"""

from __future__ import annotations

import secrets
import time
from typing import Protocol


class KeyService(Protocol):
    def create(self, name: str, plan: str, description: str = "") -> tuple[str, str]: ...

    def delete(self, key_id: str) -> None: ...

    def set_enabled(self, key_id: str, enabled: bool) -> None: ...

    def change_plan(self, key_id: str, old_plan: str, new_plan: str) -> None: ...


class ApiGatewayKeys:
    def __init__(self, plans: dict[str, dict], client=None, tags: dict[str, str] | None = None, plan_name_prefix: str = "tsroutes"):
        self._plans = plans
        self._client = client
        self._tags = tags or {}
        self._plan_name_prefix = plan_name_prefix
        self._plan_ids: dict[str, str] = {name: plan["id"] for name, plan in plans.items() if plan.get("id")}

    def _api(self):
        if self._client is None:
            import boto3

            self._client = boto3.client("apigateway")
        return self._client

    def _plan_id(self, plan: str) -> str:
        """Usage plans are found by name ("<prefix>-<plan>"), so the function needs no ids at deploy time."""
        if plan not in self._plan_ids:
            api, position = self._api(), None
            while True:
                page = api.get_usage_plans(limit=500, **({"position": position} if position else {}))
                for item in page.get("items", []):
                    for name in self._plans:
                        if item["name"] == f"{self._plan_name_prefix}-{name}":
                            self._plan_ids[name] = item["id"]
                position = page.get("position")
                if not position:
                    break
        if plan not in self._plan_ids:
            raise RuntimeError(f"Usage plan '{self._plan_name_prefix}-{plan}' does not exist. Deploy the platform stack again.")
        return self._plan_ids[plan]

    def create(self, name: str, plan: str, description: str = "") -> tuple[str, str]:
        api = self._api()
        plan_id = self._plan_id(plan)
        key = api.create_api_key(name=name, description=description[:250], enabled=True, generateDistinctId=True, tags=self._tags)
        try:
            api.create_usage_plan_key(usagePlanId=plan_id, keyId=key["id"], keyType="API_KEY")
        except Exception:
            # Never leave a key that is not attached to a plan: it would be useless and invisible.
            api.delete_api_key(apiKey=key["id"])
            raise
        return key["id"], key["value"]

    def delete(self, key_id: str) -> None:
        api = self._api()
        try:
            api.delete_api_key(apiKey=key_id)
        except api.exceptions.NotFoundException:
            pass

    def set_enabled(self, key_id: str, enabled: bool) -> None:
        self._api().update_api_key(apiKey=key_id, patchOperations=[{"op": "replace", "path": "/enabled", "value": "true" if enabled else "false"}])

    def change_plan(self, key_id: str, old_plan: str, new_plan: str) -> None:
        api = self._api()
        try:
            api.delete_usage_plan_key(usagePlanId=self._plan_id(old_plan), keyId=key_id)
        except api.exceptions.NotFoundException:
            pass
        api.create_usage_plan_key(usagePlanId=self._plan_id(new_plan), keyId=key_id, keyType="API_KEY")


class LocalKeys:
    """In-memory stand-in for API Gateway keys and usage plans."""

    def __init__(self, plans: dict[str, dict]):
        self._plans = plans
        self.keys: dict[str, dict] = {}
        self._used: dict[tuple[str, str], int] = {}

    def create(self, name: str, plan: str, description: str = "") -> tuple[str, str]:
        key_id, value = secrets.token_hex(5), secrets.token_urlsafe(30)
        self.keys[key_id] = {"name": name, "value": value, "enabled": True, "plan": plan}
        return key_id, value

    def delete(self, key_id: str) -> None:
        self.keys.pop(key_id, None)

    def set_enabled(self, key_id: str, enabled: bool) -> None:
        self.keys[key_id]["enabled"] = enabled

    def change_plan(self, key_id: str, old_plan: str, new_plan: str) -> None:
        self.keys[key_id]["plan"] = new_plan

    def admit(self, value: str | None) -> tuple[str | None, str | None]:
        """What the gateway does at the door. Returns (key id, None) or (None, error code)."""
        for key_id, key in self.keys.items():
            if value and secrets.compare_digest(key["value"], value) and key["enabled"]:
                day = (key_id, time.strftime("%Y-%m-%d", time.gmtime()))
                if self._used.get(day, 0) >= self._plans[key["plan"]]["requests_per_day"]:
                    return None, "QUOTA_EXCEEDED"
                self._used[day] = self._used.get(day, 0) + 1
                return key_id, None
        return None, "INVALID_API_KEY"
