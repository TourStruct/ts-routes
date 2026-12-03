# The scripts

Every activity has its own shell script, so you never have to remember a long command. This page lists each script, what it does, and every parameter it takes.

There are two ways to run them. They do exactly the same thing:

```bash
./run.sh deploy-all ad          # the launcher: ./run.sh <command> [parameters]
scripts/deploy_all.sh ad        # the script itself
```

`./run.sh` with nothing after it lists all commands. Every script explains itself with `--help`:

```bash
./run.sh deploy-all --help
scripts/deploy_all.sh --help
```

**On this page**

- [The short path](#the-short-path)
- [All scripts at a glance](#all-scripts-at-a-glance)
- [Parameters every AWS script understands](#parameters-every-aws-script-understands)
- [Options are remembered](#options-are-remembered)
- The pipelines: [first deploy](#pipeline-1-the-first-deploy), [add a new country](#pipeline-2-add-a-new-country), [keep it up to date](#pipeline-3-keep-it-up-to-date), [run the update on a schedule](#run-the-update-on-a-schedule)
- Every script: [first time](#first-time) (including [the console login](#scriptscreate_loginsh)), [on your computer](#on-your-computer), [deploy](#deploy-to-your-aws-account), [countries](#countries), [updates](#keep-it-up-to-date), [looking after it](#look-after-it)
- [Recipes](#recipes)

## The short path

Four commands take you from a fresh copy to a running API in your own AWS account:

```bash
scripts/setup.sh                                          # 1. get this computer ready
scripts/configure.sh                                      # 2. give the project your own name
scripts/create_login.sh --username admin --ask            # 3. choose the admin console's username and password
scripts/deploy_all.sh ad --budget-email you@example.com   # 4. build, deploy, print the addresses
```

Then open the admin console address it printed, create a client, and test with the client's key:

```bash
scripts/smoke_test.sh <the API key>
```

Later, two more commands cover most of what you will ever do:

```bash
scripts/new_region.sh nz --country "New Zealand" --timezone Pacific/Auckland --currency NZD && scripts/add_region.sh nz   # a new country
scripts/update_all.sh                                                                                                     # fresh maps and current code
```

## All scripts at a glance

| Script | Launcher command | What it does | Needs AWS | Changes AWS |
|---|---|---|---|---|
| **First time** | | | | |
| `scripts/setup.sh` | `setup` | Gets this computer ready | no | no |
| `scripts/check.sh` | `check` | Checks tools and the AWS login | reads | no |
| `scripts/configure.sh` | `configure` | Sets your project name, prefix and domain | no | no |
| `scripts/create_login.sh` | `create-login` | Creates the admin console's username and password in Parameter Store | yes | **yes** |
| **On your computer** | | | | |
| `scripts/build.sh` | `build` | Builds the map data of a region | no | no |
| `scripts/run_local.sh` | `run-local` | Runs everything on this computer | no | no |
| `scripts/test.sh` | `test` | Runs the automated tests | no | no |
| `scripts/verify.sh` | `verify` | API docs and all tests: the check before a change is done | no | no |
| `scripts/gen_docs.sh` | `gen-docs` | Rebuilds the API reference from the code | no | no |
| **Deploy** | | | | |
| `scripts/deploy_all.sh` | `deploy-all` | Builds and deploys everything | yes | **yes** |
| `scripts/deploy.sh` | `deploy` | Deploys one region's routing function | yes | **yes** |
| `scripts/deploy_platform.sh` | `deploy-platform` | Deploys the public API, keys and console | yes | **yes** |
| **Countries** | | | | |
| `scripts/new_region.sh` | `new-region` | Creates the settings file of a new country | no | no |
| `scripts/list_regions.sh` | `list-regions` | Lists regions: settings, built, deployed | reads | no |
| `scripts/add_region.sh` | `add-region` | Puts one more country on AWS | yes | **yes** |
| `scripts/remove_region.sh` | `remove-region` | Takes one country off AWS | yes | **deletes** |
| **Keep it up to date** | | | | |
| `scripts/update_all.sh` | `update-all` | Fresh maps and current code, everything | yes | **yes** |
| `scripts/update_map.sh` | `update-map` | Fresh map for one region, several, or all | yes | **yes** |
| `scripts/update_code.sh` | `update-code` | Current code and settings, no map download | yes | **yes** |
| **Look after it** | | | | |
| `scripts/status.sh` | `status` | Shows what is deployed | reads | no |
| `scripts/smoke_test.sh` | `smoke-test` | Calls the API and times it | reads | no |
| `scripts/logs.sh` | `logs` | Shows a function's logs | reads | no |
| `scripts/invoke.sh` | `invoke` | Calls one region's function directly, without the public API | reads | no |
| `scripts/reset_password.sh` | `reset-password` | New admin console password | yes | **yes** |
| `scripts/destroy.sh` | `destroy` | Deletes one region or the public side | yes | **deletes** |
| `scripts/destroy_all.sh` | `destroy-all` | Removes the whole project from AWS | yes | **deletes** |

## Parameters every AWS script understands

| Parameter | Meaning |
|---|---|
| `--help` or `-h` | Print what the script does and its parameters, then stop. Nothing is run. |
| `--aws-region NAME` | Use this AWS Region, for example `eu-west-1` or `ap-southeast-2`. Without it, the Region from `aws configure` is used. Use the same Region for every script. |

To use a specific AWS account when you have several, set `AWS_PROFILE` in front of the command:

```bash
AWS_PROFILE=my-own-account scripts/deploy_all.sh ad
```

A `<region-id>` is the name of a file in `config/regions/` without `.json`: `ad` (Andorra), `ie` (Ireland and Northern Ireland), `au` (Australia), or one you make with `scripts/new_region.sh`. It is 2 to 8 lowercase letters or digits. It is a map region, not an AWS Region.

## Options are remembered

When you deploy with options, such as `--memory 3008` or `--budget-email you@example.com`, the scripts write them down in `.tsroutes/`, one small file per region and one for the public side. The next deploy uses them again. That is why the update scripts take almost no parameters: **an update never silently switches off something you switched on.**

| You run | What happens |
|---|---|
| `scripts/deploy.sh ie --memory 3008 --weather open-meteo` | Deployed with those options. They are remembered for `ie`. |
| `scripts/deploy.sh ie`, or any update script | The remembered options are used. The script prints them. |
| `scripts/deploy.sh ie --memory 4096` | The options you give **replace all** remembered ones: weather is now off. |
| `scripts/deploy.sh ie --defaults` | The remembered options are forgotten; the defaults are used. |

The same holds for `scripts/deploy_platform.sh` (budget alert, domain choice) and for `scripts/deploy_all.sh`, which passes options on to both. The AWS Region and the list of regions are not remembered.

The memory is the folder `.tsroutes/` on your computer. If you deploy from a second computer, copy that folder or give the options again.

---

## Pipeline 1: the first deploy

`scripts/deploy_all.sh` runs four other scripts in order. You can run them one by one instead, to see each step.

```mermaid
flowchart LR
    login["create_login.sh<br/>your console username and password<br/>into Parameter Store"]
    you(["scripts/deploy_all.sh ad"])
    check["check.sh<br/>tools and AWS login"]
    build["build.sh<br/>download the map, build the data<br/>on your computer"]
    deploy["deploy.sh<br/>private routing function<br/>one per region"]
    platform["deploy_platform.sh<br/>public API, keys, console"]
    done(["Addresses and the<br/>console password are printed"])

    login -.->|"once, before"| you
    you --> check --> build --> deploy --> platform --> done
```

Run `scripts/create_login.sh` before it to choose the admin console's username and password yourself. If you skip that, the last step creates the login `admin` with a random password and prints it.

## Pipeline 2: add a new country

Two commands. The first only writes a small settings file; the second does the work.

```bash
scripts/new_region.sh nz --country "New Zealand" --timezone Pacific/Auckland --currency NZD
scripts/add_region.sh nz
```

```mermaid
flowchart TD
    you(["You want New Zealand"])
    new["new_region.sh nz<br/>looks up the map download on geofabrik.de"]
    file[("config/regions/nz.json<br/>settings of the new region")]
    try["run_local.sh nz<br/>optional: build it and try it here, free"]
    add(["add_region.sh nz"])
    build["build.sh nz<br/>download the map, build the data"]
    deploy["deploy.sh nz<br/>new private function, prefix-nz"]
    platform["deploy_platform.sh with every region<br/>the front door learns the new outline"]
    live(["Same address, same client keys,<br/>one more country"])

    you --> new --> file
    file -.-> try
    file --> add
    add --> build --> deploy --> platform --> live
```

Not sure what the country is called on Geofabrik? `scripts/new_region.sh --search zealand` lists the matches. To see where every region stands, run `scripts/list_regions.sh`. To take a country away again: `scripts/remove_region.sh nz`.

## Pipeline 3: keep it up to date

Two things go out of date: the **map** (OpenStreetMap changes every day) and the **code** (you pulled a new version, or changed prices or plans). Pick the script by what changed:

| What changed | Run | Downloads maps | Deploys regions | Deploys public side |
|---|---|---|---|---|
| Everything, or you are not sure | `scripts/update_all.sh` | yes, all | yes, all | yes |
| Only the map of some regions | `scripts/update_map.sh ie` or `--all` | yes, those | yes, those | no |
| Code, trip prices in a region file | `scripts/update_code.sh` | no | yes, all | yes |
| Plans, AWS prices, the console | `scripts/update_code.sh --only-platform` | no | no | yes |

```mermaid
flowchart TD
    you(["scripts/update_all.sh"])
    check["check.sh<br/>tools and AWS login"]
    find["Ask AWS which regions are deployed"]
    build["For each region: build.sh --fresh<br/>download the newest map, rebuild"]
    ok{"Every map built?"}
    stop(["Stop. Nothing on AWS was changed."])
    deploy["For each region: deploy.sh<br/>new map and current code,<br/>with the options of the last deploy"]
    platform["deploy_platform.sh<br/>with the options of the last deploy"]
    smoke["smoke_test.sh<br/>only with --smoke-test KEY"]
    done(["Everything is up to date"])

    you --> check --> find --> build --> ok
    ok -->|"no"| stop
    ok -->|"yes"| deploy --> platform
    platform -.-> smoke -.-> done
    platform --> done
```

What your clients notice during an update: nothing, apart from one thing. Route handles (`rt_...`) made on the old map answer `ROUTE_EXPIRED`, and the caller asks for the route again. Client API keys, quotas and usage numbers are untouched.

### Run the update on a schedule

There is no server in this project to run a schedule on, and that is on purpose. The map build needs more memory and time than a Lambda function has, so the update runs on **your computer**. Once a month is plenty for most apps.

On macOS or Linux you can let `cron` start it. Run `crontab -e` and add one line (03:00 on the first day of each month):

```
0 3 1 * * cd /path/to/ts-routes && PATH=/usr/local/bin:/opt/homebrew/bin:$PATH scripts/update_all.sh >> update.log 2>&1
```

For this to work the computer must be switched on, Docker must be running, and the AWS login must work without asking you anything (an access key from `aws configure` does; a browser sign-in does not). Read `update.log` afterwards. Add `--smoke-test <an API key>` if you want the run to end with a check of the live API. This line has not been tried by the author; the script it starts is covered by the automated tests.

---

## First time

### `scripts/setup.sh`

Gets the project ready on this computer. Run it once after cloning.

```bash
scripts/setup.sh
```

It takes no parameters.

What it does: creates a private Python environment in `.venv/`, installs the project's packages into it, then runs `check.sh --local`. Needs Python 3.12 or newer. It can take a few minutes the first time. Running it again is harmless.

### `scripts/check.sh`

Checks that this computer has what is needed. It changes nothing.

```bash
scripts/check.sh              # everything needed to deploy to AWS
scripts/check.sh --local      # only what is needed to run on this computer
```

| Parameter | Required | Default | Meaning |
|---|---|---|---|
| `--local` | no | off | Skip the AWS, Docker, Node.js and CDK checks |
| `--aws-region NAME` | no | your default | Check against this AWS Region |

It prints one line per item, `ok` or `MISSING` with how to fix it. It ends with status 0 when everything is there and 1 when something is missing.

### `scripts/configure.sh`

Gives the project your own name. Run it **before the first deploy**.

```bash
scripts/configure.sh                                                    # asks you each question
scripts/configure.sh --name "Acme Routes" --slug acmeroutes --no-domain
scripts/configure.sh --name "Acme Routes" --slug acmeroutes --domain example.com --subdomain routes
```

| Parameter | Required | Default | Meaning |
|---|---|---|---|
| `--name TEXT` | no | kept | Project name, shown in the admin console |
| `--slug TEXT` | no | kept | Prefix for every AWS resource: 3 to 16 lowercase letters or digits, starting with a letter. It keeps this project apart from others in your account. Do not change it after deploying. |
| `--domain NAME` | no | kept | Your own domain, such as `example.com`. For the address to be set up for you, the domain's DNS zone must be in Route 53 in the same AWS account. |
| `--subdomain NAME` | no | `routes` | The API is served at `https://<subdomain>.<domain>` |
| `--no-domain` | no | | Use the address AWS assigns. It works just as well. |

With no parameters it asks each question and shows the current value; press Enter to keep it. It changes only `name`, `slug`, `domain` and `subdomain` in `config/project.json`. A value that is not allowed is refused and nothing is changed.

### `scripts/create_login.sh`

Creates the login of the admin console, a username and a password, in your AWS account. Run it once, **after `configure.sh` and before the first deploy**, so that you choose the login yourself.

```bash
scripts/create_login.sh                          # username "admin", a random password, printed once
scripts/create_login.sh --username root --ask    # choose the username and type the password yourself
```

| Parameter | Required | Default | Meaning |
|---|---|---|---|
| `--username NAME` | no | `admin` | Console username: 3 to 32 letters, digits, dots, dashes or underscores |
| `--ask` | no | off | Type the password yourself, twice, at least 12 characters. It is not shown while you type. Without `--ask` a strong random password is made and printed once. |
| `--aws-region NAME` | no | your default | The AWS Region you will deploy into |

Where the login is kept: AWS Systems Manager Parameter Store, at `/<prefix>/console-login`, encrypted (a *SecureString*). With the prefix `tsroutes` that is `/tsroutes/console-login`.

| Stored | Not stored |
|---|---|
| The username | The password itself |
| A salted hash of the password (scrypt) | |
| A secret used to sign console sessions | |

Because only a hash is stored, nobody can read the password back from AWS, not even you. **Write it down when you create it.** If it is lost, `scripts/reset_password.sh` sets a new one.

Good to know:

- This is the login of this project's admin console. It has nothing to do with the root user of your AWS account, and it gives no access to AWS itself.
- If a login already exists, the script leaves it as it is and says so. It never overwrites.
- If you skip this script, the first deploy creates the login `admin` with a random password and prints it once.
- The path uses your prefix, so run `scripts/configure.sh` first. Storing the parameter is free.

---

## On your computer

### `scripts/build.sh`

Builds the map data of one region. Costs nothing and uploads nothing.

```bash
scripts/build.sh ad
scripts/build.sh ie --fresh
```

| Parameter | Required | Default | Meaning |
|---|---|---|---|
| `<region-id>` | **yes** | | Which region to build |
| `--fresh` | no | off | Download the map file again, to pick up recent OpenStreetMap changes |

It downloads the OpenStreetMap file and writes the road network (`tiles.tar`), the place index (`places.sqlite`) and `manifest.json` to `data/<region-id>/`. Andorra takes seconds; Ireland took 3.5 minutes on a 16 GB laptop.

### `scripts/run_local.sh`

Runs the whole platform on this computer: the API, client keys and the admin console.

```bash
scripts/run_local.sh ad
scripts/run_local.sh ie ad --port 9000 --password my-test-password
scripts/run_local.sh nz --no-keys
```

| Parameter | Required | Default | Meaning |
|---|---|---|---|
| `<region-id>` | **yes**, one or more | | Regions to serve. A region that is not built yet is built first. |
| `--port N` | no | 8080 | Port to listen on |
| `--password TEXT` | no | random, printed at start | Console password |
| `--no-keys` | no | off | Run only the routing API of **one** region, with no API keys, no console and no metering. Handy for a quick look at a new region. |

Open `http://127.0.0.1:8080/admin`, sign in as `admin`, and create a client to get an API key. Everything is kept in memory and is gone when you press Ctrl+C. Needs no AWS account.

### `scripts/test.sh`

Runs the automated tests. Needs no AWS account and no Docker.

```bash
scripts/test.sh
scripts/test.sh -k platform
```

| Parameter | Required | Meaning |
|---|---|---|
| anything | no | Passed on to `pytest`. For example `-k platform` runs only tests with "platform" in their name. |

The tests use the small Andorra region. It is built first if it is not there.

### `scripts/verify.sh`

The one check to run before calling a change done. Needs no AWS account.

```bash
scripts/verify.sh
scripts/verify.sh --no-tests
scripts/verify.sh -k platform
```

| Parameter | Required | Meaning |
|---|---|---|
| `--no-tests` | no | Skip the test suite; run only the API documentation check. |
| `--no-api-docs` | no | Do not regenerate `docs/api-reference.md` and `api/openapi.json`. |
| anything else | no | Passed on to `pytest`, for example `-k platform` or `-x`. |

In order: it runs `verify.local.sh` from the project root if you have one (your own extra checks, which `.gitignore` keeps out of Git); regenerates the API reference and `openapi.json` with `gen_docs.sh`, throwing the result away when only the measured timings changed and keeping it, with a warning, when the API really changed; then runs every test. It ends with `VERIFY PASSED`, or stops at the first step that fails.

### `scripts/gen_docs.sh`

Rebuilds the API documentation from the code. For people who change the API.

```bash
scripts/gen_docs.sh
```

It takes no parameters.

It writes `docs/api-reference.md`, in which every example is a real answer from the API running on the Andorra region, and `api/openapi.json`, the machine-readable description. Run it after changing an endpoint. Andorra is built first if it is not there.

---

## Deploy to your AWS account

### `scripts/deploy_all.sh`

Puts everything in your AWS account with one command. **This is the one most people need.**

```bash
scripts/deploy_all.sh ad
scripts/deploy_all.sh ie ad --budget-email you@example.com
scripts/deploy_all.sh ad --no-domain --aws-region eu-west-1
```

| Parameter | Required | Default | Meaning |
|---|---|---|---|
| `<region-id>` | **yes**, one or more | | Every region the API should serve |
| `--aws-region NAME` | no | your default | AWS Region for everything |
| `--budget-email ADDR` | no | no alert | E-mail that is alerted when your monthly AWS bill passes the budget |
| `--budget-usd N` | no | 5 | The budget for that alert |
| `--no-domain` | no | | Use only the address AWS assigns |
| `--subdomain NAME` | no | from `config/project.json` | Serve the API at this subdomain of your domain |
| `--hosted-zone-id ID` | no | looked up by name | The Route 53 zone of your domain |
| `--memory MB` | no | 2048 | Memory of the routing functions, 1024 to 10240. More is faster and costs more per second. |
| `--no-keep-warm` | no | pings on | Do not ping the functions every 5 minutes |
| `--weather open-meteo` | no | off | Switch on weather |
| `--transit-url URL` | no | off | A MOTIS 2 compatible public-transport server |
| `--contact TEXT` | no | empty | E-mail or website sent to the weather and transit providers |
| `--defaults` | no | | Forget the [remembered options](#options-are-remembered) and use the defaults |

What it does, in order:

1. `check.sh`: stops early if a tool or the AWS login is missing.
2. `build.sh` for each region that is not built yet.
3. `deploy.sh` for each region: the private routing function.
4. `deploy_platform.sh`: the public API, client keys and the admin console.

At the end it prints the API address and the console address. If you did not run `create_login.sh` first, it also prints the console username and a random password. **Save the password; it is shown once.** It is safe to run again: it updates what is there, and clients and their keys are kept. Allow 15 to 30 minutes for the first run.

### `scripts/deploy.sh`

Deploys one region's routing function. This is step 1 of 2; `deploy_all.sh` runs it for you.

```bash
scripts/deploy.sh ad
scripts/deploy.sh ie --memory 3008 --weather open-meteo --contact you@example.com
```

| Parameter | Required | Default | Meaning |
|---|---|---|---|
| `<region-id>` | **yes** | | A region you have built |
| `--aws-region NAME` | no | your default | AWS Region to deploy into |
| `--memory MB` | no | 2048 | Memory of the function, 1024 to 10240 |
| `--no-keep-warm` | no | ping on | Do not ping the function every 5 minutes |
| `--reserved-concurrency N` | no | none | Sets aside N concurrent copies for this function, which also caps it at N. It costs nothing, but the copies are taken from your account's Lambda capacity, so other functions in the account can use fewer. AWS refuses it when fewer than 10 would be left unreserved, which is always the case on an account still at the starting limit of 10: ask AWS for more in Service Quotas first. |
| `--transit-url URL` | no | off | A MOTIS 2 compatible public-transport server |
| `--weather open-meteo` | no | off | Switch on weather |
| `--contact TEXT` | no | empty | E-mail or website sent to those providers |
| `--defaults` | no | | Forget the [remembered options](#options-are-remembered) of this region and use the defaults |

Creates one private Lambda function, `<prefix>-<region-id>`, and one DynamoDB table. It also creates a signing secret in `.tsroutes/` the first time (keep that folder), prepares your account for the CDK the first time, and deletes older images of the region so you do not pay to store them. Docker must be running. Nothing on the internet can reach the function until `deploy_platform.sh` has run.

Use it on its own when you want to **change the options** of one region, for example give it more memory.

### `scripts/deploy_platform.sh`

Deploys the public side: one API for all your regions, client API keys with plans, usage metering and the admin console. This is step 2 of 2; `deploy_all.sh` runs it for you.

```bash
scripts/deploy_platform.sh ad
scripts/deploy_platform.sh ie ad --budget-email you@example.com
```

| Parameter | Required | Default | Meaning |
|---|---|---|---|
| `<region-id>` | **yes**, one or more | | **Every** region the API should serve. Each must already be deployed. |
| `--aws-region NAME` | no | your default | The same AWS Region as the regions |
| `--no-domain` | no | | Use only the address AWS assigns |
| `--subdomain NAME` | no | from `config/project.json` | Serve the API at this subdomain |
| `--hosted-zone-id ID` | no | looked up by name | The Route 53 zone of your domain |
| `--budget-email ADDR` | no | no alert | E-mail for the monthly budget alert |
| `--budget-usd N` | no | 5 | The budget for that alert |
| `--no-keep-warm` | no | ping on | Do not ping the front door every 5 minutes |
| `--defaults` | no | | Forget the [remembered options](#options-are-remembered) of the public side and use the defaults |

Creates API Gateway with one usage plan per plan in `config/project.json`, the front-door function, the admin function and the platform table. If `create_login.sh` has not made a console login yet, it creates one in Parameter Store and prints the username and password once. With a domain whose DNS zone is in your account, it adds a certificate and one DNS record. Docker is not needed.

Use it on its own when you want to **change the options** of the public side, for example add a budget alert. The list of regions is not remembered: always give every region.

---

## Countries

### `scripts/new_region.sh`

Creates the settings file of a new country, `config/regions/<region-id>.json`. This is the first step of [adding a country](#pipeline-2-add-a-new-country). Nothing is downloaded, built or deployed.

```bash
scripts/new_region.sh nz --country "New Zealand" --timezone Pacific/Auckland --currency NZD
scripts/new_region.sh nz                         # asks you each question
scripts/new_region.sh --search georgia           # which downloads are there?
scripts/new_region.sh tx --country us/texas --timezone America/Chicago --currency USD --no-elevation
```

| Parameter | Required | Default | Meaning |
|---|---|---|---|
| `<region-id>` | **yes** | | Your short name for the region: 2 to 8 lowercase letters or digits, such as `nz`. It appears in function names and in handles. `platform`, `front` and `admin` are taken. |
| `--country NAME` | one of these two | | The country or area. Its map file is looked up on [download.geofabrik.de](https://download.geofabrik.de/). Give the name (`"New Zealand"`) or the id that `--search` shows (`us/texas`). |
| `--pbf-url URL` | one of these two | | Instead of `--country`: the address of any `.osm.pbf` map file. Then `--name` and `--countries` are required too. |
| `--timezone ZONE` | **yes** | | The main timezone, for example `Pacific/Auckland`. Used when a request gives a time without one. |
| `--currency CODE` | **yes** | | Three-letter currency code, for example `NZD`. Trip costs are reported in it. |
| `--name TEXT` | no | name of the download | Name shown by the API |
| `--countries CODES` | no | from the download | Two-letter country codes, comma-separated |
| `--no-elevation` | no | hill data on | Leave out hill data: a faster first build for a large country |
| `--force` | no | off | Replace the file if it already exists |
| `--search TEXT` | no | | Only list the downloads whose name contains TEXT. Creates nothing. |

With only a region id it asks four questions. When a name fits more than one download, such as `ireland`, it lists them and creates nothing; give the value from the first column.

It prints the size of the download and warns when the region looks too large for one Lambda function (10 GB). Very large countries must be split: use states or provinces as separate regions.

Trip prices in the new file are empty, so costs are reported as unknown until you fill in `tariffs`. The API never invents a price.

### `scripts/list_regions.sh`

Lists every region and where it stands. It changes nothing.

```bash
scripts/list_regions.sh
scripts/list_regions.sh --local
```

| Parameter | Required | Default | Meaning |
|---|---|---|---|
| `--local` | no | off | Do not look in AWS; show only what is on this computer. Needs no AWS account. |
| `--aws-region NAME` | no | your default | AWS Region to look in |

```
id        name                                 built  map date    size       deployed
ad        Andorra                              yes    2026-11-14  4 MB       yes
au        Australia                            no     -           -          no
ie        Ireland and Northern Ireland         yes    2026-11-14  721 MB     yes
```

The map date is the date of the OpenStreetMap data in the build on this computer. It is also what runs on AWS when the region was deployed after that build. Use it to decide whether an update is due.

### `scripts/add_region.sh`

Puts one more country on AWS, next to the ones already there.

```bash
scripts/add_region.sh ie
scripts/add_region.sh nz --memory 3008
```

| Parameter | Required | Default | Meaning |
|---|---|---|---|
| `<region-id>` | **yes** | | The new region. Needs a file `config/regions/<region-id>.json`; make one with `new_region.sh`. |
| `--aws-region NAME` | no | your default | AWS Region of the deployment |
| `--memory MB` | no | 2048 | Memory of the new routing function |
| `--weather open-meteo` | no | off | Switch on weather for the new region |
| `--transit-url URL` | no | off | Public-transport server for the new region |
| `--contact TEXT` | no | empty | Contact sent to those providers |
| `--no-keep-warm` | no | ping on | Do not ping the new function every 5 minutes |

What it does, in order:

1. `build.sh`, if the region is not built yet.
2. `deploy.sh` for the new region.
3. `deploy_platform.sh` with all deployed regions, old and new, and the options the public side was last deployed with.

Clients keep the same address and the same keys. Callers never choose a region: the front door works it out from the request. The map data of the other regions must also be on this computer, in `data/<id>/`, because their outlines are read from there. It also works for the very first region.

### `scripts/remove_region.sh`

Takes one country off AWS. The others keep running.

```bash
scripts/remove_region.sh nz
scripts/remove_region.sh nz --yes
```

| Parameter | Required | Default | Meaning |
|---|---|---|---|
| `<region-id>` | **yes** | | A region that is deployed |
| `--yes` | no | asks | Do not ask for confirmation |
| `--aws-region NAME` | no | your default | AWS Region of the deployment |

What it does, in order:

1. Asks you to type the region id to confirm.
2. `deploy_platform.sh` with the regions that remain, so the API stops sending requests to the region.
3. `destroy.sh` for the region: its function, images and route table.

Clients, their API keys and the other regions are kept. The settings file and the map data on your computer are kept too, so you can add the region again later. It refuses to remove the last region; use `destroy_all.sh` for that.

---

## Keep it up to date

Which one to use is in [Pipeline 3](#pipeline-3-keep-it-up-to-date). All three keep the [options of the last deploy](#options-are-remembered), and none of them touches clients or keys.

### `scripts/update_all.sh`

The whole update in one command: fresh maps and the current code, for everything that is deployed.

```bash
scripts/update_all.sh
scripts/update_all.sh --smoke-test <api-key>
```

| Parameter | Required | Default | Meaning |
|---|---|---|---|
| `--smoke-test KEY` | no | no test | A client's API key. When given, the live API is tested at the end, and the script fails if a call does not behave as expected. |
| `--aws-region NAME` | no | your default | AWS Region of the deployment |

What it does, in order:

1. `check.sh`: stops early if a tool or the AWS login is missing.
2. Asks AWS which regions are deployed. You do not list them.
3. `build.sh --fresh` for each region: downloads the newest map and rebuilds.
4. `deploy.sh` for each region.
5. `deploy_platform.sh` for the public side.
6. `smoke_test.sh`, only with `--smoke-test`.

Nothing is deployed until every map has been built, so a failed download changes nothing on AWS. Expect it to take as long as the first deploy.

### `scripts/update_map.sh`

Refreshes regions with the latest OpenStreetMap data. The code on AWS is updated for those regions too, because the function is packaged again.

```bash
scripts/update_map.sh ad
scripts/update_map.sh ie ad
scripts/update_map.sh --all
```

| Parameter | Required | Default | Meaning |
|---|---|---|---|
| `<region-id>` | one or more, or `--all` | | Regions that are already deployed |
| `--all` | instead of region ids | | Every region that is deployed |
| `--aws-region NAME` | no | your default | AWS Region of the deployment |

For each region in turn it runs `build.sh --fresh` and then `deploy.sh`. The public side is not deployed again; it does not need to be. Once a month is plenty for most uses.

### `scripts/update_code.sh`

Puts the code and settings on this computer onto AWS, without downloading new maps. Use it after `git pull`, or after you changed code, trip prices or plans.

```bash
scripts/update_code.sh
scripts/update_code.sh --only-platform
```

| Parameter | Required | Default | Meaning |
|---|---|---|---|
| `--only-platform` | no | off | Deploy only the public side. Enough when only plans, AWS prices, the console or the front door changed. Needs no Docker and takes a minute or two. |
| `--aws-region NAME` | no | your default | AWS Region of the deployment |

It asks AWS which regions are deployed, checks that the map data of each is on this computer, deploys each region again, then the public side. If something is missing it stops before deploying anything. If the new version changed the Python packages, run `scripts/setup.sh` first.

---

## Look after it

### `scripts/status.sh`

Shows what is deployed. It changes nothing.

```bash
scripts/status.sh
```

| Parameter | Required | Default | Meaning |
|---|---|---|---|
| `--aws-region NAME` | no | your default | AWS Region to look in |

Shows the regions, the API and console addresses, which regions the API serves, whether the console login exists, and how many client API keys there are.

### `scripts/smoke_test.sh`

Calls the API a few times and shows what came back and how long it took.

```bash
scripts/smoke_test.sh <api-key>                          # your deployment on AWS
scripts/smoke_test.sh http://127.0.0.1:8080 <api-key>    # any address
```

| Parameter | Required | Default | Meaning |
|---|---|---|---|
| `<api-key>` | **yes** | | A client's key, created in the admin console |
| `<address>` | no | looked up from your deployment | The API's address, given before the key |
| `--aws-region NAME` | no | your default | AWS Region used for that lookup |

Run it twice on AWS: the first run includes a cold start, the second shows normal speed. It ends with status 0 when every call behaved as expected.

### `scripts/logs.sh`

Shows the logs of one function.

```bash
scripts/logs.sh front
scripts/logs.sh ie --since 10m --follow
scripts/logs.sh admin --since 1d
```

| Parameter | Required | Default | Meaning |
|---|---|---|---|
| `front`, `admin` or `<region-id>` | **yes** | | Which function: the front door, the admin console, or a region's routing function |
| `--since TIME` | no | `1h` | How far back to look: `10m`, `2h`, `1d` |
| `--follow` | no | off | Keep showing new lines until you press Ctrl+C |
| `--aws-region NAME` | no | your default | AWS Region of the deployment |

### `scripts/invoke.sh`

Calls one deployed region's routing function directly, without the public API. Use it to check a region right after `deploy.sh`, or when you deploy only the regions because your own backend calls them through AWS Lambda ([how](use-the-engine.md)).

```bash
scripts/invoke.sh ad
scripts/invoke.sh ad POST /v1/routes '{"origin":{"lat":42.5063,"lon":1.5218},"destination":{"lat":42.5340,"lon":1.5807},"mode":"car","include":["geometry"]}'
scripts/invoke.sh ad GET '/v1/routes/<route-id>?include=geometry'
```

| Parameter | Required | Meaning |
|---|---|---|
| `<region-id>` | yes | A region deployed with `deploy.sh`. |
| `<method> <path>` | no | `GET` or `POST` and the endpoint, with an optional query. Default `GET /v1/coverage`. |
| `<json-body>` | no | The request body for `POST`, in single quotes. |
| `--aws-region NAME` | no | AWS Region of the deployment. |

It sends the function the same event API Gateway would send, then prints the status, the time taken, what the request used, and the answer. It exits with 1 when the function fails or answers with a status of 400 or more. Calling a function directly needs the AWS permission `lambda:InvokeFunction` on it; the function itself has no public address.

### `scripts/reset_password.sh`

Sets a new password for the admin console.

```bash
scripts/reset_password.sh
scripts/reset_password.sh --ask
scripts/reset_password.sh --username alice
```

| Parameter | Required | Default | Meaning |
|---|---|---|---|
| `--username NAME` | no | `admin` | Console username |
| `--ask` | no | off | Type the new password yourself instead of getting a random one |
| `--aws-region NAME` | no | your default | AWS Region of the deployment |

Writes a new salted password hash to Parameter Store at `/<prefix>/console-login` and prints the new password once. Everyone who was signed in is signed out. The new password works within 5 minutes.

### `scripts/destroy.sh`

Deletes one part of the deployment. It does not ask for confirmation.

```bash
scripts/destroy.sh ad            # one region
scripts/destroy.sh platform      # the public side
```

| Parameter | Required | Default | Meaning |
|---|---|---|---|
| `<region-id>` or `platform` | **yes** | | What to delete |
| `--aws-region NAME` | no | your default | AWS Region of the deployment |

A region: its function, its images and its route table. `platform`: the API, **every client API key**, usage data and the console. To take a region out of an API that keeps running, use `remove_region.sh` instead; it also tells the public side that the region is gone.

### `scripts/destroy_all.sh`

Removes the whole project from your AWS account.

```bash
scripts/destroy_all.sh
scripts/destroy_all.sh --yes --delete-login
```

| Parameter | Required | Default | Meaning |
|---|---|---|---|
| `--yes` | no | asks | Do not ask for confirmation |
| `--delete-login` | no | kept | Also delete the console login from Parameter Store |
| `--aws-region NAME` | no | your default | AWS Region of the deployment |

It lists what will be removed and asks you to type the project prefix to confirm. It deletes the public side first, then every region. Only stacks named `<prefix>-platform` or `<prefix>-<region-id>` are touched; other projects in the account are left alone. Map data on your computer is kept. Afterwards nothing from this project is charged.

---

## Recipes

| I want to | Run |
|---|---|
| Try it without AWS | `scripts/setup.sh` then `scripts/run_local.sh ad` |
| Deploy for the first time | `scripts/setup.sh`, `scripts/configure.sh`, `scripts/create_login.sh --ask`, `scripts/deploy_all.sh ad --budget-email you@example.com` |
| Choose the console's username and password | `scripts/create_login.sh --username root --ask`, before the first deploy |
| Add a country that ships with the project | `scripts/add_region.sh ie` |
| Add any other country | `scripts/new_region.sh nz --country "New Zealand" --timezone Pacific/Auckland --currency NZD`, then `scripts/add_region.sh nz` |
| Find what a country is called | `scripts/new_region.sh --search zealand` |
| Try a new country before paying for it | `scripts/run_local.sh nz` |
| See which regions are built and deployed | `scripts/list_regions.sh` |
| Remove a country | `scripts/remove_region.sh nz` |
| Update everything, monthly | `scripts/update_all.sh` |
| Get the newest map of one region | `scripts/update_map.sh ie` |
| Deploy a new version of the code after `git pull` | `scripts/setup.sh`, then `scripts/update_code.sh` |
| Change plans or AWS prices in `config/project.json` | `scripts/update_code.sh --only-platform` |
| Change trip prices in `config/regions/<id>.json` | `scripts/update_code.sh` |
| Give a region more memory | `scripts/deploy.sh ie --memory 3008` (list its other options too) |
| Add a budget alert later | `scripts/deploy_platform.sh <every region id> --budget-email you@example.com` |
| See my addresses again | `scripts/status.sh` |
| Check the deployed API works | `scripts/smoke_test.sh <api-key>` |
| I lost the console password | `scripts/reset_password.sh` |
| Something fails on AWS | `scripts/check.sh`, then `scripts/logs.sh front`, `scripts/logs.sh admin`, `scripts/logs.sh <region-id>` |
| Rebuild the API reference after changing an endpoint | `scripts/gen_docs.sh` |
| Stop paying for everything | `scripts/destroy_all.sh` |

## What the scripts leave on your computer

| Folder | What is in it | Safe to delete? |
|---|---|---|
| `.venv/` | The Python environment made by `setup.sh` | Yes; run `setup.sh` again |
| `data/<region-id>/` | Downloaded map file and built map data | Yes; run `build.sh` again. The deploy and update scripts need it for every deployed region. |
| `.tsroutes/` | One signing secret per deployed region, the [remembered options](#options-are-remembered), and optionally `aws-account`: write an account id there and every AWS script refuses to run against any other account | **Keep it.** Without the secrets, handles issued before stop working and callers must ask again. Without the options, the next deploy uses the defaults unless you give them again. |
| `.build/`, `cdk.out/` | Temporary files of a deploy | Yes |
| `update.log` | Output of a [scheduled update](#run-the-update-on-a-schedule), if you set one up | Yes |

None of these are committed to Git: `.gitignore` lists them all. A region you create with `new_region.sh` is a file in `config/regions/`, which **is** committed, so your countries travel with your copy of the project.

## Settings the scripts read from the environment

| Variable | Meaning |
|---|---|
| `AWS_PROFILE` | Which AWS account profile to use, when you have several |
| `AWS_REGION` | AWS Region, when you do not pass `--aws-region` |
| `PYTHON` | Use this Python instead of `.venv/bin/python` |
| `TSROUTES_STATE_DIR` | Where to keep the signing secrets and remembered options instead of `.tsroutes/` |
| `TSROUTES_GEOFABRIK_INDEX` | Address or file of the list of map downloads used by `new_region.sh`, instead of the one on download.geofabrik.de |

## The Python tools behind the scripts

The shell scripts are thin wrappers. You can call the tools directly if you prefer.

| Tool | Wrapped by | What it does |
|---|---|---|
| `scripts/build_region.py` | `build.sh` | Builds a region's map data |
| `scripts/new_region.py` | `new_region.sh` | Looks up a map download and writes a region's settings file |
| `scripts/local_platform.py` | `run_local.sh` | Local API, keys and console |
| `scripts/local_server.py` | `run_local.sh --no-keys` | Local routing API only, with no keys |
| `scripts/console_login.py` | `create_login.sh`, `deploy_platform.sh`, `reset_password.sh` | Creates or resets the console login in Parameter Store |
| `scripts/smoke_test.py` | `smoke_test.sh` | Calls an API address and times the answers |
| `scripts/gen_api_reference.py`, `scripts/gen_openapi.py` | `gen_docs.sh` | Rebuild `docs/api-reference.md` and `api/openapi.json` |
| `scripts/_common.sh` | every shell script | Shared helpers. Not run on its own. |

## How the scripts were tested

Each script is run by the automated tests in a throw-away copy of the project, with stand-ins for `aws`, `cdk` and `docker`, using the old version of bash that macOS ships. The tests check the commands each script would send to AWS, the order of the steps, that options are remembered, and that mistakes stop early with a useful message.

Run for real while writing them: `setup.sh`, `check.sh --local`, `build.sh`, `run_local.sh`, `test.sh`, `gen_docs.sh`, `list_regions.sh --local`, and `new_region.sh` against the live list of downloads on download.geofabrik.de. The scripts that talk to AWS have **not** been run against a real AWS account by the author.
