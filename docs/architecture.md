# How it works

This page explains the design in plain language: what the parts are, why they were chosen, what they cost, and where the limits are.

If you only want to use the API, read the [README](../README.md) and the [API reference](./api-reference.md). To deploy, read the [deploy guide](./deploy-aws.md). To call the engine from your own backend, read [Use the engine](./use-the-engine.md). Every document is listed in the [documentation map](./README.md).

The same story in diagrams: [visual guide](./visual-guide.md).

Contents

1. [The problem and the idea](#1-the-problem-and-the-idea)
2. [The parts](#2-the-parts)
3. [What happens during one request](#3-what-happens-during-one-request)
4. [Does it really fit inside Lambda?](#4-does-it-really-fit-inside-lambda)
5. [What gets stored](#5-what-gets-stored), and [why the road network is not in DynamoDB](#why-the-road-network-is-not-in-dynamodb)
6. [Handles: short names for places and routes](#6-handles-short-names-for-places-and-routes)
7. [How options are ranked](#7-how-options-are-ranked)
8. [How preferences become engine settings](#8-how-preferences-become-engine-settings)
9. [More than one country](#9-more-than-one-country), and [clients, keys and cost per client](#clients-api-keys-and-cost-per-client)
10. [Optional extras: public transport and weather](#10-optional-extras-public-transport-and-weather)
11. [What it costs](#11-what-it-costs)
12. [Design choices and the alternatives](#12-design-choices-and-the-alternatives)
13. [Limits you should know](#13-limits-you-should-know)
14. [Connecting a chatbot later](#14-connecting-a-chatbot-later)
15. [What was checked and what was not](#15-what-was-checked-and-what-was-not)

---

## 1. The problem and the idea

**The problem.** To find a route you need a *routing engine*: a program that holds the whole road network and searches it. Engines such as Valhalla, OSRM and GraphHopper are normally run as servers that stay on all day. A server costs money every hour, even when nobody uses it. A small always-on setup for a few countries costs roughly 800 US dollars a month.

**AWS Lambda** is different. You upload a function, and AWS runs it only when a request arrives. You pay per request and per millisecond. When nothing happens, you pay nothing.

**The catch.** Lambda has limits. A function gets at most 10 GB of memory, its package can be at most 10 GB, and one request can run for at most 15 minutes. It also cannot keep a server running between requests.

**The idea.** Do not run the engine as a server. Load it as a *library* inside the function.

- Valhalla has official Python bindings. The function calls the engine directly, like any other Python code.
- Valhalla reads its road data from one file, `tiles.tar`, and only loads the parts a route touches. It does not need the whole country in memory.
- One country's data is small enough to pack into the function itself.

So the routing service is one Lambda function per region, with the engine and the map data inside it. Two more small functions sit in front: a front door that every request passes through, and an admin console.

**AWS services used:** API Gateway, Lambda, DynamoDB, Parameter Store for the console login, plus ECR as a storage shelf for the routing function's package. With your own domain, also Route 53 and Certificate Manager. **Not used:** ECS, EC2, Fargate, load balancers, database servers, private networks. An automated test fails if any of those ever appears in the deployment.

A word that causes confusion: the function is packaged as a *container image*. That is only a packaging format. Lambda accepts a zip file up to 250 MB or a container image up to 10 GB, and a country's map is bigger than 250 MB. The image runs on Lambda and is billed as Lambda. It has nothing to do with ECS.

## 2. The parts

```
 Client app or chatbot                         You, the admin
        │  HTTPS + the client's API key              │  HTTPS + console login
        ▼                                            ▼
 Amazon API Gateway   routes.tourstruct.net
   /v1/...   needs a valid key                 /admin
        │                                            │
        ▼                                            ▼
 Front-door function  "tsroutes-front"         Admin function  "tsroutes-admin"
        │                                            │
        ▼                                            ▼
 Region function  "tsroutes-<region>"          Platform table (DynamoDB)
   ├─ API code                                 Parameter Store (console login)
   ├─ Decision code   (prices and ranking)     API Gateway keys and plans
   ├─ Valhalla engine
   ├─ tiles.tar       (road network)
   └─ places.sqlite   (place names)
        │
        ▼
 Route table (DynamoDB)
```

| Part | What it does | Why it is there |
|---|---|---|
| **API Gateway** | The public address. Checks each client's API key and enforces its plan: a daily quota and a rate limit. | Unknown or retired keys are turned away before any function runs, so they cost nothing. Charges per request only. |
| **Front-door function** | Receives every request, finds the right region, forwards the request, and records what it used against the client's key. | One address for all regions, and the usage figures behind the cost reports. |
| **Region function** | Answers the routing question. One per region. Not reachable from the internet. | No server to run. Charges only while working. |
| **Admin function** | Serves the admin console: clients, keys, usage and cost. | Lets you manage access without touching the AWS console. |
| **Platform table** | Clients, and one usage record per key per day. | The data behind the console. |
| **Parameter Store** | Holds the console login, encrypted. | A free, managed place for a secret. |
| **Valhalla** | Finds routes. Works out every distance and travel time. | A proven open-source engine that can change its behaviour per request (avoid tolls, slower walking, and so on). |
| **`tiles.tar`** | The road network of one region, built from OpenStreetMap. | Valhalla's own data format. |
| **`places.sqlite`** | A small database of place names, addresses and points of interest. | Lets the function search for places without a separate geocoding server. |
| **Decision code** | Prices routes and ranks them. Plain arithmetic on what the engine returned. | Keeps "which option is best" out of the hands of the caller. |
| **Route table (DynamoDB)** | Remembers each route handle for 24 hours. | A database with no server. Charges per read and write only. |
| **Your computer** | Builds `tiles.tar` and `places.sqlite` from an OpenStreetMap file. | Building needs a lot of memory for a few minutes. Doing it locally is free. |

**Who does what.** This split is the most important rule in the design.

| | Does | Never does |
|---|---|---|
| The caller (app or chatbot) | Asks questions, shows answers | Calculate a route, a distance, a time or a price |
| The API code | Checks input, calls the engine, shapes the answer | Search the road network |
| Valhalla | All route finding | Know anything about users or money |
| The decision code | All sums, prices and ranking | Guess a missing number |

## 3. What happens during one request

Take "plan a journey from A to B":

1. The client's app sends `POST /v1/journeys/plan` with two places, its API key and, if it wants, preferences.
2. API Gateway checks the key, the client's daily quota and its rate limit. A bad key stops here.
3. The front door reads which key was used, works out the region from the request, and calls that region's function.
4. The region function checks the request. A mistake gets a clear error that names the wrong field.
5. It turns each place into coordinates. A `location_id` is checked for a valid signature.
6. For each travel mode it asks Valhalla for a route, using engine settings that match the preferences.
7. It drops options that make no sense, such as a two-hour walk, and says so in the answer.
8. The decision code prices each option and ranks them.
9. Each route is saved in the route table under a `route_id`.
10. The answer goes back to the front door, together with a note of what the request used: engine time, database writes, whether it came from memory.
11. The front door adds that to the key's usage for the day and passes the answer to the client.

If the same question is asked again within the same minute, the region function answers from memory and skips steps 5 to 9.

On a laptop, steps 3 to 11 take about 25 milliseconds for a short trip in a small country.

## 4. Does it really fit inside Lambda?

This was measured, not assumed. The routing engine was run on real data on a laptop (Apple M3, 16 GB).

| Region | OpenStreetMap file | `tiles.tar` | `places.sqlite` | Build time | Memory while routing |
|---|---|---|---|---|---|
| Andorra | 3.5 MB | 3.2 MB | 0.9 MB | 7 s | 81 MB |
| Ireland and Northern Ireland | 418 MB | 579 MB | 142 MB | 3.5 min | 640 MB at most |

Speed on the Ireland data, same laptop:

| Request | Time |
|---|---|
| Starting the engine | 3 ms |
| City trip (60 random trips in Dublin) | 10 ms typical, 16 ms for the slowest 5% |
| Dublin to Cork by car, 256 km | 30 ms |
| Derry to Cork by car, 446 km | 58 ms |
| Dublin to Galway by bicycle, 225 km | 219 ms |
| Travel times from 1 point to 25 points, walking | 72 ms |

Now compare with the Lambda limits:

| Lambda limit | Value | What this design needs for Ireland | Fits? |
|---|---|---|---|
| Package size (container image) | 10 GB | About 0.7 GB of data, plus about 0.1 GB of libraries, plus the base image | Yes |
| Memory | 10 GB at most | Under 1 GB; the default setting is 2 GB | Yes |
| Time per request | 15 minutes (29 seconds through API Gateway) | Well under 1 second | Yes |
| Answer size | 6 MB | A long route with every step is about 0.1 MB | Yes |

**How large can a region be?** The data is about 1.7 times the size of the OpenStreetMap file. A 5 GB file is therefore near the 10 GB limit. Most countries are far smaller. Very large ones must be split into several regions.

**What is still unknown.** These numbers come from a laptop. Lambda processors are slower, and the first request after a quiet period (a *cold start*) has to load the function first. Expect warm requests in the tens to low hundreds of milliseconds, and a cold start of perhaps one to a few seconds. After deploying, measure it with `scripts/smoke_test.py`.

**What does not fit, and what was done about it.**

| Thing | Why it does not fit | What this project does instead |
|---|---|---|
| A public-transport timetable engine (OpenTripPlanner, MOTIS) | A long-running server that needs minutes to load | Forwards to a server you choose. Off by default. |
| A full geocoding server (Nominatim, Photon) | Large databases and their own servers | A small place index in SQLite, built from the same OpenStreetMap file |
| A PostGIS database for points of interest | A database server | The same SQLite file, with a spatial index |
| Elevation files | Tens of GB for a large country | Heights are baked into the road data at build time |
| Building the road data | Needs gigabytes of memory for minutes | Done on your computer |

## 5. What gets stored

Two kinds of small records: routes (below), and clients with their usage ([further down](#clients-api-keys-and-cost-per-client)). Each route is saved as one small record:

- the summary (distance, time, flags such as "uses a toll road")
- the exact request that was sent to the engine

It does **not** store the route's line or the turn-by-turn steps. When you ask for those, the function runs the saved request through the engine again. The engine always gives the same answer for the same map data, and it takes a few milliseconds.

Why do it this way? DynamoDB charges by the size of what you write. A full route is tens of kilobytes. The small record is under one kilobyte, the smallest unit DynamoDB charges for. Recomputing is cheaper than storing.

Records delete themselves after 24 hours. If you rebuild the map data, old routes answer `ROUTE_EXPIRED`, because the same request might now give a different route.

Public-transport routes are the exception. They come from an outside server and cannot be recomputed, so they are stored in full.

## Why the road network is not in DynamoDB

It is a natural idea: DynamoDB has no server and charges per read, so why not keep the road network there and make the function tiny? The numbers say no.

**Finding a route means reading a lot of road segments.** The engine does not know the answer in advance. It spreads out from the start, one junction at a time, until it reaches the destination. This was measured on the Ireland data, using the engine's own report of what it examined:

| Trip | Road segments examined |
|---|---|
| 5.7 km walk across Dublin | about 28,000 |
| 14 km drive, Dublin to Dún Laoghaire | about 68,000 |
| 256 km drive, Dublin to Cork | about 156,000 |

(The report can count a segment more than once, so treat these as the right order of magnitude.)

**Now put each segment in DynamoDB and read it when needed.**

| | Road network as a file in the function (this project) | Road network in DynamoDB |
|---|---|---|
| Cost of reading the network for one city trip | 0. Reading a local file is free. | About 28,000 reads, roughly $0.002 |
| Cost of the whole request | About $0.000008 | About $0.002, which is 250 times more. A long drive is over 1,000 times more. |
| Time for a city trip | About 10 ms | Seconds. Reads can be grouped 100 at a time, but each group depends on the one before, so 28,000 segments still need about 280 trips to the database, one after another. |
| Time for a long drive | About 30 to 60 ms | Around 15 seconds or more |
| Storage per GB per month | About $0.10 | About $0.25, and each item carries extra overhead |
| Cost of loading a new map | 0 | Millions of writes each time the map is rebuilt |
| Engine | Valhalla, used by many companies | No existing engine reads its network from DynamoDB. One would have to be written from scratch. |

Storing bigger pieces does not rescue it. DynamoDB items are limited to 400 KB, a piece that size costs 50 to 100 read units each time it is fetched, and Valhalla still could not use it.

**The file is already the lightweight option.** The engine maps the file into memory and only touches the parts a route passes through. On the Ireland data, memory use stayed under 650 MB even though the file is 579 MB and many long routes were run. Nothing is charged for reading it.

**DynamoDB is used where it fits:** one small record per route, read once or twice. That is exactly the kind of work it is cheap at.

If you want the data smaller still, build a smaller area (one state or one city instead of a country) or set `"elevation": false` in the region file.

## 6. Handles: short names for places and routes

**`location_id`**, for example `loc_ad_akejqpaac44iq7aahfsfu`.

- `ad` is the region.
- The rest holds the coordinates and a short signature made with a secret only your deployment knows.
- Nothing is stored. The function can read the coordinates straight out of the handle.
- A handle that was made up fails the signature check and is rejected with `UNKNOWN_HANDLE`.

This matters for chatbots. A language model that "remembers" roughly where a place is would produce a route to the wrong spot that looks perfectly reasonable. With handles, the only way to get a place is to ask the API for it.

Ordinary apps that already have coordinates can send `{"lat": ..., "lon": ...}` instead.

**`route_id`**, for example `rt_ad_yzi5p6b7p6ozjls2wb65`. It is made from the request and the map data version. Ask the same question twice and you get the same handle.

## 7. How options are ranked

Options are compared with one number: **generalized minutes**. It is travel time plus penalties for the things people dislike. Lower is better. Transport planners have used this method for decades.

```
generalized minutes =
      minutes in a vehicle  × 1.0
    + minutes walking       × 2.0
    + minutes cycling       × 1.5
    + minutes waiting       × 1.5
    + number of transfers   × 8
    + cost ÷ what a minute is worth to the traveller
    + minutes outdoors in rain × 1.0        (only with a weather provider)
```

A worked example from the tests. Three ways to make one trip, with an hour valued at 30 in local currency (so a minute is worth 0.50):

| Option | Calculation | Score |
|---|---|---|
| Car, 21 min, fuel 1.26 | 21 + 1.26 ÷ 0.50 | **23.5** |
| Bicycle, 35 min | 35 × 1.5 | **52.5** |
| Bus and train, 23 min riding, 8 min walking, 4 min waiting, 1 change | 23 + 8 × 2 + 4 × 1.5 + 8 | **53.0** |

**Soft preferences change the weights.** They shift the order; they do not force a winner.

| Preference | What changes |
|---|---|
| `fastest` | All weights become 1, transfers cost nothing, money is ignored |
| `cheapest` | A minute is treated as worth 30% of normal, so money counts more |
| `least_walking` | Walking weight becomes 5 |
| `fewest_transfers` | Each transfer costs 20 minutes |
| `public_transport_preferred` | Car and taxi minutes count 1.5 times |
| `cycling_preferred` | Cycling weight becomes 0.8 |
| `with_children`, `heavy_luggage` | Walking and transfers count for more |

**Hard rules remove options.** `avoid`, `limits` and `exclude_modes` are not weights. An option that breaks one is taken out and listed with the rule it broke.

**Honesty rules.**

- `CHEAPEST` is only stated when it can be proven. If one option's price is unknown, nobody is called cheapest, unless an option is free.
- If the region has no `value_of_time_per_hour`, money is left out of the score and the answer says so.
- If a rule cannot be checked from the data, it is reported as `unverified`, not as passed.

## 8. How preferences become engine settings

Preferences are translated by a fixed table in the code (`options_from_preferences` in `src/tsroutes/service.py` and `build_costing` in `src/tsroutes/engine.py`). After the engine answers, the result is checked again. A preference is never trusted to the engine alone.

| What the traveller wants | Setting given to Valhalla | Check on the result | What cannot be done |
|---|---|---|---|
| Avoid tolls | `exclude_tolls` | `has_toll` must be false | If no toll-free route exists, the answer says so |
| Avoid ferries | `exclude_ferries`, `use_ferry: 0` | `has_ferry` must be false | |
| Avoid motorways | `exclude_highways` | `has_motorway` must be false | |
| Avoid unpaved roads | `exclude_unpaved` (car), `avoid_bad_surfaces` (bicycle) | Surface of every road segment | For walking, only the check applies |
| Avoid stairs | Highest `step_penalty` | Every segment is checked for stairs | A strong preference plus a check, not a guarantee |
| Wheelchair | Pedestrian type `wheelchair`, highest `step_penalty` | Stairs check | Kerbs, slopes and surfaces are often unmapped. Reported as best effort. |
| Slow or fast walker | `walking_speed` 3.6, 5.1 or 6.2 km/h | | |
| Bicycle type | `bicycle_type` | | |
| Hills | `use_hills` 0.1, 0.5 or 0.9 | | |
| Scenic | Prefer minor roads and paths (`use_highways`, `use_roads`, `use_tracks`) | | No scenery data exists. This is a stand-in and is labelled `SCENIC_IS_PROXY`. |
| Electric car | Normal car route | Removed if longer than 80% of the stated range | No charging stops are planned |
| Cheapest, fastest, least walking, ... | None. The engine always finds the quickest path for a mode. | | These change the ranking between modes, not the route |

## 9. More than one country

Each region is its **own Lambda function with its own data**: `tsroutes-ie` for Ireland, `tsroutes-ad` for Andorra, and so on.

- A busy country cannot slow down another one.
- Each function stays small.
- You can rebuild and redeploy one country without touching the others.
- Region functions are private. Only the front door, or a backend you give permission to, may call them.

All regions share **one address**. The front-door function gives every request to the right region:

```
 App ──► API Gateway ──► front door ──► tsroutes-ie
                                   └──► tsroutes-ad
```

The front door works out the region by itself, so the caller never chooses one:

- Handles carry their region (`loc_ie_...`, `rt_ad_...`).
- Coordinates are matched against each region's bounding box.
- A place search with no hint is sent to every region, and the results are merged. If a region fails to answer, the others' results are still returned with a `REGIONS_UNAVAILABLE` warning naming the missing regions, and `meta.region` lists only the regions that answered.

Why not make the caller pick, with addresses like `/ie/v1/routes`? Because the caller would sometimes pick wrong, and every new country would change every app. The server knows the answer for certain.

The front door costs one extra function call per request (about a dollar per million requests). In return there is one address, one set of client keys, and one place where usage is counted.

**Engine only, without the public side.** The region functions do not need the front door. A backend in the same AWS account can call them directly, with an AWS Lambda invoke and an IAM permission on each function. It then does the front door's job itself: it picks the function (by country, by bounding box from `GET /v1/coverage`, or by the region in a handle), and it uses its own sign-in instead of API keys. Requests made this way are not counted in the admin console. Deploy with `scripts/deploy.sh <id>` alone and check with `scripts/invoke.sh <id>`. The contract, code samples and limits are in [Use the engine from your own backend](./use-the-engine.md). The public side can be added later without changing that backend.

**Adding, removing and updating countries** are each one script, and none of them changes the address or the client keys:

| Task | Script | What happens |
|---|---|---|
| Add a country | `scripts/new_region.sh`, then `scripts/add_region.sh` | A settings file is written; the region is built and deployed; the public side is deployed again so the front door knows the new outline |
| Remove a country | `scripts/remove_region.sh` | The public side is deployed without it, then its function is deleted |
| Fresh maps and current code | `scripts/update_all.sh` | Every deployed region is rebuilt from the newest map and deployed again, then the public side |

The scripts remember the options each region and the public side were deployed with, so an update never switches something off. The details are in [scripts.md](./scripts.md#pipeline-2-add-a-new-country).

**Trips across a border.** A route cannot cross from one region's data into another's. If two countries need cross-border trips, build them as one region from a combined OpenStreetMap file (Geofabrik publishes combined files, such as Ireland with Northern Ireland). Otherwise the answer is `CROSS_REGION_NOT_SUPPORTED`.

## Clients, API keys and cost per client

How to use the console is described in [admin-console.md](./admin-console.md). This is how it works underneath.

**Keys are real API Gateway keys.** When you create a client in the console, the admin function asks API Gateway for a new key and attaches it to the usage plan of the client's plan (`tsroutes-starter`, `tsroutes-standard` or `tsroutes-pro`). From then on API Gateway does the checking itself:

| Check | Done by | Costs you |
|---|---|---|
| Is the key known and switched on? | API Gateway | Nothing when it fails |
| Is the client under its daily quota? | API Gateway | Nothing when it fails |
| Is the client under its rate limit? | API Gateway | Nothing when it fails |

**Replacing a key** creates a second key for the same client. The old key is deleted at once, or marked `retiring` with a date. An hourly job deletes retiring keys whose date has passed.

**Only the last four characters of a key are stored**, so a key can be recognised but not recovered.

**Counting usage.** API Gateway tells the front door which key was used. After each request the front door adds a few numbers to that key's record for the day: one request, how long the functions ran and with how much memory, how many database records were written, whether the answer came from memory. That is one small database write per request.

**Working out cost.** The console adds up the records of a client's keys and multiplies by the AWS prices in `config/project.json`. It is an estimate, not your bill: it ignores the free tier and leaves out costs that belong to no single client.

**The console login** is one record in Parameter Store, encrypted: a username, a salted hash of the password, and a secret for signing sessions. You create it with `scripts/create_login.sh` before the first deploy, and the admin function is the only thing allowed to read it. Because only a hash is stored, the password cannot be read back; `scripts/reset_password.sh` sets a new one.

**Names.** Everything carries the prefix from `config/project.json`, so the project can live next to others in one AWS account:

| Thing | Name |
|---|---|
| Stacks | `tsroutes-<region>`, `tsroutes-platform` |
| Functions | `tsroutes-<region>`, `tsroutes-front`, `tsroutes-admin` |
| Tables | `tsroutes-platform`, plus one route table per region |
| Usage plans and API keys | `tsroutes-<plan>`, `tsroutes-<client>-<n>` |
| Console login | `/tsroutes/console-login` |
| Address | `routes.tourstruct.net` |

## 10. Optional extras: public transport and weather

Both are off by default. When off, the API says `MODE_NOT_AVAILABLE` rather than pretending.

**Public transport.** Buses and trains run to a timetable. Answering "which bus, when, with which change" needs a timetable engine, and those do not fit in Lambda. So `POST /v1/routes/multimodal` and `plan_journey` forward the question to a MOTIS server that you configure.

| Choice | Cost | Notes |
|---|---|---|
| No public transport | Free | The default |
| [Transitous](https://transitous.org/api/), a community-run MOTIS service | Free | Only for open-source, non-commercial apps. You must send a contact address and follow its usage policy. No guarantee of availability. |
| The region's own timetable file (`config/transit/<region>.json`) | Free | Indicative only: one ride between two listed stations, or two with one change at a listed station, no live data, every answer marked INDICATIVE_TIMETABLE. Used only when no MOTIS server is set. Sri Lanka ships one, from an unverified source. China ships one with station positions from OpenStreetMap and approximate frequencies for the main high-speed lines between 37 large-city stations (no fixed times, so every wait is marked WAIT_ESTIMATED). A station is offered within 15 km of the point; a file may raise that with `max_access_m`, and China's does to 30 km because big-city main stations are often far from the centre. A file may also list `lines` (stops in order, with minutes between them and a frequency, or each train's own times) and `interchanges` (two station entries a short walk apart, which a change may walk between); Malaysia's holds Kuala Lumpur's MRT, LRT, Monorail, KLIA Transit and KTM Komuter this way. Thailand's holds every daily SRT train between its main stations with each train's own times, and Bangkok's BTS Sukhumvit and Silom, MRT Blue and Purple lines and the Airport Rail Link. The nearest few stations overall and the nearest few of each line are tried, and a one-change trip that rides past the destination and back, or whose second ride comes back towards the start, is refused. |
| A MOTIS server run by you or someone else | Whatever that server costs | Not part of this project and never created by it. Only relevant if you need public transport for commercial use. |

**Weather.** With `Weather=open-meteo`, the API fetches the forecast along each route and adds a rain penalty to walking and cycling. Forecasts are cached for an hour.

## 11. What it costs

Prices below are approximate US list prices and can change. Check the AWS pricing pages before relying on them. The request timings are assumptions until you measure your own deployment.

**When nobody uses it**

| Item | Cost |
|---|---|
| Lambda | 0 |
| API Gateway | 0 |
| DynamoDB | 0 |
| Image storage (about 1 GB at 10 cents per GB per month) | About 10 cents a month |
| Keep-warm pings and the hourly key check | Inside the free allowance |
| Console login in Parameter Store | 0 |

**Per request**, assuming 0.1 seconds of routing work on a 2 GB function:

| Item | Cost per million requests |
|---|---|
| API Gateway | $3.50 |
| Lambda invocations, front door and region | $0.40 |
| Lambda compute, routing engine | About $2.70 |
| Lambda compute, front door | About $0.40 |
| DynamoDB writes: one route record and one usage record | About $1.25 |
| **Total** | **About $8** |

Lambda also has a monthly free allowance (1 million requests and 400,000 GB-seconds) that covers the Lambda lines for small projects. The admin console shows this same calculation for each client, from what each client actually used.

**Examples**

| Requests per month | Rough monthly bill |
|---|---|
| 10,000 | Under $0.50 |
| 100,000 | About $1 |
| 1,000,000 | About $8 to $10 |

For comparison, an always-on design with separate routing servers costs about $850 a month before the first request.

**Protection against surprise bills.** Requests with an unknown key are rejected for free. Every client has a daily quota and a rate limit from its plan, and the whole API is capped at 100 requests a second. You can also give an e-mail address to be warned when your monthly AWS bill passes an amount you choose.

## 12. Design choices and the alternatives

| # | Choice | Why | What else was considered | What you give up | Confidence |
|---|---|---|---|---|---|
| 1 | Run Valhalla inside Lambda as a library | No idle cost. Measured to fit for country-sized data. | Always-on containers (about $850 a month); a rented virtual machine | Cold starts. A hard 10 GB size limit per region. | High that it fits; medium on cold-start time until measured on AWS |
| 2 | Valhalla as the engine | Per-request settings match user preferences. It reports tolls and ferries in the result. It has Python bindings. It reads data from a memory-mapped file. | OSRM (faster, but settings are fixed at build time and all data must be in memory); GraphHopper and openrouteservice (Java servers, slow to start) | OSRM is faster for very large distance tables | High |
| 3 | Package the map data in a container image | Up to 10 GB. No download when the function starts. | A zip package (250 MB limit); a network file system (needs a private network, which adds fixed costs) | You need Docker to build the image | High |
| 4 | One function per region | Stays under the size limit. Regions cannot disturb each other. | One huge function; one address per country that callers choose | A cross-border trip needs a combined region | High |
| 5 | Build map data on your own computer | Free. Needs a lot of memory for a short time. | A cloud build service | Someone has to start the update (`scripts/update_all.sh`, one command) on a computer | High |
| 6 | Place search in SQLite inside the function | No server, no fee per search, answers in milliseconds | A geocoding server; a paid geocoding service; public free services (their rules forbid heavy use) | Simpler matching. No spelling correction. | Medium |
| 7 | Store only a small record per route and recompute details | One write unit per route. Recomputing takes milliseconds. | Store full routes | Routes expire when the map data is rebuilt | High |
| 8 | Signed handles for places | Nothing to store. Cannot be invented. | Store every place in the database; accept only coordinates | The signing secret must stay the same between deployments | High |
| 9 | Rank by generalized minutes | Standard method. Stable and explainable. | Scoring from 0 to 1 per criterion; letting the caller rank | The weights need tuning for each market | High |
| 10 | Prices only from a tariff file you fill in | Open map data has no prices. A labelled estimate is honest. | Paid price services | You have to maintain the tariff file | High |
| 11 | Public transport through an outside server | A timetable engine cannot run in Lambda | Leave it out completely; write a small timetable router (unproven) | Depends on a service you do not control, or a server bill | Medium |
| 12 | Keep the road network in a file, not in DynamoDB | Reading a local file is free and takes microseconds. See [the numbers](#why-the-road-network-is-not-in-dynamodb). | Road segments as DynamoDB items | Nothing | High |
| 13 | Deploy with the AWS CDK, written in Python | The resources are code that can be read, tested and changed. Same language as the rest of the project. | AWS SAM; hand-written CloudFormation; Terraform | You need Node.js for the `cdk` command, and a one-time `cdk bootstrap` | High |
| 14 | API Gateway REST API with one key per client and a usage plan per plan | The gateway rejects bad keys and enforces quotas before any function runs, so abuse costs nothing | The cheaper HTTP API (no keys or usage plans); checking keys in our own code (every bad request would then cost a function call) | $3.50 instead of $1.00 per million requests | High |
| 15 | One function for all routing endpoints | One image, one warm copy, one thing to deploy | One function per endpoint (many cold starts, many copies of the data) | Endpoints share one memory setting | High |
| 16 | A front-door function in front of the regions | One address, one set of keys, one place to count usage, for one region or twenty | Let API Gateway call a region directly (cheaper, but then each region needs its own address and its own keys) | One extra function call per request, about $1 per million | High |
| 17 | Count usage with one small database write per request | Simple, exact, survives restarts | Reading API Gateway logs (no cost figures); counting in memory and saving now and then (loses counts) | About $0.60 per million requests | High |
| 18 | Cost per client is estimated from measurements and list prices | AWS does not bill per API key, so there is no exact figure to read | Cost allocation tags (cannot split one function's bill by caller) | An estimate, not the bill | Medium |
| 19 | Console login in Parameter Store as a salted hash; one admin account | Free, encrypted, nothing to run | Amazon Cognito (more features, more to set up); a password in an environment variable (visible in the AWS console) | No separate users, no two-factor sign-in | Medium |
| 20 | Answers remembered in memory for the current minute | Free: no cache service, no extra database writes | A paid API Gateway cache; saving answers in DynamoDB (costs more than recomputing) | Only helps when the same warm copy gets the repeat | High |
| 21 | One prefix on every resource name, from one config file | The project can share an AWS account with others | Fixed names | The prefix must be chosen before the first deploy | High |

## 13. Limits you should know

| Area | Limit | What the API does about it |
|---|---|---|
| Traffic | No live or past traffic in OpenStreetMap | Car and taxi results carry `NO_LIVE_TRAFFIC` |
| Tolls | The map knows toll roads, not toll prices | Toll cost is reported as unavailable |
| Parking | No prices | Car cost is always marked partial |
| Taxi | No real prices, no availability | A range from your tariff, plus `TAXI_AVAILABILITY_UNKNOWN` |
| Public transport | Needs an outside server | `MODE_NOT_AVAILABLE` when not configured |
| Accessibility | Kerbs, slopes and surfaces are often unmapped | Three answers: yes, no, unknown. Never a guarantee. |
| Electric cars | No charging-stop planning | Range check and charger search only |
| Scenic routes | No data | Quiet-road stand-in, labelled |
| Place search | Word matching only | Returns several candidates and flags unclear cases |
| Coverage check | Uses a bounding box, which includes sea and neighbouring land | A point with no road nearby gets `NO_ROUTE_FOUND` |
| Departure time | The engine is not given the time of day | Roads that are closed at certain hours are not handled |
| Elevation | 30 m terrain model | Marked approximate |
| Region size | 10 GB per function | Split large countries |
| Cold start | The first request after a pause is slower, and the first long route in a new copy reads its tiles from the image (measured 22 s for 1,560 km in China) | A ping every 5 minutes keeps one copy warm and reads 20 s more of the tile archive each time (`TSROUTES_PRELOAD_SECONDS`), sending the next ping at once until the archive is read (at most 60 in a row); once read, the same route took 0.4 s |
| Busy moments | Each extra simultaneous request starts another copy, which starts cold | Acceptable for small apps; measure before a launch |
| Cost per client | Estimated, not billed | Shown as an estimate, with the method on the console's Plans and prices page |
| Admin console | One account, no two-factor sign-in | Lockout after 8 failed sign-ins; put it behind a VPN if you need more |
| Clients | API Gateway allows about 10,000 keys per AWS account and Region | Enough for most uses; ask AWS for more if needed |

## 14. Connecting a chatbot later

The chatbot (LLM) tool design is deliberately left for later. The API already has what that work will need:

- **Handles.** A model cannot invent a place or a route.
- **Explicit unknowns.** A missing price is `null` with a reason, so there is nothing to fill in by guessing.
- **Compact view.** `?view=compact` returns minutes and kilometres, so the model never converts units.
- **Reason codes and caveats.** The model explains; it does not decide.
- **Server-side sums.** Totals come from `estimate_trip_cost`, never from the model.
- **An OpenAPI file.** `api/openapi.json` can be turned into tool definitions.

## 15. What was checked and what was not

**Checked while building this project**

- Valhalla runs in-process through its Python bindings; data sizes, memory and speed were measured on Andorra and on Ireland with Northern Ireland.
- 105 automated tests pass, including end-to-end tests through the HTTP layer with the real engine.
- The DynamoDB code was tested against a simulated DynamoDB. The API Gateway key calls and the Parameter Store calls were tested against simulated versions of those services.
- The admin console was driven in a real browser against the local platform: sign-in, a wrong password, creating clients, replacing a key with a grace period, suspending and resuming, and usage and cost appearing per client.
- Both CDK stacks synthesise into CloudFormation templates. Tests check their contents: an API key is required, the quota is set, the table expires records, and no ECS, EC2 or other server resource exists. A CloudFormation linter reports no errors on them.
- The deploy scripts were run with stand-ins for the AWS tools, on the old version of bash that macOS ships.
- The number of road segments the engine examines per route, used in the DynamoDB comparison, was measured on the Ireland data.
- The Linux versions of the three Python packages exist for both processor types, and need only standard system libraries.
- The AWS base image `public.ecr.aws/lambda/python:3.13` exists for both processor types.
- AWS Lambda and API Gateway limits were read from the AWS documentation.
- The options given to Valhalla were checked against its API reference.

**Not checked**

- A real deployment to AWS. Nothing was deployed from this workspace.
- The custom domain, its certificate and its DNS record on real AWS.
- Whether `tourstruct.net` has a Route 53 hosted zone in your AWS account. The deploy script checks and falls back to the AWS-assigned address if not.
- The API Gateway limit of about 10,000 keys, quoted from memory.
- Building the container image. Docker was not installed on the machine used.
- Speed and cold-start time on Lambda.
- The public-transport adapter against a live MOTIS server. It was written from the published API description and tested with sample data in that format.
- AWS prices, including the DynamoDB read and storage prices in the comparison. They are quoted from memory and rounded.
- Australia or any region other than the two above.
