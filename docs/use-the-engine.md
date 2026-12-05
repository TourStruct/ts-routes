# Use the engine from your own backend

You can deploy only the routing engine and call it from your own backend, with no public API in front of
it. Use this when you already have an API, sign-in and users of your own, and only need routes, travel
times, place search or a travel-time matrix for some countries.

```
your app ──▶ your API (your sign-in) ──▶ your handler ──(AWS Lambda invoke, IAM)──▶ tsroutes-<region-id>
                                                                                   one private function per country
```

You skip the public API, the client API keys, the admin console and usage metering
(`scripts/deploy_platform.sh`). You can add them later without changing anything described here.

## The contract at a glance

| | |
|---|---|
| What you call | One AWS Lambda function per region, named `<prefix>-<region-id>` (default prefix `tsroutes`) |
| How | Synchronous invoke (`RequestResponse`) from the same AWS account and Region |
| Permission | `lambda:InvokeFunction` on each exact function ARN |
| Request | An API Gateway HTTP API event (payload 2.0): `rawPath`, `requestContext.http.method`, optional `queryStringParameters`, `body` as a JSON **string** |
| Response | `{statusCode, headers, body}`, where `body` is a JSON string: `{"ok": true, ...}` or `{"ok": false, "error": {"code", ...}}` |
| Endpoints and fields | [API reference](api-reference.md), `api/openapi.json`; the same paths as the public API, such as `POST /v1/routes` |
| Line to draw | `POST /v1/routes` with `"include": ["geometry"]`; encoded polyline, precision 6, WGS84 |
| Time limit | 29 s per call; give the SDK about 12 s |
| Must show | `meta.attribution` (OpenStreetMap, ODbL) |
| Develop without AWS | `scripts/run_local.sh <region-id> --no-keys` serves the same endpoints over HTTP on port 8080 |

## Integration checklist

Each step is done when its check passes.

1. **The engine is deployed.** `scripts/invoke.sh <region-id>` prints `Status 200` and the region's `bbox`.
2. **Your backend may call it.** Its role allows `lambda:InvokeFunction` on the exact ARNs, with no wildcard (section 2).
3. **Your handler picks the function** from a country map, a box or a handle prefix (section 3). An unknown
   country gets your own "no answer" response, not an invoke.
4. **Your handler sends the event and reads the answer** as in sections 4 and 5. Test it against recorded
   answers: run `scripts/run_local.sh <region-id> --no-keys`, save the JSON that `POST /v1/routes` returns,
   and replay it in your unit tests instead of calling AWS.
5. **Every failure is handled:** an `error.code`, `FunctionError`, a timeout, throttling and
   `ResourceNotFoundException`. Each one gives your client a defined answer.
6. **The client draws the line** by decoding the polyline with precision **6**, and shows `meta.attribution`.
7. **It works end to end** against the deployed function from your own staging setup, for one route per
   country you serve.

## 1. Deploy the engine

Follow the [deploy guide](deploy-aws.md) up to Step 8, "Deploy the region", and stop there. For each country:

```bash
scripts/new_region.sh lk --country "Sri Lanka" --timezone Asia/Colombo --currency LKR --no-elevation
scripts/build.sh lk
scripts/deploy.sh lk --aws-region ap-southeast-1
scripts/invoke.sh lk --aws-region ap-southeast-1
```

- **Run it in the same AWS account and Region as the backend that calls it.** Calls then stay inside AWS
  and need nothing more than an IAM permission.
- **Each country becomes one private function** named `<prefix>-<region-id>`, for example `tsroutes-lk`.
  The prefix is the `slug` in `config/project.json`. The function has no public address.
- **Check every deploy with `scripts/invoke.sh <region-id>`.** It calls the function the way your backend
  will. Every deploy goes live as soon as it finishes; there is no separate test stage.
