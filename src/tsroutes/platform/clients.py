"""Clients and their API keys.

A client is one customer of the API. It has a plan (daily quota and rate limit) and one or
more keys. Keys are rotated, never edited: a new key is issued and the old one is retired,
either at once or after a grace period so the client has time to switch.
"""

from __future__ import annotations

import datetime as dt
import re
import secrets

from .keys import KeyService
from .table import PlatformTable

MAX_GRACE_HOURS = 30 * 24


class ClientError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def _iso(moment: dt.datetime) -> str:
    return moment.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class ClientRegistry:
    def __init__(self, table: PlatformTable, keys: KeyService, plans: dict[str, dict], key_prefix: str = "tsroutes", clock=None):
        self._table = table
        self._keys = keys
        self._plans = plans
        self._prefix = key_prefix
        self._clock = clock or (lambda: dt.datetime.now(dt.timezone.utc))

    # ------------------------------------------------------------ reading

    def list(self) -> list[dict]:
        clients = self._table.scan_docs("client#")
        return sorted(clients, key=lambda client: (client["status"] == "deleted", client["name"].lower()))

    def get(self, client_id: str) -> dict:
        client = self._table.get_doc(f"client#{client_id}", "meta")
        if client is None:
            raise ClientError(404, "CLIENT_NOT_FOUND", "No such client.")
        return client

    def _save(self, client: dict) -> dict:
        self._table.put_doc(f"client#{client['client_id']}", "meta", client)
        return client

    # ------------------------------------------------------------ changing

    def _check_plan(self, plan: str) -> None:
        if plan not in self._plans:
            raise ClientError(400, "INVALID_INPUT", f"Unknown plan '{plan}'. Choose one of: {', '.join(self._plans)}.")

    def _issue_key(self, client: dict) -> str:
        number = len(client["keys"]) + 1
        key_id, value = self._keys.create(f"{self._prefix}-{client['client_id']}-{number}", client["plan"], f"{client['name']} (key {number})")
        client["keys"].append({"key_id": key_id, "label": f"...{value[-4:]}", "number": number, "status": "active", "created_at": _iso(self._clock())})
        return value

    def create(self, name: str, contact: str, plan: str) -> tuple[dict, str]:
        name, contact = (name or "").strip(), (contact or "").strip()
        if not 1 <= len(name) <= 80:
            raise ClientError(400, "INVALID_INPUT", "A client name of 1 to 80 characters is required.")
        if len(contact) > 120:
            raise ClientError(400, "INVALID_INPUT", "Contact is limited to 120 characters.")
        self._check_plan(plan)
        slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:24] or "client"
        client = {
            "client_id": f"{slug}-{secrets.token_hex(3)}",
            "name": name,
            "contact": contact,
            "plan": plan,
            "status": "active",
            "created_at": _iso(self._clock()),
            "keys": [],
        }
        value = self._issue_key(client)
        return self._save(client), value

    def _retire(self, key: dict) -> None:
        self._keys.delete(key["key_id"])
        key["status"] = "retired"
        key["retired_at"] = _iso(self._clock())
        key.pop("retire_at", None)

    def rotate(self, client_id: str, grace_hours: int = 0) -> tuple[dict, str]:
        """Issue a new key. Older keys stop working now, or after the grace period."""
        client = self.get(client_id)
        if client["status"] != "active":
            raise ClientError(409, "CLIENT_NOT_ACTIVE", "Only an active client can get a new key. Resume the client first.")
        if not 0 <= grace_hours <= MAX_GRACE_HOURS:
            raise ClientError(400, "INVALID_INPUT", f"grace_hours must be between 0 and {MAX_GRACE_HOURS}.")
        retire_at = _iso(self._clock() + dt.timedelta(hours=grace_hours))
        for key in client["keys"]:
            if key["status"] in ("active", "retiring"):
                if grace_hours == 0:
                    self._retire(key)
                elif key["status"] == "active":
                    key["status"], key["retire_at"] = "retiring", retire_at
        value = self._issue_key(client)
        return self._save(client), value

    def retire_key(self, client_id: str, key_id: str) -> dict:
        client = self.get(client_id)
        key = next((item for item in client["keys"] if item["key_id"] == key_id), None)
        if key is None:
            raise ClientError(404, "KEY_NOT_FOUND", "No such key for this client.")
        if key["status"] != "retired":
            self._retire(key)
        return self._save(client)

    def _set_enabled(self, client: dict, enabled: bool) -> None:
        for key in client["keys"]:
            if key["status"] in ("active", "retiring"):
                self._keys.set_enabled(key["key_id"], enabled)

    def suspend(self, client_id: str) -> dict:
        client = self.get(client_id)
        if client["status"] == "active":
            self._set_enabled(client, False)
            client["status"] = "suspended"
        return self._save(client)

    def resume(self, client_id: str) -> dict:
        client = self.get(client_id)
        if client["status"] == "suspended":
            self._set_enabled(client, True)
            client["status"] = "active"
        return self._save(client)

    def change_plan(self, client_id: str, plan: str) -> dict:
        self._check_plan(plan)
        client = self.get(client_id)
        if client["status"] == "deleted":
            raise ClientError(409, "CLIENT_NOT_ACTIVE", "This client was deleted.")
        if plan != client["plan"]:
            for key in client["keys"]:
                if key["status"] in ("active", "retiring"):
                    self._keys.change_plan(key["key_id"], client["plan"], plan)
            client["plan"] = plan
        return self._save(client)

    def delete(self, client_id: str) -> dict:
        """Retire every key. The record and its usage history are kept for reporting."""
        client = self.get(client_id)
        for key in client["keys"]:
            if key["status"] != "retired":
                self._retire(key)
        client["status"] = "deleted"
        client["deleted_at"] = _iso(self._clock())
        return self._save(client)

    def sweep(self) -> int:
        """Retire keys whose grace period has ended. Run hourly, and whenever the console lists clients."""
        now, retired = _iso(self._clock()), 0
        for client in self._table.scan_docs("client#"):
            due = [key for key in client["keys"] if key["status"] == "retiring" and key.get("retire_at", "9999") <= now]
            for key in due:
                self._retire(key)
                retired += 1
            if due:
                self._save(client)
        return retired
