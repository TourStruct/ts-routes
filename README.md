# TourStruct Routes

**Repository:** [github.com/TourStruct/ts-routes](https://github.com/TourStruct/ts-routes) &nbsp;|&nbsp; **Prefix on every AWS resource:** `tsroutes` &nbsp;|&nbsp; **Licence:** MIT

An open-source journey-planning API that you run **in your own AWS account**, without any servers to pay for. It uses API Gateway, Lambda and DynamoDB only. There is no ECS, no EC2 and nothing that stays switched on.

You give it two places. It tells you how to get there by walking, cycling, driving or taxi, how long each takes, what it costs (when you supply prices), and which option is best for what the traveller cares about.

Every client gets **its own API key**. An **admin console** lets you create clients, retire a key and replace it, and see how many requests each client made, how many were answered from cache, and what each client costs you.

All map data comes from [OpenStreetMap](https://www.openstreetmap.org/copyright). All routes are computed by [Valhalla](https://github.com/valhalla/valhalla), an open-source routing engine.

> **From the makers of [OffYaGo](https://www.offyago.io/)**, the trip planner that turns "we should go" into a plan. You save the places you want to see; OffYaGo works out the days. It is in limited testing on iPhone now: [get early access](https://www.offyago.io/#get). More [below](#from-the-makers-of-offyago).

## Two ways to use it

| | **The whole service** | **Only the engine** |
|---|---|---|
| What you deploy | The region functions **and** the public side: API Gateway, client API keys, quotas, the admin console | Only the region functions: one private Lambda function per country |
| Who calls it | Any app, over HTTPS, with an API key | Your own backend, inside your AWS account, with an AWS Lambda call |
| Sign-in and users | Its API keys and admin console | Yours |
| Scripts | `scripts/deploy_all.sh` | `scripts/deploy.sh <id>` for each country, then `scripts/invoke.sh <id>` to check it |
| Read | [Run it in your own AWS account](#run-it-in-your-own-aws-account) | [Use the engine from your own backend](docs/use-the-engine.md) |

Both run the same engine, with the same endpoints and answers. You can start with the engine only and add the public side later with `scripts/deploy_platform.sh`: the backend that already calls the engine keeps working.

## Start here

| I want to | Go to |
|---|---|
| Run it in my own AWS account | [Run it in your own AWS account](#run-it-in-your-own-aws-account) |
| Try it on my computer first, with no AWS account | [Try it on your computer](#try-it-on-your-computer) |
| Find the script for a task | [Every task is one script](#every-task-is-one-script) |
| Choose the admin console's username and password | [Step 3. Create the admin console login](#step-3-create-the-admin-console-login) |
| Add a new country | [Add a country](#add-a-country) |
| Get fresh maps or deploy new code | [Keep it up to date](#keep-it-up-to-date) |
| Understand how it works | [How it works](#how-it-works-in-one-picture), then the [visual guide](docs/visual-guide.md) |
| Call the API from my app | [API reference](docs/api-reference.md) |
| Use only the engine, from my own backend | [Use the engine from your own backend](docs/use-the-engine.md) |
| Manage clients and keys | [Admin console guide](docs/admin-console.md) |
| See every parameter of every script | [The scripts](docs/scripts.md) |
| Fix a deploy that failed | [Deploy guide, "When something goes wrong"](docs/deploy-aws.md#when-something-goes-wrong) |
| Find any document, and what each one is for | [Documentation map](docs/README.md) |
| Change the code, or add an endpoint or a script | [Contributing](CONTRIBUTING.md) |
| Plan a trip, not build an API | [OffYaGo](https://www.offyago.io/), the trip-planning app from the same team |

## Every task is one script

You never type a long command. Each task has a shell script in [scripts/](scripts), each script explains itself with `--help`, and `./run.sh` shows them all as a menu. Every parameter is described in [docs/scripts.md](docs/scripts.md).

**The three you will use most:**

```bash
# 1. Put it in your AWS account (first time)
scripts/setup.sh
scripts/configure.sh
scripts/create_login.sh --ask
scripts/deploy_all.sh ad --budget-email you@example.com

# 2. Add a new country
scripts/new_region.sh nz --country "New Zealand" --timezone Pacific/Auckland --currency NZD
scripts/add_region.sh nz

# 3. Update: fresh maps and the current code for everything that is deployed
scripts/update_all.sh
```

**All of them:**

| Task | Script | In short |
|---|---|---|
| **First time** | | |
| Get this computer ready | `scripts/setup.sh` | Creates the Python environment, installs the packages |
| Check tools and the AWS login | `scripts/check.sh` | Says what is missing and how to fix it; changes nothing |
| Give the project your own name | `scripts/configure.sh` | Name, resource prefix, domain |
| Choose the admin console login | `scripts/create_login.sh` | Username and password, kept encrypted in Parameter Store |
| **On your computer, free** | | |
| Build a region's map data | `scripts/build.sh <id>` | Downloads the OpenStreetMap file, builds the road network and place index |
| Run everything locally | `scripts/run_local.sh <id>` | The API, client keys and admin console, no AWS account |
| Run the tests | `scripts/test.sh` | All automated tests |
| Check a change before calling it done | `scripts/verify.sh` | API docs and all tests |
| Rebuild the API documentation | `scripts/gen_docs.sh` | After changing an endpoint |
| **Deploy** | | |
| Deploy everything | `scripts/deploy_all.sh <id> ...` | Builds, deploys the regions and the public side; prints the addresses |
| Deploy one region | `scripts/deploy.sh <id>` | The private routing function; also the way to change its options |
| Deploy the public side | `scripts/deploy_platform.sh <id> ...` | The API, client keys, the admin console |
| **Countries** | | |
| Create a new country | `scripts/new_region.sh <id> --country NAME ...` | Finds the map download and writes the region's settings file |
| List the regions | `scripts/list_regions.sh` | Which have settings, are built, are deployed; the date of each map |
| Put a country on AWS | `scripts/add_region.sh <id>` | Builds it, deploys it, tells the public side |
| Take a country off AWS | `scripts/remove_region.sh <id>` | The other countries keep running |
| **Keep it up to date** | | |
| Update everything | `scripts/update_all.sh` | Fresh maps and the current code, for everything deployed |
| Update maps only | `scripts/update_map.sh <id> ...` or `--all` | Latest OpenStreetMap data |
| Update code only | `scripts/update_code.sh` | After `git pull`, or after changing prices or plans; no map download |
| **Look after it** | | |
| See what is deployed | `scripts/status.sh` | Regions, addresses, number of client keys |
| Test the live API | `scripts/smoke_test.sh <api-key>` | Calls it and times the answers |
| Read the logs | `scripts/logs.sh front` | Or `admin`, or a region id |
| Call one region's function directly | `scripts/invoke.sh <id>` | Checks a region without the public API |
| New console password | `scripts/reset_password.sh` | Signs everyone out |
| Delete one part | `scripts/destroy.sh <id>` | One region, or `platform` |
| Delete everything | `scripts/destroy_all.sh` | Asks first; afterwards nothing is charged |

The scripts remember the options you deployed with (memory, weather, budget alert, domain), so an update never switches off something you switched on. See [Options are remembered](docs/scripts.md#options-are-remembered).

## Why this project exists

Routing engines are normally run as servers that are switched on all day. Even a small setup costs hundreds of dollars a month, whether anyone uses it or not.

This project runs the routing engine **inside an AWS Lambda function** instead. Lambda only charges while a request is being answered. When nobody calls the API, the bill is close to zero.

| | Always-on servers | This project |
|---|---|---|
| Cost when idle | Hundreds of dollars a month | About 10 to 20 cents a month (image storage) |
| Cost per request | Almost nothing extra | A fraction of a cent |
| Things to keep running | Servers, load balancer, database | Nothing |
| AWS services | ECS or EC2, load balancer, database servers | API Gateway, Lambda, DynamoDB |

## How it works, in one picture

```
 Client app or chatbot                         You, the admin
        │  HTTPS + the client's API key              │  HTTPS + console login
        ▼                                            ▼
 ┌──────────────────────────── Amazon API Gateway ───────────────────────────────────┐
 │  /v1/...   key must be valid; daily quota and rate limit per key    /admin        │
 └───────────────┬──────────────────────────────────────────────────────┬────────────┘
                 ▼                                                      ▼
        Front-door function                                     Admin function
        finds the region, forwards the request,                 clients, API keys,
        records usage for the key                               usage and cost reports
                 │                                                      │
                 ▼                                                      ▼
        Region function, one per country                        Platform table (DynamoDB)
        Valhalla engine + road network + place index            clients, usage per key per day
                 │                                              Parameter Store: console login
                 ▼
        Route table (DynamoDB), kept 24 hours
```

You build the map data **on your own computer** (free), pack it into the region function, and deploy with the AWS CDK.

**Prefer pictures?** [docs/visual-guide.md](docs/visual-guide.md) explains the whole project in diagrams. A longer explanation in words is in [docs/architecture.md](docs/architecture.md).

**Why is the road network a file inside the function and not in DynamoDB?** Finding one route means looking at tens of thousands of road segments. Reading them from a database one by one would be thousands of times slower and more expensive than reading them from a file that is already there. DynamoDB is used for what it is good at: small records. The numbers are in [the architecture page](docs/architecture.md#why-the-road-network-is-not-in-dynamodb).

---

## Run it in your own AWS account

Everything is created inside **your** account, under a name **you** choose. Nothing depends on the original author's account, domain or services. Allow about an hour the first time.

The full guide, written for someone who has never used AWS, is [docs/deploy-aws.md](docs/deploy-aws.md). This section is the short version.

In a hurry? These four lines do everything below:

```bash
scripts/setup.sh                                          # get this computer ready
scripts/configure.sh                                      # your project name and prefix
scripts/create_login.sh --ask                             # your admin console username and password
scripts/deploy_all.sh ad --budget-email you@example.com   # build and deploy
```

The steps below do the same thing one piece at a time, so you can see what happens.

### What it will cost you

| Situation | Rough bill |
|---|---|
| Deployed, nobody using it | About 10 cents a month |
| 10,000 requests a month | Under 50 cents |
| 100,000 requests a month | About 1 dollar |
| 1,000,000 requests a month | About 8 to 10 dollars |

These are estimates from AWS list prices, not measurements. New AWS accounts also get free allowances that cover most of this in the first year. Building the map data happens on your computer and costs nothing.

### What you need

| You need | Why | Check |
|---|---|---|
| An AWS account, and a user in it that may create resources | Everything is deployed there. `AdministratorAccess` is the simplest choice for a personal account. | `aws sts get-caller-identity` |
| Python 3.12 or newer | Builds the map data, runs the tools | `python3 --version` |
| Docker Desktop, running | Packages the routing function | `docker info` |
| AWS CLI, set up with `aws configure` | Talks to your account | `aws --version` |
| Node.js 22 or newer and the AWS CDK (`npm install -g aws-cdk`) | Creates the AWS resources | `cdk --version` |
| 8 GB of memory or more, and some free disk | Building a country's map | |

`scripts/check.sh` checks all of these at once and tells you how to fix what is missing. On Windows, use WSL and run every command inside it.

### Step 1. Get the code

```bash
git clone https://github.com/TourStruct/ts-routes.git
cd ts-routes

scripts/setup.sh      # creates .venv/ and installs the project's packages
scripts/check.sh      # are the tools and the AWS login there?
```

### Step 2. Make it yours

Give the project your own name. **Do this before the first deploy.**

```bash
scripts/configure.sh                                                    # asks you each question
scripts/configure.sh --name "Acme Routes" --slug acmeroutes --no-domain  # or all in one line
```

This writes four settings to [config/project.json](config/project.json). You can also edit that file by hand.

| Setting | What to put | What it changes |
|---|---|---|
| `name` | Any name you like | The title of the admin console |
| `slug` | 3 to 16 lowercase letters or digits, unique in your AWS account | The prefix on **every** AWS resource: stacks, functions, tables, usage plans, and the Parameter Store path `/<slug>/console-login`. It keeps this project apart from anything else in your account. Do not change it after deploying. |
| `domain` and `subdomain` | Your own domain, for example `example.com` and `routes`. **Leave both empty if you have none.** | With a domain, the API is served at `https://routes.example.com`. Without one, you use the address AWS gives you, which works just as well. |

The file ships with the original author's values (`TourStruct Routes`, `tsroutes`, `tourstruct.net`). If you leave the domain as it is, the deploy still works: it notices the domain is not in your account and uses the AWS address.

The `plans` (how many requests a client may make) and `prices_usd` (AWS prices used for cost estimates) in the same file are sensible defaults. Change them when you need to.

### Step 3. Create the admin console login

Choose the username and password you will sign in to the admin console with:

```bash
scripts/create_login.sh --ask                    # username "admin"; you type the password
scripts/create_login.sh --username root --ask    # or choose the username too
scripts/create_login.sh                          # or let it make a strong random password and print it once
```

The login is stored in your AWS account, in Systems Manager Parameter Store at `/<slug>/console-login`, encrypted. Only the username and a salted hash of the password are stored, so the password cannot be read back by anyone. **Write it down now.** If you lose it, `scripts/reset_password.sh` sets a new one.

This is the login of this project's console only. It is not the root user of your AWS account and gives no access to AWS. If you skip this step, the deploy creates the login `admin` with a random password and prints it.

### Step 4. Build the map for your country

Three regions are included: `ad` (Andorra, tiny, good for a first try), `ie` (Ireland and Northern Ireland) and `au` (Australia). For any other country, see [Add a country](#add-a-country).

```bash
scripts/build.sh ad
```

This downloads the OpenStreetMap file and builds the road network and the place index on your computer. Nothing is uploaded yet.

### Step 5. Deploy the routing function

```bash
scripts/deploy.sh ad
```

Docker must be running. The first time, this also prepares your account for the CDK. It takes 5 to 15 minutes, mostly uploading. The function it creates is private: nothing on the internet can reach it yet.

### Step 6. Deploy the public API and the admin console

```bash
scripts/deploy_platform.sh ad --budget-email you@example.com
```

Steps 4, 5 and 6 are also available as one command, which is safe to run again whenever you change something: `scripts/deploy_all.sh ad --budget-email you@example.com`.

When it finishes it prints your addresses:

```
  API for clients:  https://abc123.execute-api.eu-west-1.amazonaws.com/prod
  Admin console:    https://abc123.execute-api.eu-west-1.amazonaws.com/prod/admin
```

If you skipped step 3, it also prints a username and a random password. **Save that password: it is shown once.**

`--budget-email` is optional. With it, AWS e-mails you when your monthly bill passes 5 dollars (change the amount with `--budget-usd`).

### Step 7. Create a client and make the first request

1. Open the admin console address and sign in with the login from step 3.
2. Go to **Clients**, press **New client**, and copy the API key. It is shown once.
3. Call your API:

```bash
curl -H "x-api-key: YOUR_KEY" https://YOUR_API_ADDRESS/v1/coverage

scripts/smoke_test.sh YOUR_KEY      # finds your API address by itself and runs a set of checks
```

Run the smoke test twice. The first run is slow because AWS has to load the functions (a *cold start*); the second shows normal speed.

That is it. You now have your own routing API.

### What was created in your account

With the slug `acmeroutes` and the region `ad`:

| Resource | Name |
|---|---|
| CloudFormation stacks | `acmeroutes-ad`, `acmeroutes-platform` |
| Lambda functions | `acmeroutes-ad` (routing), `acmeroutes-front` (front door), `acmeroutes-admin` (console) |
| API Gateway | `acmeroutes`, with usage plans `acmeroutes-starter`, `-standard`, `-pro` |
| DynamoDB tables | `acmeroutes-platform`, plus one route table per region |
| Parameter Store | `/acmeroutes/console-login` (encrypted; made by `scripts/create_login.sh`) |
| Also | Log groups, three scheduled rules, the routing function's image in ECR, and the CDK's own `CDKToolkit` stack |

No ECS, no EC2, no load balancer, no private network.

### Looking after it

| You want to | Run |
|---|---|
| See what is deployed, and your addresses | `scripts/status.sh` |
| See every region, whether it is built and deployed, and the date of its map | `scripts/list_regions.sh` |
| Update everything: fresh maps and current code (once a month is plenty) | `scripts/update_all.sh` |
| Add another country | `scripts/new_region.sh` then `scripts/add_region.sh`; see [Add a country](#add-a-country) |
| Remove a country | `scripts/remove_region.sh <id>` |
| Change plans or AWS prices | Edit `config/project.json`, then `scripts/update_code.sh --only-platform` |
| Give a region more memory | `scripts/deploy.sh <id> --memory 3008` |
| Reset the console password | `scripts/reset_password.sh` |
| Read the logs | `scripts/logs.sh front --follow` (or `admin`, or a region id) |
| Deploy to a different AWS Region | Add `--aws-region eu-west-1` to every script |
| Use one of several AWS accounts | Put `AWS_PROFILE=name` in front of the script |

More on updates is in [Keep it up to date](#keep-it-up-to-date). Every script and parameter is described in [docs/scripts.md](docs/scripts.md).

### What protects your bill

- A request with an unknown or retired key is rejected by API Gateway **before any function runs**, so it costs you nothing.
- Every client has a daily quota and a rate limit from its plan.
- The whole API is capped at 100 requests a second.
- The optional budget e-mail warns you early.

### Removing everything

```bash
scripts/destroy_all.sh                  # lists what will go, then asks you to confirm
scripts/destroy_all.sh --delete-login   # also removes the console login
```

After that nothing is charged. It only touches this project's stacks; anything else in your account is left alone. To remove one part only, use `scripts/destroy.sh ad` or `scripts/destroy.sh platform`. One harmless leftover stays: the `CDKToolkit` stack, which costs nothing while empty.

### Before you rely on it

Be aware of what has and has not been proven. The code, the map builds, the client keys and the admin console were tested on a laptop with the real routing engine, and the deployment was checked by building its templates and running the scripts against stand-ins for the AWS tools. **It has not yet been deployed to a real AWS account by its author.** Your first deploy is a real test. If a step fails, the error message and [this table](docs/deploy-aws.md#when-something-goes-wrong) are the place to start, and please [open an issue](https://github.com/TourStruct/ts-routes/issues) so the fix helps the next person.

---

## Try it on your computer

You need Python 3.12 or newer. No AWS account is needed for this part.

```bash
scripts/setup.sh          # 1. install (creates .venv/)
scripts/run_local.sh ad   # 2. build Andorra (about 10 seconds) and start the API, the keys and the console
```

The last command prints the console address and a password. Open `http://127.0.0.1:8080/admin`, sign in, and create a client. Copy its API key, then in a second terminal:

```bash
KEY=paste-the-key-here

# What can this API do?
curl -H "x-api-key: $KEY" http://127.0.0.1:8080/v1/coverage

# Find a place
curl -X POST http://127.0.0.1:8080/v1/locations/resolve \
  -H "x-api-key: $KEY" -H 'Content-Type: application/json' \
  -d '{"query": "Ordino"}'

# Plan a journey between two coordinates
curl -X POST http://127.0.0.1:8080/v1/journeys/plan \
  -H "x-api-key: $KEY" -H 'Content-Type: application/json' \
  -d '{"origin": {"lat": 42.5063, "lon": 1.5218}, "destination": {"lat": 42.5562, "lon": 1.5332}}'

# Or run all checks at once
scripts/smoke_test.sh http://127.0.0.1:8080 $KEY
```

Refresh the console to see the requests, the cache hits and the estimated cost appear for that client. Everything is kept in memory and is gone when you stop the server.

If you only want the routing API with no keys and no console, `scripts/run_local.sh ad --no-keys` starts just that.

## Clients, keys and the admin console

Full details are in [docs/admin-console.md](docs/admin-console.md).

| You want to | In the console |
|---|---|
| Give a new customer access | Clients → New client. The key is shown once. |
| Replace a key (planned) | Client → Replace API key → the old key keeps working for 24 hours, 7 days or 30 days |
| Replace a key (leaked) | Client → Replace API key → Immediately |
| Stop a client for now | Client → Suspend client |
| See what a client costs you | Dashboard → Cost and usage by client |

- Each key belongs to a plan (`starter`, `standard`, `pro`) with a daily quota and a rate limit. Plans are set in `config/project.json`.
- The console login (one username and password) is stored in AWS Systems Manager Parameter Store, encrypted, as a salted hash. You create it with `scripts/create_login.sh` and change the password with `scripts/reset_password.sh`.
- The cost per client is an estimate worked out from list prices and from what the functions measure about themselves. It is not your AWS bill.

## The endpoints

All 15 endpoints, with real example requests and responses, are in [docs/api-reference.md](docs/api-reference.md). A machine-readable description is in [api/openapi.json](api/openapi.json). The examples there use the original deployment's address; replace it with yours.

| Endpoint | What it is for |
|---|---|
| `POST /v1/journeys/plan` | The main one. Ranked, priced options across all modes. |
| `POST /v1/locations/resolve` | Find a place by name. |
| `POST /v1/routes` | One route for one mode. Add `"include": ["geometry"]` to get the line to draw in the same answer. |
| `GET /v1/routes/{route_id}` | Turn-by-turn steps and the line to draw on a map. |
| `POST /v1/places/nearby` | Cafes, parking, chargers and more, near a point or along a route. |
| `POST /v1/costs/estimate` | Price routes. |
| `POST /v1/routes/rank` | Re-order routes for different preferences. |
| `POST /v1/routes/validate` | Check a route is still good. |
| `POST /v1/routes/optimize` | See what a preference changes. |
| `POST /v1/transport-options` | One candidate per mode. |
| `POST /v1/elevation/profile` | How hilly a route is. |
| `POST /v1/matrix` | Travel times between many points. |
| `GET /v1/coverage` | What this deployment can do. |
| `POST /v1/routes/multimodal` | Public transport. Needs a provider, see below. |
| `POST /v1/weather/route` | Weather on a route. Needs a provider, see below. |

## Add a country

Two commands. The example adds New Zealand under the short id `nz`:

```bash
scripts/new_region.sh nz --country "New Zealand" --timezone Pacific/Auckland --currency NZD
scripts/add_region.sh nz
```

| Step | Script | What happens |
|---|---|---|
| 1 | `scripts/new_region.sh` | Looks up the country's map file on [download.geofabrik.de](https://download.geofabrik.de/) and writes `config/regions/nz.json`. Nothing is downloaded yet. Run it with only the id (`scripts/new_region.sh nz`) and it asks you the questions instead. |
| optional | `scripts/run_local.sh nz` | Builds the region and runs it on your computer, free, so you can try it before paying for anything |
| 2 | `scripts/add_region.sh` | Builds the region if needed, deploys its routing function, and tells the public side about it |

Clients keep the same address and the same API keys. Callers never choose a region: the front door works it out from the request.

| You want to | Run |
|---|---|
| Find what a country or state is called | `scripts/new_region.sh --search zealand` |
| Add a US state or another sub-area | `scripts/new_region.sh tx --country us/texas --timezone America/Chicago --currency USD` |
| Use a map file from somewhere else | `scripts/new_region.sh <id> --pbf-url https://.../file.osm.pbf --name "..." --countries NZ --timezone ... --currency ...` |
| See where every region stands | `scripts/list_regions.sh` |
| Take a country off AWS again | `scripts/remove_region.sh nz` |

A new region has no trip prices, so costs are reported as unknown until you [add prices](#add-prices).

How big can a region be? These were measured on a laptop (Apple M3, 16 GB):

| Region | Download | Routing data | Places data | Build time | Memory used while routing |
|---|---|---|---|---|---|
| Andorra | 3.5 MB | 3.2 MB | 0.9 MB | 7 seconds | 81 MB |
| Ireland and Northern Ireland | 418 MB | 579 MB | 142 MB | 3.5 minutes | 640 MB |

A Lambda function can hold up to 10 GB, so most single countries fit. Very large countries (the United States, for example) must be split into several regions, such as one per state. `scripts/new_region.sh` prints the size of the download and warns when a region looks too large. `config/regions/au.json` (Australia), `config/regions/cn.json` (China, a 1.65 GB download, hill data off) and `config/regions/lk.json` (Sri Lanka) are ready but have not been built or measured; expect about 1.7 times the download size in data and a longer build. For a large country, add `--no-elevation` for your first build.

## Keep it up to date

Two things go out of date: the **map**, because OpenStreetMap changes every day, and the **code**, when you pull a new version or change prices or plans. One command updates both, for everything that is deployed:

```bash
scripts/update_all.sh
```

It asks AWS which regions are deployed, downloads the newest map for each and rebuilds it on your computer, deploys each region, then deploys the public side. Nothing is deployed until every map has been built, so a failed download changes nothing on AWS. Once a month is plenty for most apps.

When only one thing changed, a smaller script is quicker:

| What changed | Run | Downloads maps | Deploys regions | Deploys public side |
|---|---|---|---|---|
| Everything, or you are not sure | `scripts/update_all.sh` | yes, all | yes, all | yes |
| Only the map | `scripts/update_map.sh ie`, or `scripts/update_map.sh --all` | yes | yes, those | no |
| The code (after `git pull`), or trip prices in a region file | `scripts/update_code.sh` | no | yes, all | yes |
| Plans, AWS prices or the console | `scripts/update_code.sh --only-platform` | no | no | yes |

What stays the same in every update:

- **Clients and their API keys**, quotas and usage numbers are not touched.
- **Your options are kept.** Each region and the public side are deployed with the options of their last deploy: memory, weather, public transport, budget alert, domain.
- **The address** of the API does not change.

What callers notice: route handles (`rt_...`) made on the old map answer `ROUTE_EXPIRED`, and the caller asks for the route again.

There is no server in this project to run a schedule on, on purpose: building a country's map needs more memory and time than a Lambda function has. The update therefore runs on your computer. To start it automatically once a month, see [Run the update on a schedule](docs/scripts.md#run-the-update-on-a-schedule).

## Add prices

The API never invents a price. Out of the box every trip cost is reported as unknown. To get trip cost estimates, fill in `tariffs` in your region file:

```json
"tariffs": {
  "value_of_time_per_hour": 20.0,
  "fuel": {"petrol_per_litre": 1.9, "diesel_per_litre": 1.8, "electricity_per_kwh": 0.35},
  "consumption_per_100km": {"petrol": 7.5, "diesel": 6.0, "hybrid": 4.5, "electric": 17.0},
  "taxi": {"flag_fall": 3.6, "per_km": 2.2, "per_minute": 0.6, "minimum_fare": 8.0, "range_pct": 20, "as_of": "2026-11"}
}
```

These numbers are placeholders. Use real local prices and keep them up to date. `value_of_time_per_hour` tells the ranking how much an hour of travel is worth in your currency, so that time and money can be compared.

## Optional extras

| Extra | How to switch it on | Notes |
|---|---|---|
| Public transport | `scripts/deploy.sh <id> --transit-url https://your-motis-server --contact you@example.com` | A timetable engine cannot run inside Lambda, so this forwards to a [MOTIS](https://github.com/motis-project/motis) server. The community service [Transitous](https://transitous.org/api/) can be used by open-source, non-commercial apps that follow its usage policy. |
| Weather | `scripts/deploy.sh <id> --weather open-meteo` | Uses [Open-Meteo](https://open-meteo.com/). Check its terms before commercial use. |

## What it cannot do

Being honest about limits matters more than looking complete.

- **No live traffic.** Car and taxi times assume free-flowing roads. Rush-hour trips take longer than stated. Every car and taxi result carries the caveat `NO_LIVE_TRAFFIC`.
- **No toll, parking or taxi prices in the map data.** Toll use is known; toll cost is not. Taxi fares are estimates from the tariff you supply.
- **No public transport without a provider.** See the table above.
- **No guarantee of step-free routes.** Stairs are avoided where they are mapped, but kerbs and slopes are often not mapped.
- **No "scenic" data.** The `scenic` preference prefers quiet roads and paths instead, and says so.
- **No charging-stop planning for electric cars.** The API can list chargers along a route and flag routes that exceed the stated range.
- **Place search is simple.** It matches words in OpenStreetMap names. It does not fix spelling mistakes.
- **Cold starts.** After a quiet period, the first request is slower while Lambda loads the functions. A free 5-minute ping keeps one copy warm.
- **Cost per client is an estimate.** It is not your AWS bill.
- **One console login.** The console has a single admin account, not separate users, and no two-factor sign-in.

## What has been tested

| Tested | Not tested |
|---|---|
| The whole API on a laptop with the real routing engine | An actual deployment to AWS |
| Client keys, replacement with and without a grace period, suspension, plans, metering and cost reports | Building the Docker image (Docker was not available on the machine used) |
| The admin console in a real browser, against the local platform | Speed and cold-start time on real Lambda |
| API Gateway key calls and Parameter Store calls, against simulated AWS services | A custom domain, its certificate and DNS record on real AWS |
| Building Andorra and Ireland from OpenStreetMap files; memory and speed on Ireland-sized data | The public-transport adapter against a live server |
| Both CDK stacks build their templates; tests check the contents (key required, quotas, least-privilege permissions, no ECS or EC2) | |
| Every shell script in `scripts/`, with the AWS tools replaced by stand-ins, including a renamed copy with no domain | The update and add-country scripts against a real AWS account |
| Creating a region's settings from the live list of downloads on download.geofabrik.de | Building any country other than Andorra and Ireland |

226 automated tests cover the list on the left. Run them with `scripts/test.sh`.

## Project layout

```
config/project.json   your project name, resource prefix, domain, plans, prices
config/regions/       one small JSON file per region
run.sh                a menu for the scripts: ./run.sh <command>
scripts/              one shell script per activity (setup.sh, deploy_all.sh, status.sh, ...) and the Python tools behind them
src/tsroutes/         the routing API (engine.py, places.py, decision.py, service.py, api.py, ...)
src/tsroutes/platform the public side (front.py, admin.py, console.html, clients.py, keys.py, pricing.py, auth.py)
infra/                the AWS deployment, written with the AWS CDK (app.py, stacks.py, Dockerfile)
cdk.json              tells the CDK where the app is
tests/                unit tests, end-to-end tests and deployment tests
docs/                 documentation map (docs/README.md), architecture, visual guide, deploy guide, scripts,
                      admin console, using the engine from your own backend, API reference
CONTRIBUTING.md       where the code for each concern lives and how to make each kind of change
api/openapi.json      machine-readable API description
```

The Python package is called `tsroutes` and its settings start with `TSROUTES_`. Those are internal names and stay the same whatever slug you choose.

## Contributing

Read [CONTRIBUTING.md](CONTRIBUTING.md): where everything lives, the rules every change keeps, and a checklist for each kind of change.

```bash
scripts/setup.sh                                # once
scripts/test.sh                                 # all tests, no AWS account needed; builds the small Andorra region first

scripts/gen_docs.sh                             # after changing an endpoint: rebuilds docs/api-reference.md and api/openapi.json from real output
scripts/verify.sh                               # before calling a change done: API docs and all tests
```

Bug reports from real deployments are especially welcome, because that is the part the author could not test. Report them at [github.com/TourStruct/ts-routes/issues](https://github.com/TourStruct/ts-routes/issues).

## From the makers of OffYaGo

[![OffYaGo: turn "we should go" into a plan](https://www.offyago.io/images/og-card.jpg)](https://www.offyago.io/)

TourStruct Routes is made by TourStruct, the company behind **[OffYaGo](https://www.offyago.io/)**, a trip-planning app for iPhone.

Other apps give you a list of pins. OffYaGo gives you the days.

- **Save places, get days.** You and your mates save the places you want to see. OffYaGo puts places that are close together on the same day, puts the areas in a sensible order, and times every ride between stops and every move between cities.
- **It fits around what you have booked.** Tell it your flights, hotels and timed tickets, and the days arrange themselves around them. Change something later and a re-plan only moves what has to move.
- **One trip for the whole group.** Everyone adds the places they are keen on. One organiser re-plans, so you end up with one trip, not one each.
- **Plan it with a Local Insider.** Ask someone who lives where you are going, an independent tour operator or a local approved by the OffYaGo team, and plan the trip together in the app.
- **It tells you why.** Every choice comes with its reason. If something does not fit, it says so and does not cram it in.

OffYaGo is in limited testing on iPhone and is opening up to more people soon.

| I want to | Go to |
|---|---|
| Get early access | [offyago.io](https://www.offyago.io/#get) |
| See what a finished plan looks like | [12 days in Japan](https://www.offyago.io/japan-12-days) |
| Join as a tour operator or local | [Become a Local Insider](https://www.offyago.io/insiders) |

If this project saves you money, the best thank-you is to try OffYaGo, tell a friend who is planning a trip, or give this repository a star.

OffYaGo is a separate product. You do not need it to use TourStruct Routes, and this project stays free under the MIT licence.

## About the name

**TourStruct** is the company that makes [OffYaGo](https://www.offyago.io/). **Routes** is what this project works out: the way from one place to another. Shortened, they give the repository name, [`ts-routes`](https://github.com/TourStruct/ts-routes), and the prefix `tsroutes`. The project is set up for the address `routes.tourstruct.net`.

The name belongs to that deployment, not to the code. Your copy can be called anything you like: run `scripts/configure.sh` and give it your own name and prefix.

## Licence and attribution

The code is under the MIT licence. Map data is © OpenStreetMap contributors under the ODbL: **your app must show that credit**. Every response includes it in `meta.attribution`.
