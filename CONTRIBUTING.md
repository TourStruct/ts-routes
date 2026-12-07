# Contributing

How the code is organised, where each concern lives, and how to make each kind of change without
breaking something elsewhere. For what the system does and why, read [How it works](docs/architecture.md)
first. Every other document is listed in the [documentation map](docs/README.md).

## Set up and check

```bash
scripts/setup.sh      # once: Python environment and packages
scripts/verify.sh     # the check before a change is done; must end with VERIFY PASSED
```

`scripts/verify.sh` regenerates the API reference and `api/openapi.json` from the code, keeping them only
when the API really changed, and runs every test. It needs no AWS account and no Docker; it builds the
small Andorra region (`ad`, about 10 seconds) the first time.

## Rules that hold everywhere

1. **Serverless only.** API Gateway, Lambda, DynamoDB, Parameter Store and ECR. Nothing that costs money
   while idle: no ECS, EC2, Fargate, NAT gateway or database server. `tests/test_infra.py` fails if one appears.
2. **OpenStreetMap and Valhalla only.** No paid routing, geocoding, price or traffic service. A value the
   data does not have is `null` with a reason code, never a guess.
3. **Every task is one script.** Each `scripts/*.sh` is listed in `run.sh`, documented in
   [docs/scripts.md](docs/scripts.md) and shown in the README. `tests/test_scripts.py` checks all three.
4. **The API contract is generated.** `src/tsroutes/models.py` and the `ROUTES` table in
   `src/tsroutes/api.py` are the source. `docs/api-reference.md` and `api/openapi.json` are rewritten
   only by `scripts/gen_docs.sh`.
5. **Secrets and map data never reach Git.** `.tsroutes/` (signing secrets, remembered options, the
   optional account pin), `data/` and `.env*` are ignored, and `tests/test_repo.py` proves it.
6. **Every AWS resource name starts with the prefix** (`slug` in `config/project.json`).
7. **Docs describe the system as it is today.** Git history is the changelog.

## Code style

- Plain, explicit Python 3.12+ that a graduate can follow: small single-purpose modules, no clever abstractions.
- `from __future__ import annotations` and type hints. Request models are pydantic v2, in `models.py`.
- Errors leave the API only as `ApiError` codes from `src/tsroutes/errors.py`.
- Shell scripts run on macOS `/bin/bash` 3.2 (no associative arrays, no `${var,,}`) and use the helpers
  in `scripts/_common.sh`.
- No new warnings. Tests never call real AWS: use `moto` or the command stand-ins in `tests/test_scripts.py`.

## Where the code lives

### One request

```
API Gateway ──▶ platform/front.py  key id, usage metering, forwards        (public side only)
                   └─▶ router.py   picks the region: handle prefix, then bbox, else every region
                         └─▶ lambda_handler.py   the region function ("the engine")
                               └─▶ api.py        ROUTES table, validation, envelope, ?view=compact, 1-minute answer cache
                                     └─▶ service.py App.<operation>()   one method per endpoint
                                           ├─▶ engine.py     Valhalla in the same process, memory-mapped tiles
                                           ├─▶ decision.py   costs, hard constraints, ranking
                                           ├─▶ places.py     SQLite place index
                                           ├─▶ store.py      route records: DynamoDB, or memory locally
                                           └─▶ transit.py, weather.py   optional outside providers, through http.py
```

A backend that [uses the engine directly](docs/use-the-engine.md) enters at `lambda_handler.py`.

### The routing API: `src/tsroutes/`

