# Documentation map

Every document in this project, who it is for, and the question it answers. Start with the row that
matches what you want to do. Each document explains one thing; the others link to it instead of
repeating it.

## By what you want to do

| I want to | Read | Then |
|---|---|---|
| Understand what this is in five minutes | [README](../README.md): the intro and "Two ways to use it" | [Visual guide](visual-guide.md) |
| Run the whole thing (public API, keys, console) in my AWS account | [Deploy guide](deploy-aws.md) | [The scripts](scripts.md) |
| Use only the routing engine from my own backend | [Use the engine from your own backend](use-the-engine.md) | [API reference](api-reference.md) |
| Call the public API from an app | [API reference](api-reference.md) | `api/openapi.json` |
| Manage clients, keys and see costs | [Admin console](admin-console.md) | |
| Find the script for a task, or one of its options | [The scripts](scripts.md) | `./run.sh` lists them all |
| Understand the design and why it is built this way | [How it works](architecture.md) | [Visual guide](visual-guide.md) |
| Change the code, add an endpoint or a script | [Contributing](../CONTRIBUTING.md) | [How it works](architecture.md) |
| Know the limits before relying on it | [How it works §13](architecture.md#13-limits-you-should-know), [§15](architecture.md#15-what-was-checked-and-what-was-not) | |
| Fix a failed deploy | [Deploy guide, "When something goes wrong"](deploy-aws.md#when-something-goes-wrong) | `scripts/logs.sh` |

## Every document

| Document | For | What it holds | Kept up to date by |
|---|---|---|---|
| [README](../README.md) | everyone | What it is, the two ways to use it, quick start, every script in one table | hand |
| [docs/visual-guide.md](visual-guide.md) | everyone | The whole system in diagrams: requests, deploys, keys, costs | hand |
| [docs/architecture.md](architecture.md) | developers, operators | The parts, one request step by step, storage, handles, ranking, regions, costs, design choices, limits | hand |
| [docs/deploy-aws.md](deploy-aws.md) | operators | Deploying to AWS step by step, what gets created, fixing problems | hand |
| [docs/scripts.md](scripts.md) | operators | Every script, every parameter, the pipelines, remembered options | hand; `tests/test_scripts.py` checks that every script and option is listed |
| [docs/admin-console.md](admin-console.md) | operators | The console pages, cost per client, how it is protected | hand |
| [docs/use-the-engine.md](use-the-engine.md) | backend developers | Calling the region functions directly: contract, checklist, IAM, code samples, errors, limits | hand; its samples were run against the engine |
| [docs/api-reference.md](api-reference.md) | API callers | Every endpoint with real requests and answers | **generated** by `scripts/gen_docs.sh`; never edit by hand |
| `api/openapi.json` | API callers, code generators | The machine-readable contract | **generated** by `scripts/gen_docs.sh` |
| [CONTRIBUTING.md](../CONTRIBUTING.md) | contributors | Where the code for each concern lives, how to make each kind of change, the check before a change is done | hand |

## Words used in these documents

| Word | Meaning |
|---|---|
| **Region** | One country or area with its own map data, such as `ie` or `lk`. Its settings are `config/regions/<id>.json`. |
| **Region function**, or **the engine** | The private Lambda function of one region, `<prefix>-<region-id>`. It holds Valhalla, the road network and the place index, and answers every `/v1/` endpoint for that region. |
| **Public side**, or **platform** | What `scripts/deploy_platform.sh` adds in front of the region functions: API Gateway, client API keys, the front door, the admin console and usage metering. Optional. |
| **Front door** | The public side's function that picks the region for each request and counts usage per key. |
| **Prefix** (`slug`) | The start of every AWS resource name, `tsroutes` by default, set in `config/project.json`. |
| **Handle** | A signed, opaque name for a place (`loc_<region>_…`) or a route (`rt_<region>_…`). It carries its region and cannot be made up. |
| **Signing secret** | The per-region key that signs handles. It is kept in `.tsroutes/handle-secret-<id>` on the computer you deploy from. |
| **Data version** | An id of the map data a region was built from. Rebuilding the map changes it, and older route handles answer `ROUTE_EXPIRED`. |
| **Keep-warm ping** | A call every 5 minutes that keeps one copy of each function loaded, so most requests avoid a cold start. |
| **polyline6** | The format of route lines: an encoded polyline with 6 decimal places. |