- **Optional account pin:** write the account id to `.tsroutes/aws-account`, and every script refuses to
  run against any other account. See [the scripts](scripts.md#what-the-scripts-leave-on-your-computer).

## 2. Give your backend permission

Grant your handler's role `lambda:InvokeFunction` on the exact functions it may call:

```json
{
  "Effect": "Allow",
  "Action": "lambda:InvokeFunction",
  "Resource": [
    "arn:aws:lambda:ap-southeast-1:123456789012:function:tsroutes-lk",
    "arn:aws:lambda:ap-southeast-1:123456789012:function:tsroutes-cn"
  ]
}
```

Name each function. **Do not use a wildcard such as `tsroutes-*`.** If you deploy the public side later,
it creates `tsroutes-front` and `tsroutes-admin`, and a wildcard would let your backend call those too.

In the AWS CDK, build the ARNs from the names with `Stack.formatArn`. Don't import the engine's stack
outputs: the engine is deployed by its own scripts, so importing would tie your deploys to it.

## 3. Choose the function

There is no front door to choose the country for you, so your handler picks the function. Any of these works:

- **By country.** Keep a small map in your configuration, such as `{"LK": "tsroutes-lk", "CN": "tsroutes-cn"}`.
  This is the simplest when you already know the country, for example from a trip.
- **By position.** `GET /v1/coverage` returns each region's `bbox` as `[min_lon, min_lat, max_lon, max_lat]`.
  Read it once and cache it.
- **By handle.** Every handle the engine returns carries its region: `loc_lk_…`, `rt_lk_…`. Send a handle
  back to the function that issued it.

A point outside the function's region returns `OUT_OF_COVERAGE`. A route needs both ends in the same region.

## 4. Call it

Send a synchronous invoke (`RequestResponse`) with the same event API Gateway would send: an HTTP API event,
payload format 2.0. Only these fields are read:

| Field | Value |
|---|---|
| `rawPath` | The endpoint, such as `/v1/routes` |
| `requestContext.http.method` | `GET` or `POST` |
| `queryStringParameters` | For `GET`, for example `{"include": "geometry"}`, or `null` |
| `body` | For `POST`, the JSON request **as a string** |
| `requestContext.requestId` | Optional. Shown in the engine's logs and in `meta.request_id` |

**Node.js (AWS SDK v3)**

```js
import { LambdaClient, InvokeCommand } from "@aws-sdk/client-lambda";

const lambda = new LambdaClient({ requestHandler: { requestTimeout: 12_000 } });

export async function callEngine(functionName, method, path, body, query) {
  const event = {
    version: "2.0",
    rawPath: path,
    queryStringParameters: query ?? null,
    requestContext: { http: { method } },
    body: body ? JSON.stringify(body) : null,
    isBase64Encoded: false,
  };
  const result = await lambda.send(new InvokeCommand({
    FunctionName: functionName,
    Payload: new TextEncoder().encode(JSON.stringify(event)),
  }));
  if (result.FunctionError) throw new Error(`engine failed: ${result.FunctionError}`);
  const answer = JSON.parse(new TextDecoder().decode(result.Payload));
  return { status: answer.statusCode, body: JSON.parse(answer.body) };
}

// A car route with the line to draw, in one call:
const { status, body } = await callEngine("tsroutes-lk", "POST", "/v1/routes", {
  origin: { lat: 6.9271, lon: 79.8612 },
  destination: { lat: 7.2906, lon: 80.6337 },
  mode: "car",
  include: ["geometry"],
});
```

**Python (boto3)**

```python
import json

import boto3
from botocore.config import Config

lambda_client = boto3.client("lambda", config=Config(read_timeout=12, retries={"max_attempts": 1}))


def call_engine(function_name: str, method: str, path: str, body: dict | None = None, query: dict | None = None) -> tuple[int, dict]:
    event = {
        "version": "2.0",
        "rawPath": path,
        "queryStringParameters": query,
        "requestContext": {"http": {"method": method}},
        "body": json.dumps(body) if body is not None else None,
        "isBase64Encoded": False,
    }
    result = lambda_client.invoke(FunctionName=function_name, Payload=json.dumps(event).encode())
    if result.get("FunctionError"):
        raise RuntimeError(f"engine failed: {result['FunctionError']}")
    answer = json.loads(result["Payload"].read())
    return answer["statusCode"], json.loads(answer["body"])


status, body = call_engine("tsroutes-lk", "POST", "/v1/routes", {
    "origin": {"lat": 6.9271, "lon": 79.8612},
    "destination": {"lat": 7.2906, "lon": 80.6337},
    "mode": "car",
    "include": ["geometry"],
})
```

## 5. Read the answer

The function returns `{"statusCode": ..., "headers": {...}, "body": "<JSON string>"}`. Parse `body`.

- **Success** (`statusCode` 200): `{"ok": true, ..., "warnings": [], "meta": {...}}`. What is in `...`
  depends on the endpoint; see the [API reference](api-reference.md).
- **Failure**: `{"ok": false, "error": {"code", "message", "retryable", "hint", "details"}}`, where
  `statusCode` is the matching HTTP status. Branch on `error.code`, never on the message:

| `error.code` | Status | What your handler usually does |
|---|---|---|
| `INVALID_INPUT` | 400 | A bug in your request. `details.fields` names the problem. |
| `NO_ROUTE_FOUND`, `LOCATION_NOT_FOUND` | 404 | Normal: there is no answer. Show your own fallback. |
| `OUT_OF_COVERAGE`, `CROSS_REGION_NOT_SUPPORTED` | 422 | You called the wrong function for these points. |
| `MODE_NOT_AVAILABLE` | 422 | That mode or feature is off for this region, for example transit. |
| `ROUTE_EXPIRED` | 410 | The map was rebuilt since the route was issued. Ask for it again. |
| `UPSTREAM_UNAVAILABLE`, `UPSTREAM_TIMEOUT`, `INTERNAL_ERROR` | 5xx | Retry once (`retryable` is `true`). |

Also handle a failed invoke: `FunctionError` set, a timeout, throttling, or `ResourceNotFoundException`
when the region is not deployed. Treat these like a 5xx.

**Ignore the `x-tsroutes-metrics` header.** It tells the optional public side what the request used.

### A route and its line

`POST /v1/routes` with `"include": ["geometry"]` returns each route with its legs:

```json
{
  "ok": true,
  "routes": [{
    "route_id": "rt_lk_…",
    "mode_label": "car",
    "distance_m": 115420,
    "duration_s": 9480,
    "caveats": ["NO_LIVE_TRAFFIC"],
    "legs": [{"mode": "car", "distance_m": 115420, "duration_s": 9480,
              "geometry": {"format": "polyline6", "encoded": "…"}}]
  }],
  "meta": {"attribution": "Map data (c) OpenStreetMap contributors, ODbL", "…": "…"}
}
```

The line is an [encoded polyline](https://developers.google.com/maps/documentation/utilities/polylinealgorithm)
with **6** decimal places, not the usual 5. Most decoders take the precision as a parameter. Points are WGS84.
Add `"maneuvers"` to `include` for turn-by-turn steps.

## 6. Endpoints worth knowing

| Endpoint | Use |
|---|---|
| `POST /v1/routes` | One mode (`walk`, `bicycle`, `car`, `taxi`), with alternatives and the line to draw |
| `POST /v1/matrix` | Travel times and distances, up to 10 × 25 points |
| `POST /v1/locations/resolve` | Place name to location handles, or a point to its name |
| `POST /v1/places/nearby` | Places near a point or along a route |
| `POST /v1/journeys/plan` | Ranked, costed options across every mode |
| `GET /v1/coverage` | The region's box, modes and features |

Every endpoint, field and error is in the [API reference](api-reference.md) and in `api/openapi.json`,
which you can turn into client types.

## 7. Limits and costs

- **Time limit:** the function stops after 29 seconds. Give your SDK call a timeout of about 10 to 12
  seconds, and fall back instead of retrying more than once.
- **Cold starts:** the first call after a quiet spell loads the map data and is slower. A ping every 5
  minutes keeps one copy warm, and each ping also reads up to 20 seconds more of the region's tile
  archive into memory, so after enough pings even the longest route in that copy is fast. A new copy
  reads about 8 MB a second, so a large region (China, 3.8 GB) needs about 23 pings; until the archive
  is read, each ping sends the next one at once, so that takes about 8 minutes, not 2 hours. Extra
  copies for calls at the same moment start cold.
- **Concurrency is shared.** All Lambda functions in one AWS account share one concurrency limit. To give
  the engine guaranteed copies and cap it, deploy with `scripts/deploy.sh <id> --reserved-concurrency N`.
  It costs nothing, but AWS refuses it when it would leave fewer than 10 unreserved. An account at the
  starting limit of 10 must ask AWS for more in Service Quotas first.
- **Cost:** you pay per request and per second of work, plus a small DynamoDB write for each route.
  Nothing runs while idle except the keep-warm ping. See [what it costs](architecture.md#11-what-it-costs).
- **No live traffic:** car and taxi times are free-flow, flagged with `NO_LIVE_TRAFFIC`. Expect real
  times to be longer at busy hours.

## 8. Your responsibilities

- **Credit OpenStreetMap** wherever you show a route or place from the engine. The text is in
  `meta.attribution`. The ODbL licence of the map data requires it.
- **Keep `.tsroutes/` safe** on the computer you deploy from. It holds each region's signing secret.
  Deploying from a computer without it makes a new secret, and every route and location handle issued
  before stops working. A backend that never stores handles is not affected.
- **Update the maps now and then** with `scripts/update_map.sh <id>`. Route handles issued before a map
  update answer `ROUTE_EXPIRED`.

## 9. Add the public API later

Run `scripts/deploy_platform.sh <region-id> ...` when you want other people to use the engine with their
own API keys. It puts the public API, keys, quotas and admin console in front of the same functions. Your
backend keeps calling the functions directly, outside the public quotas and metering.
