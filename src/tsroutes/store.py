"""Persistence. DynamoDB in AWS, a dict in local development and tests.

One table, one item shape: id (S), body (B, gzip JSON), exp (N, epoch seconds, DynamoDB TTL).
Bodies above the 400 KB item limit are split into numbered part items.
"""

from __future__ import annotations

import gzip
import json
import time
from typing import Protocol

PART_BYTES = 350_000


class Store(Protocol):
    def put(self, key: str, value: dict, ttl_seconds: int) -> None: ...

    def get(self, key: str) -> dict | None: ...


class MemoryStore:
    def __init__(self) -> None:
        self._items: dict[str, tuple[float, bytes]] = {}
        self.reads = 0
        self.writes = 0

    def put(self, key: str, value: dict, ttl_seconds: int) -> None:
        self.writes += 1
        self._items[key] = (time.time() + ttl_seconds, gzip.compress(json.dumps(value, separators=(",", ":")).encode()))

    def get(self, key: str) -> dict | None:
        self.reads += 1
        item = self._items.get(key)
        if item is None or item[0] < time.time():
            return None
        return json.loads(gzip.decompress(item[1]))


class DynamoStore:
    def __init__(self, table_name: str, client=None) -> None:
        if client is None:
            import boto3

            client = boto3.client("dynamodb")
        self._client = client
        self._table = table_name
        # Request units used since the counters were last reset; one unit per KB written, per 4 KB read.
        self.reads = 0
        self.writes = 0

    def put(self, key: str, value: dict, ttl_seconds: int) -> None:
        body = gzip.compress(json.dumps(value, separators=(",", ":")).encode())
        exp = {"N": str(int(time.time()) + ttl_seconds)}
        parts = [body[i : i + PART_BYTES] for i in range(0, len(body), PART_BYTES)] or [b""]
        self.writes += sum(1 + (len(part) + 100) // 1024 for part in parts)
        for index, part in enumerate(parts[1:], start=1):
            self._client.put_item(TableName=self._table, Item={"id": {"S": f"{key}#p{index}"}, "body": {"B": part}, "exp": exp})
        self._client.put_item(
            TableName=self._table,
            Item={"id": {"S": key}, "body": {"B": parts[0]}, "exp": exp, "parts": {"N": str(len(parts))}},
        )

    def _get_item(self, key: str) -> dict | None:
        response = self._client.get_item(TableName=self._table, Key={"id": {"S": key}}, ConsistentRead=True)
        item = response.get("Item")
        self.reads += 1 if item is None else 1 + (len(bytes(item["body"]["B"])) + 100) // 4096
        return item

    def get(self, key: str) -> dict | None:
        item = self._get_item(key)
        # DynamoDB deletes expired items lazily, so the expiry is checked here as well.
        if item is None or int(item["exp"]["N"]) < time.time():
            return None
        body = bytes(item["body"]["B"])
        for index in range(1, int(item.get("parts", {"N": "1"})["N"])):
            part = self._get_item(f"{key}#p{index}")
            if part is None:
                return None
            body += bytes(part["body"]["B"])
        return json.loads(gzip.decompress(body))
