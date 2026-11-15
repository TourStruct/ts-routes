"""The platform table: client records, usage counters and login attempts.

One DynamoDB table with a partition key `pk` and a sort key `sk`.

    client#<id>     / meta          a client record (JSON in `doc`)
    usage#<key id>  / YYYY-MM-DD    one day of counters for one API key (numeric attributes)
    login#<source>  / fail          failed sign-in counter, expires by itself
"""

from __future__ import annotations

import json
import time
from typing import Protocol


class PlatformTable(Protocol):
    def put_doc(self, pk: str, sk: str, doc: dict, ttl_seconds: int | None = None) -> None: ...

    def get_doc(self, pk: str, sk: str) -> dict | None: ...

    def delete(self, pk: str, sk: str) -> None: ...

    def scan_docs(self, pk_prefix: str) -> list[dict]: ...

    def add(self, pk: str, sk: str, counters: dict[str, int], ttl_seconds: int) -> dict[str, int]: ...

    def query_counters(self, pk: str, sk_from: str, sk_to: str) -> list[tuple[str, dict[str, int]]]: ...


class MemoryPlatformTable:
    def __init__(self) -> None:
        self.docs: dict[tuple[str, str], tuple[float | None, dict]] = {}
        self.counters: dict[tuple[str, str], dict[str, int]] = {}
        self.writes = 0

    def put_doc(self, pk: str, sk: str, doc: dict, ttl_seconds: int | None = None) -> None:
        self.docs[(pk, sk)] = (time.time() + ttl_seconds if ttl_seconds else None, json.loads(json.dumps(doc)))

    def get_doc(self, pk: str, sk: str) -> dict | None:
        item = self.docs.get((pk, sk))
        if item is None or (item[0] is not None and item[0] < time.time()):
            return None
        return json.loads(json.dumps(item[1]))

    def delete(self, pk: str, sk: str) -> None:
        self.docs.pop((pk, sk), None)
        self.counters.pop((pk, sk), None)

    def scan_docs(self, pk_prefix: str) -> list[dict]:
        return [json.loads(json.dumps(doc)) for (pk, _), (_, doc) in sorted(self.docs.items()) if pk.startswith(pk_prefix)]

    def add(self, pk: str, sk: str, counters: dict[str, int], ttl_seconds: int) -> dict[str, int]:
        self.writes += 1
        row = self.counters.setdefault((pk, sk), {})
        for name, value in counters.items():
            row[name] = row.get(name, 0) + int(value)
        return dict(row)

    def query_counters(self, pk: str, sk_from: str, sk_to: str) -> list[tuple[str, dict[str, int]]]:
        return [(sk, dict(row)) for (item_pk, sk), row in sorted(self.counters.items()) if item_pk == pk and sk_from <= sk <= sk_to]


class DynamoPlatformTable:
    def __init__(self, table_name: str, client=None) -> None:
        if client is None:
            import boto3

            client = boto3.client("dynamodb")
        self._client = client
        self._table = table_name

    def put_doc(self, pk: str, sk: str, doc: dict, ttl_seconds: int | None = None) -> None:
        item = {"pk": {"S": pk}, "sk": {"S": sk}, "doc": {"S": json.dumps(doc, separators=(",", ":"))}}
        if ttl_seconds:
            item["exp"] = {"N": str(int(time.time()) + ttl_seconds)}
        self._client.put_item(TableName=self._table, Item=item)

    def get_doc(self, pk: str, sk: str) -> dict | None:
        item = self._client.get_item(TableName=self._table, Key={"pk": {"S": pk}, "sk": {"S": sk}}, ConsistentRead=True).get("Item")
        if item is None or "doc" not in item:
            return None
        if "exp" in item and int(item["exp"]["N"]) < time.time():
            return None
        return json.loads(item["doc"]["S"])

    def delete(self, pk: str, sk: str) -> None:
        self._client.delete_item(TableName=self._table, Key={"pk": {"S": pk}, "sk": {"S": sk}})

    def scan_docs(self, pk_prefix: str) -> list[dict]:
        docs: list[dict] = []
        arguments = {
            "TableName": self._table,
            "FilterExpression": "begins_with(pk, :prefix) AND attribute_exists(doc)",
            "ExpressionAttributeValues": {":prefix": {"S": pk_prefix}},
            "ConsistentRead": True,
        }
        while True:
            page = self._client.scan(**arguments)
            docs.extend(json.loads(item["doc"]["S"]) for item in page.get("Items", []))
            if "LastEvaluatedKey" not in page:
                return docs
            arguments["ExclusiveStartKey"] = page["LastEvaluatedKey"]

    def add(self, pk: str, sk: str, counters: dict[str, int], ttl_seconds: int) -> dict[str, int]:
        """Atomically add to numeric attributes. One write unit while the item stays under 1 KB."""
        names, values, parts = {"#exp": "exp"}, {":exp": {"N": str(int(time.time()) + ttl_seconds)}}, []
        for index, (name, value) in enumerate(sorted(counters.items())):
            names[f"#c{index}"] = name
            values[f":v{index}"] = {"N": str(int(value))}
            parts.append(f"#c{index} :v{index}")
        response = self._client.update_item(
            TableName=self._table,
            Key={"pk": {"S": pk}, "sk": {"S": sk}},
            UpdateExpression="ADD " + ", ".join(parts) + " SET #exp = :exp",
            ExpressionAttributeNames=names,
            ExpressionAttributeValues=values,
            ReturnValues="UPDATED_NEW",
        )
        return {name: int(value["N"]) for name, value in response.get("Attributes", {}).items() if "N" in value and name != "exp"}

    def query_counters(self, pk: str, sk_from: str, sk_to: str) -> list[tuple[str, dict[str, int]]]:
        rows: list[tuple[str, dict[str, int]]] = []
        arguments = {
            "TableName": self._table,
            "KeyConditionExpression": "pk = :pk AND sk BETWEEN :from AND :to",
            "ExpressionAttributeValues": {":pk": {"S": pk}, ":from": {"S": sk_from}, ":to": {"S": sk_to}},
        }
        while True:
            page = self._client.query(**arguments)
            for item in page.get("Items", []):
                rows.append((item["sk"]["S"], {name: int(value["N"]) for name, value in item.items() if "N" in value and name != "exp"}))
            if "LastEvaluatedKey" not in page:
                return rows
            arguments["ExclusiveStartKey"] = page["LastEvaluatedKey"]