| File | Owns |
|---|---|
| `api.py` | `ROUTES`: method, path, operation, request model, summary. It drives dispatch and the OpenAPI file. Also the answer envelope, `compact()` and the attribution. |
| `models.py` | Every request model: the single source of validation and of `api/openapi.json`. |
| `service.py` | `App`, with one public method per operation in `ROUTES`. It takes a validated dict and returns the body without the envelope. |
| `errors.py` | `ApiError` and the catalogue of error codes, with their HTTP status and hint. |
| `engine.py` | The Valhalla adapter: engine requests, costing options, surface profiles. |
| `decision.py` | Cost estimates from the region's tariffs, constraint checks, ranking by generalized minutes. |
| `places.py`, `places_build.py` | The place index: built from the map file, then searched at run time. |
| `handles.py` | Signed location and route handles; the region is in the prefix. |
| `store.py` | Route records under 1 KB, expiring after 24 hours. |
| `router.py` | Choosing the region, and merging the answers of several regions. |
| `lambda_handler.py` | The region function's entry point; adds the `x-tsroutes-metrics` header. |
| `config.py`, `geo.py`, `http.py` | Settings, geometry helpers (metres, WGS84), body decoding and outside HTTP calls. |
| `transit.py`, `weather.py` | Optional MOTIS public transport and Open-Meteo weather. |
| `timetable.py` | Indicative public transport from `config/transit/<region>.json` (a walk or drive to a station, one scheduled ride or two with one change, a walk or drive out). Used only when no MOTIS server is set. Sri Lanka, China, Japan, Malaysia and Thailand ship one; a file may set `max_access_m` (default 15 km) for how far a station may be. Besides `services` (one ride between two stations) a file may hold `lines` (a train calling at `stops` in order, with cumulative `minutes` and a frequency, or with `trips` giving each train's time at each stop) and `interchanges` (two station entries a short walk apart, with `walk_min`). Stations are tried nearest-first overall and per line; a one-change trip that rides past the end and back, comes back through the start, or whose second ride passes a stop clearly nearer the start than where it was boarded, is refused. |

### The public side: `src/tsroutes/platform/`

| File | Owns |
|---|---|
| `front.py` | The public function: key id, forwarding, one usage record per request. |
| `admin.py`, `console.html` | The admin console and its JSON API. |
| `auth.py` | Console sign-in: a salted hash in Parameter Store, tokens, lockout. |
| `clients.py`, `keys.py` | Clients and API Gateway keys, including replacing a key with a grace period. |
| `table.py`, `pricing.py`, `project.py` | Usage counters, estimated cost per client, and `config/project.json`. |

### Deployment: `infra/` and `scripts/`

| File | Owns |
|---|---|
| `infra/stacks.py` | `RegionStack` (one region function, its table, keep-warm) and `PlatformStack` (the public side). The keep-warm ping also preloads the tile archive (`Engine.preload` in `src/tsroutes/engine.py`). |
| `infra/app.py` | The CDK app. The scripts run it with `-c region=<id>` or `-c platform=<ids>`. |
| `infra/staging.py`, `infra/Dockerfile` | The files and image of a region function. |
| `scripts/*.sh` | One script per task; `scripts/_common.sh` holds the shared helpers. |
| `scripts/build_region.py`, `new_region.py`, `gen_*.py` | The Python tools behind the scripts. |
| `config/project.json`, `config/regions/*.json` | The project's name, prefix, plans and prices; each region's map file and tariffs. |

## How to make each kind of change

Finish every change with `scripts/verify.sh`.

### An endpoint or a request field

1. Change or add the model in `models.py`. Its field descriptions become the API reference text.
2. For a new endpoint, add a row to `ROUTES` in `api.py` and a method of the same name on `App` in
   `service.py`. For a new error, add it to `errors.py`.
3. If the change affects which region answers, such as a new handle or location field, update `router.py`
   and `tests/test_lambda_router.py`.
4. Add unit tests, and one end-to-end test in `tests/test_api_integration.py` on the Andorra region.
5. Run `scripts/gen_docs.sh`, or `scripts/verify.sh`, and commit the regenerated `docs/api-reference.md`
   and `api/openapi.json` with the code. Add example requests in `scripts/gen_api_reference.py`.
6. Update [How it works](docs/architecture.md) where it describes the behaviour, and
   [Use the engine](docs/use-the-engine.md) if callers of the engine are affected.

### A script

1. Start it with `source "$(dirname "$0")/_common.sh"`. Begin the header comment with
   `<name>.sh: <one-line summary>`, include a `Parameters:` block, and call `want_help "$@"`.
2. Make it executable, run it on `/bin/bash` 3.2, and handle every option its header lists.
3. List it in `run.sh`, give it a section in [docs/scripts.md](docs/scripts.md) whose parameter table
   lists exactly its options, and add a row to the README table under "Every task is one script".
4. Test it in `tests/test_scripts.py` with the stand-ins for `aws`, `cdk` and `docker`.

### The AWS resources

1. Change `infra/stacks.py` (or `staging.py`, the `Dockerfile`), and assert the change in `tests/test_infra.py`.
   The tests synthesize the stacks without AWS.
2. Keep rules 1 and 6: no servers, everything prefixed.
3. A new resource goes in [the deploy guide](docs/deploy-aws.md#what-gets-created-in-your-account), and
   in [the costs](docs/architecture.md#11-what-it-costs) if it costs money.

### Project settings, prices or a new country

- A new country is created with `scripts/new_region.sh`, never by copying a file.
- Tariffs go in `config/regions/<id>.json`; plans and prices in `config/project.json`.
- Changing `slug` after a deploy creates a second copy of every resource.

## Tests

| File | Covers |
|---|---|
| `tests/test_api_integration.py` | Every endpoint end to end, with the real engine on Andorra |
| `tests/test_decision.py`, `test_providers.py`, `test_timetable.py`, `test_handles_store.py` | Ranking and costs, transit and weather, the indicative timetable, handles and storage |
| `tests/test_lambda_router.py` | The region function's events and the front door's region choice |
| `tests/test_platform.py` | Keys, clients, usage, cost and the console, against simulated AWS |
| `tests/test_infra.py` | The synthesized stacks: no servers, prefixes, permissions |
| `tests/test_scripts.py` | Every script, run on bash 3.2 with stand-ins for the AWS tools |
| `tests/test_repo.py` | What Git would commit: never secrets or map data |
| `tests/test_docs.py` | Every link and heading anchor in the public documents, and that the documentation map lists every document |

`tests/conftest.py` holds the fixtures and a fixed clock. Tests for a region that is not built are skipped.

## Reporting problems

Reports from real deployments are especially welcome. That part could not be tested by the author
([How it works §15](docs/architecture.md#15-what-was-checked-and-what-was-not)). Open an issue at
[github.com/TourStruct/ts-routes/issues](https://github.com/TourStruct/ts-routes/issues).
