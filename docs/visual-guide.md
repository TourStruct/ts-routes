# Visual guide

TourStruct Routes in pictures. Each diagram answers one question. Read them top to bottom, or jump to the one you need.

GitHub draws these diagrams automatically. In VS Code, install the extension "Markdown Preview Mermaid Support" if the preview shows code instead of pictures.

| # | Question | Diagram |
|---|---|---|
| 1 | Who and what is involved? | [Context](#1-context-who-and-what-is-involved) |
| 2 | How does it all tie together? | [Big picture](#2-big-picture-two-worlds) |
| 3 | What runs on AWS? | [AWS parts](#3-what-runs-on-aws) |
| 4 | What is inside the functions? | [Code map](#4-inside-the-functions-the-code-map) |
| 5 | What runs on my computer to build a map? | [Build pipeline](#5-local-pipeline-building-the-map-data) |
| 6 | How do I test before deploying? | [Local test](#6-local-pipeline-testing-on-your-computer) |
| 7 | What happens when I deploy? | [Deploy pipeline](#7-deploy-pipeline-from-your-computer-to-aws) |
| 8 | What happens when a client calls the API? | [Find a place](#8-request-find-a-place), [plan a journey](#9-request-plan-a-journey), [route details](#10-request-get-the-details-of-a-route) |
| 9 | Why is the first call slow? | [Cold and warm](#11-cold-start-warm-start-and-the-keep-warm-ping) |
| 10 | What happens when something is wrong? | [Errors](#12-who-says-no-and-when) |
| 11 | How do several countries work, and how do I add one? | [Front door](#13-several-countries-behind-one-address), [adding a country](#adding-a-country) |
| 12 | How do the optional extras plug in? | [Extras](#14-optional-extras-public-transport-and-weather) |
| 13 | What is a handle? | [Handles](#15-what-is-inside-a-location-handle), [route life](#16-the-life-of-a-stored-route) |
| 14 | How is the best option chosen? | [Ranking](#17-how-the-best-option-is-chosen) |
| 15 | How do I keep the maps and the code up to date? | [Update pipeline](#18-keeping-it-up-to-date) |
| 16 | Where does the money go? | [Costs](#19-where-the-money-goes) |
| 17 | How do clients and API keys work? | [Clients and keys](#20-clients-plans-and-keys), [key life](#21-the-life-of-an-api-key), [replacing a key](#22-replacing-a-key-without-downtime) |
| 18 | How do I know what each client costs? | [Usage and cost](#23-how-usage-and-cost-per-client-are-counted) |
| 19 | How is the admin console protected? | [Sign-in](#24-signing-in-to-the-admin-console) |
| 20 | How are things named, and where does my domain come in? | [Names and address](#25-names-and-your-own-address) |

How to read the arrows:

- A solid arrow is something that always happens.
- A dotted arrow is optional, or happens only sometimes.
- In sequence diagrams, time runs from top to bottom. A solid arrow is a call; a dashed arrow is the answer coming back.

---

## 1. Context: who and what is involved

The box in the middle is this project. Everything else is a person or an outside system it talks to.

```mermaid
flowchart LR
    dev["You, the developer<br/>build maps and deploy"]
    admin["You, the admin<br/>manage clients and keys"]
    appa["Client A's app<br/>has its own API key"]
    appb["Client B's app<br/>has its own API key"]
    bot["A chatbot, later"]

    subgraph system["TourStruct Routes, in your AWS account"]
        api["Journey-planning API<br/>routes.tourstruct.net/v1"]
        console["Admin console<br/>routes.tourstruct.net/admin"]
    end

    osm["OpenStreetMap map files<br/>download.geofabrik.de"]
    dem["Elevation tiles<br/>used at build time only"]
    transit["Public-transport server<br/>MOTIS, optional"]
    weather["Weather service<br/>Open-Meteo, optional"]

    osm -->|"map file"| dev
    dem -->|"heights"| dev
    dev ==>|"deploys with the AWS CDK"| system
    admin -->|"signs in"| console
    console -->|"creates and retires keys"| api
    appa -->|"HTTPS + key A"| api
    appb -->|"HTTPS + key B"| api
    bot -.->|"HTTPS + its own key"| api
    api -.->|"timetable questions"| transit
    api -.->|"forecast"| weather
```

---

## 2. Big picture: two worlds

Heavy work happens once, on your computer, for free. AWS only answers requests, and only charges while it does. Each step is one script; `deploy_all.sh` runs steps 1, 3 and 4 in one go. Every script and its parameters are listed in [scripts.md](./scripts.md).

```mermaid
flowchart LR
    geofabrik["OpenStreetMap file"]
    users["Client apps"]
    you["You, the admin"]

    subgraph laptop["Your computer: free"]
        direction TB
        s1["Step 1<br/>build.sh<br/>make the map data"]
        s2["Step 2<br/>run_local.sh and test.sh<br/>test it"]
        s3["Step 3<br/>deploy.sh<br/>one routing function per region"]
        s4["Step 4<br/>deploy_platform.sh<br/>public API, keys, console"]
        s1 --> s2 --> s3 --> s4
    end

    subgraph cloud["AWS: pay per request"]
        direction TB
        a1["API Gateway<br/>checks each client's key"]
        a2["Front-door function<br/>forwards and counts"]
        a3["Region function<br/>engine + code + map data"]
        a4["Admin console function"]
        a1 --> a2 --> a3
        a1 --> a4
    end

    geofabrik --> s1
    s3 ==>|"function package"| a3
    s4 ==>|"API, plans, console"| a1
    users -->|"requests with a key"| a1
    you -->|"console login"| a1
```

---

## 3. What runs on AWS

Nothing here is a server that stays on: no ECS, no EC2. Every name starts with the project prefix, `tsroutes`.

```mermaid
flowchart TB
    caller["Client app"]
    adminuser["Admin"]

    subgraph aws["Your AWS account"]
        dns["Route 53 record + certificate<br/>routes.tourstruct.net"]
        gw["API Gateway 'tsroutes'<br/>checks API key, daily quota, rate limit"]
        plans["Usage plans and API keys<br/>tsroutes-starter, -standard, -pro"]

        front["Front-door function<br/>tsroutes-front"]
        adminfn["Admin function<br/>tsroutes-admin"]

        subgraph fn["Region function tsroutes-REGION, private"]
            code["API code"]
            valhalla["Valhalla routing engine"]
            tiles[("tiles.tar<br/>road network")]
            placesdb[("places.sqlite<br/>place names")]
        end

        routes[("Route table<br/>route records, kept 24 hours")]
        platform[("Platform table 'tsroutes-platform'<br/>clients, usage per key per day")]
        ssm[("Parameter Store<br/>/tsroutes/console-login")]
        ecr[("ECR<br/>stores the region function package")]
        rules["EventBridge rules<br/>keep warm, retire keys hourly"]
    end

    caller -->|"1. HTTPS + API key"| dns --> gw
    adminuser -->|"console login"| dns
    gw --- plans
    gw -->|"2. /v1 with a valid key"| front
    gw -->|"/admin"| adminfn
    front -->|"3. invoke the right region"| code
    code --> valhalla --> tiles
    code --> placesdb
    code -->|"4. save or load a route"| routes
    front -->|"5. add usage for the key"| platform
    adminfn -->|"clients and reports"| platform
    adminfn -->|"read login"| ssm
    adminfn -->|"create, switch off, delete keys"| plans
    ecr -.->|"package loaded on a cold start"| fn
    rules -.-> front
    rules -.-> adminfn
```

---

## 4. Inside the functions: the code map

Each box is one file. The routing code lives in `src/tsroutes/`, the public side in `src/tsroutes/platform/`.

The region function. A request enters on the left and flows to the right:

```mermaid
flowchart LR
    event(["Request from the front door"])
    lh["lambda_handler.py<br/>entry point,<br/>reports what was used"]
    apipy["api.py<br/>finds the endpoint,<br/>checks the input,<br/>remembers answers for a minute"]
    models["models.py<br/>what a valid request looks like"]
    service["service.py<br/>one method per endpoint"]
    handles["handles.py<br/>signs and checks handles"]
    engine["engine.py<br/>talks to Valhalla"]
    places["places.py<br/>searches places"]
    decision["decision.py<br/>prices and ranking"]
    store["store.py<br/>saves and loads routes"]
    transit["transit.py<br/>optional"]
    weather["weather.py<br/>optional"]
    v[("Valhalla + tiles.tar")]
    p[("places.sqlite")]
    d[("Route table")]

    event --> lh --> apipy --> service
    apipy --> models
    service --> handles
    service --> engine --> v
    service --> places --> p
    service --> decision
    service --> store --> d
    service -.-> transit
    service -.-> weather
```

The front door and the admin console:

```mermaid
flowchart LR
    gwv1(["API Gateway /v1"])
    gwadmin(["API Gateway /admin"])
    frontpy["front.py<br/>forwards the request,<br/>adds up what it used"]
    router["router.py<br/>which region?"]
    regionfn(["Region functions"])
    adminpy["admin.py<br/>console page and its API"]
    html["console.html<br/>the page itself"]
    clients["clients.py<br/>clients, replace and retire keys"]
    keys["keys.py<br/>talks to API Gateway"]
    authpy["auth.py<br/>password check, sessions"]
    pricing["pricing.py<br/>usage into cost"]
    table["table.py"]
    t[("Platform table")]
    apigw[("API Gateway keys and plans")]
    ssm[("Parameter Store")]

    gwv1 --> frontpy --> router --> regionfn
    frontpy --> table
    gwadmin --> adminpy
    adminpy --> html
    adminpy --> clients --> keys --> apigw
    adminpy --> authpy --> ssm
    adminpy --> pricing
    clients --> table
    adminpy --> table --> t
```

Who is allowed to work things out:

```mermaid
flowchart LR
    caller["Caller: app or chatbot<br/>asks and shows answers<br/>never calculates"]
    apicode["API code<br/>checks, translates, stores<br/>never searches the road network"]
    eng["Valhalla<br/>every route, distance and travel time"]
    dec["Decision code<br/>every price, sum and ranking"]

    caller -->|"question"| apicode
    apicode -->|"find a route"| eng
    apicode -->|"price and rank"| dec
    eng -->|"facts"| apicode
    dec -->|"order and reasons"| apicode
    apicode -->|"answer"| caller
```

---

## 5. Local pipeline: building the map data

One command, run on your computer. Cylinders are files. The example builds Ireland (`ie`).

```mermaid
flowchart TD
    cfg[("config/regions/ie.json<br/>region settings")]
    start(["scripts/build.sh ie"])
    dl["1. Download the map file<br/>from pbf_url, if not already there"]
    pbf[("data/ie/ie.osm.pbf")]
    box["2. Read the bounding box<br/>and the date of the map"]
    elev{"elevation is true<br/>in the region file?"}
    demdl["3. Download elevation tiles<br/>valhalla_build_elevation"]
    admins["4. Build admin areas<br/>valhalla_build_admins<br/>which side to drive on, country rules"]
    net["5. Build the road network<br/>valhalla_build_tiles"]
    tar["6. Pack it into one file<br/>valhalla_build_extract"]
    tilesf[("data/ie/tiles.tar")]
    placesb["7. Build the place index<br/>places_build.py"]
    placesf[("data/ie/places.sqlite")]
    man["8. Write the manifest"]
    manf[("data/ie/manifest.json<br/>region, bounding box,<br/>data version, sizes")]

    cfg --> start --> dl --> pbf --> box --> elev
    elev -->|"yes"| demdl --> admins
    elev -->|"no"| admins
    admins --> net --> tar --> tilesf
    tilesf --> placesb
    pbf -.->|"read again"| placesb
    placesb --> placesf --> man --> manf
```

What you have afterwards:

```mermaid
flowchart LR
    subgraph out["data/ie/"]
        t[("tiles.tar<br/>road network<br/>579 MB for Ireland")]
        p[("places.sqlite<br/>place index<br/>142 MB for Ireland")]
        m[("manifest.json<br/>what was built, and when")]
    end
    t --> img["These three files<br/>go into the Lambda function"]
    p --> img
    m --> img
```

---

## 6. Local pipeline: testing on your computer

`local_platform.py` runs everything on your computer. The code is the same as on AWS; only the outside services are replaced by stand-ins held in memory.

```mermaid
flowchart LR
    subgraph awsside["On AWS"]
        g1["API Gateway keys and plans"]
        g2["DynamoDB tables"]
        g3["Parameter Store login"]
    end
    subgraph local["On your computer"]
        l1["Keys kept in memory"]
        l2["Tables kept in memory"]
        l3["Password printed at start"]
    end
    same["Same code:<br/>front door, admin console,<br/>region function, Valhalla"]
    g1 -.->|"replaced by"| l1
    g2 -.->|"replaced by"| l2
    g3 -.->|"replaced by"| l3
    same --- local
    same --- awsside
```

```mermaid
sequenceDiagram
    autonumber
    actor Dev as You
    participant Srv as local_platform.py
    participant Con as Admin console in your browser
    participant Test as smoke_test.py
    participant Core as Front door + region code + Valhalla

    Dev->>Srv: scripts/run_local.sh ad
    Srv-->>Dev: console address and password
    Dev->>Con: sign in, create a client
    Con-->>Dev: the client's API key, shown once
    Dev->>Test: scripts/smoke_test.sh http://127.0.0.1:8080 KEY
    loop each check
        Test->>Srv: HTTP request with the key
        Srv->>Srv: is the key valid and under its quota?
        Srv->>Core: same code as on AWS
        Core-->>Srv: JSON answer, usage recorded for the key
        Srv-->>Test: status + JSON
    end
    Test-->>Dev: All calls behaved as expected
    Dev->>Con: refresh the dashboard
    Con-->>Dev: requests, cache hits and cost for that client
```

The automated tests skip the web server and call the code directly:

```mermaid
flowchart LR
    pytest(["pytest"])
    unit["Unit tests<br/>handles, prices, ranking,<br/>passwords, sessions, cost"]
    e2e["End-to-end tests<br/>real Valhalla on data/ad"]
    plat["Platform tests<br/>keys, replace, suspend,<br/>metering, admin API"]
    infra["Deployment tests<br/>build the CDK stacks in memory"]
    fake[("Simulated DynamoDB,<br/>API Gateway, Parameter Store")]
    real[("data/ad/tiles.tar<br/>data/ad/places.sqlite")]
    tmpl["CloudFormation templates<br/>checked: key required, quotas,<br/>least privilege, no ECS or EC2"]

    pytest --> unit
    pytest --> e2e --> real
    pytest --> plat --> fake
    plat --> real
    pytest --> infra --> tmpl
```

---

## 7. Deploy pipeline: from your computer to AWS

Two commands. The first deploys a region's routing function. The second deploys the public side in front of all your regions. `scripts/deploy_all.sh` runs both for you, after building any region that is not built yet.

Before the first deploy, `scripts/create_login.sh` stores the admin console's username and password hash in Parameter Store. If you skip it, command 2 creates a login for you.

Command 1, once per region:

```mermaid
sequenceDiagram
    autonumber
    actor Dev as You
    participant Sh as scripts/deploy.sh
    participant Cdk as cdk + infra/app.py
    participant Dock as Docker on your computer
    participant Ecr as ECR
    participant Cfn as CloudFormation
    participant Res as AWS resources

    Dev->>Sh: scripts/deploy.sh ie
    Sh->>Sh: check tools, AWS login, region data
    Sh->>Sh: create the handle secret, first time only
    opt first deploy in this AWS account
        Sh->>Cdk: cdk bootstrap
        Cdk->>Cfn: create CDKToolkit, a bucket and a package store
    end
    Sh->>Cdk: cdk deploy tsroutes-ie
    Cdk->>Cdk: staging.py copies code and data to .build/image-ie
    Cdk->>Cdk: stacks.py becomes a CloudFormation template
    Cdk->>Dock: build the image from infra/Dockerfile
    Dock-->>Cdk: image with engine, code and map data
    Cdk->>Ecr: push the image
    Cdk->>Cfn: create or update stack tsroutes-ie
    Cfn->>Res: private function tsroutes-ie, route table, ping rule
    Sh->>Ecr: delete older images of this region
    Sh-->>Dev: done, now run deploy_platform.sh
```

Command 2, once, and again whenever you add a region:

```mermaid
sequenceDiagram
    autonumber
    actor Dev as You
    participant Sh as scripts/deploy_platform.sh
    participant R53 as Route 53
    participant Ssm as Parameter Store
    participant Cdk as cdk + infra/app.py
    participant Cfn as CloudFormation
    participant Res as AWS resources

    Dev->>Sh: scripts/deploy_platform.sh ie ad
    Sh->>Res: do functions tsroutes-ie and tsroutes-ad exist?
    Sh->>R53: is there a DNS zone for tourstruct.net?
    R53-->>Sh: zone id, or nothing
    opt no console login yet, because create_login.sh was not run
        Sh->>Ssm: store username + password hash, encrypted
        Sh-->>Dev: username and password, shown once
    end
    Sh->>Cdk: cdk deploy tsroutes-platform
    Cdk->>Cfn: create or update the stack
    Cfn->>Res: API, usage plans, front door, admin console, platform table
    opt DNS zone was found
        Cfn->>Res: certificate, custom domain, DNS record routes.tourstruct.net
    end
    Cfn-->>Cdk: outputs
    Sh-->>Dev: API address, console address, login
```

What ends up inside the region function's image:

```mermaid
flowchart TB
    subgraph image["Lambda container image, built from infra/Dockerfile"]
        direction TB
        l1["Layer 1: AWS base image for Python 3.13"]
        l2["Layer 2: Python packages<br/>pyvalhalla, pydantic, tzfpy"]
        l3["Layer 3: map data<br/>tiles.tar, places.sqlite, manifest.json, region.json"]
        l4["Layer 4: API code<br/>src/tsroutes"]
        l1 --> l2 --> l3 --> l4
    end
    note1["Code is last, so a code change<br/>re-uploads only the small top layer"]
    l4 -.-> note1
```

---

## 8. Request: find a place

`POST /v1/locations/resolve`. Nothing about the place is stored: the handle that comes back carries the coordinates itself.

```mermaid
sequenceDiagram
    autonumber
    participant App as Client app
    participant GW as API Gateway
    participant Front as Front door
    participant Fn as Region function tsroutes-ie
    participant DB as places.sqlite inside the function
    participant PT as Platform table

    App->>GW: POST /v1/locations/resolve, query Galway, x-api-key
    GW->>GW: key known? under quota and rate limit?
    GW->>Front: invoke, with the id of the key
    Front->>Front: no handle or point in the request, so ask every region
    Front->>Fn: invoke
    Fn->>DB: full-text search for galway
    DB-->>Fn: matching places
    Fn->>Fn: score, sort, sign a location_id for each
    Fn-->>Front: candidates + what the request used
    Front->>PT: add 1 request to this key's usage today
    Front-->>GW: candidates + needs_disambiguation
    GW-->>App: 200 JSON
```

---

## 9. Request: plan a journey

`POST /v1/journeys/plan`. This is the main call. The engine is asked once per travel mode; the decision code then prices and ranks.

```mermaid
sequenceDiagram
    autonumber
    participant App as Client app
    participant GW as API Gateway
    participant Front as Front door
    participant Svc as Region function
    participant Eng as Valhalla engine
    participant Dec as decision.py
    participant DDB as Route table
    participant PT as Platform table

    App->>GW: POST /v1/journeys/plan with origin, destination, preferences
    GW->>GW: check the client's API key and plan limits
    GW->>Front: invoke
    Front->>Front: which region? read it from the handles or coordinates
    Front->>Svc: invoke that region's function
    Svc->>Svc: validate input, check handle signatures
    alt same question already answered this minute
        Svc->>Svc: take the answer from memory
    else new question
        loop walk, bicycle, car, taxi
            Svc->>Eng: route for this mode, with settings from the preferences
            Eng-->>Svc: distance, time, toll and ferry flags
            Svc->>DDB: save a small route record, one write
        end
        Svc->>Svc: leave out walks over 90 min and rides over 120 min
        Svc->>Dec: price each option, apply hard rules, rank
        Dec-->>Svc: order, reason codes, removed options
    end
    Svc-->>Front: answer + what was used: time, writes, cache hit or miss
    Front->>PT: add to this key's usage today, one write
    Front-->>GW: JSON answer
    GW-->>App: 200 JSON
```

---

## 10. Request: get the details of a route

`GET /v1/routes/{route_id}`. The steps and the line were never stored. The function runs the saved request through the engine again, which takes milliseconds.

```mermaid
sequenceDiagram
    autonumber
    participant App
    participant Fn as Lambda service.py
    participant DDB as DynamoDB
    participant Eng as Valhalla engine

    App->>Fn: GET /v1/routes/rt_ie_abc with include=maneuvers,geometry
    Fn->>DDB: get the record for this route_id
    alt record missing or older than 24 hours
        DDB-->>Fn: nothing
        Fn-->>App: 410 ROUTE_EXPIRED
    else map data was rebuilt since
        DDB-->>Fn: record with an old data version
        Fn-->>App: 410 ROUTE_EXPIRED
    else record is current
        DDB-->>Fn: summary + the original engine request
        Fn->>Eng: run that request again
        Eng-->>Fn: the same route, with steps and line
        Fn-->>App: 200 legs, maneuvers, geometry
    end
```

---

## 11. Cold start, warm start and the keep-warm ping

AWS keeps a copy of the function ready for a while after a request. With no copy ready, the first call has to wait for one to start.

```mermaid
sequenceDiagram
    participant Ping as EventBridge, every 5 min
    participant App
    participant GW as API Gateway
    participant L as Lambda service
    participant Fn as A copy of the function

    Note over L,Fn: Cold start. No copy is ready.
    App->>GW: request
    GW->>L: invoke
    L->>Fn: start a copy and load the image
    Fn->>Fn: load the code, read settings, open tiles.tar
    Fn-->>App: answer, slow this one time

    Note over L,Fn: Warm. The copy is still there.
    App->>GW: request
    GW->>Fn: invoke
    Fn-->>App: answer, fast

    Note over Ping,Fn: The ping stops the copy from being thrown away.
    Ping->>Fn: warm ping
    Fn-->>Ping: still ready
```

---

## 12. Who says no, and when

Some requests are stopped at the door by API Gateway, so the function never runs. The rest are refused by the function with a clear reason.

```mermaid
sequenceDiagram
    participant App
    participant GW as API Gateway
    participant Fn as Lambda function

    App->>GW: request without the x-api-key header
    GW-->>App: 403 FORBIDDEN
    App->>GW: one request more than the daily quota
    GW-->>App: 429 RATE_LIMITED
    Note over GW,Fn: Above here the function never runs.

    App->>GW: body with a wrong field
    GW->>Fn: invoke
    Fn-->>App: 400 INVALID_INPUT, names the field
    App->>GW: a location_id that was made up
    GW->>Fn: invoke
    Fn-->>App: 404 UNKNOWN_HANDLE
    App->>GW: a point outside the region
    GW->>Fn: invoke
    Fn-->>App: 422 OUT_OF_COVERAGE
    App->>GW: public transport, but no provider set up
    GW->>Fn: invoke
    Fn-->>App: 422 MODE_NOT_AVAILABLE
```

Which check catches what:

```mermaid
flowchart TD
    r(["Request arrives"])

    subgraph gate["Checked by API Gateway. The function does not run."]
        k{"API key present<br/>and valid?"}
        q{"Under the daily quota<br/>and rate limit?"}
        e403["403 FORBIDDEN"]
        e429["429 RATE_LIMITED"]
    end

    subgraph func["Checked by the function"]
        v{"Body has the<br/>right shape?"}
        h{"Handles carry a<br/>valid signature?"}
        c{"Points inside<br/>the region?"}
        e{"Engine finds<br/>a route?"}
        e400["400 INVALID_INPUT"]
        e404["404 UNKNOWN_HANDLE"]
        e422["422 OUT_OF_COVERAGE"]
        e404b["404 NO_ROUTE_FOUND"]
        ok["200 with the answer"]
    end

    r --> k
    k -->|"no"| e403
    k -->|"yes"| q
    q -->|"no"| e429
    q -->|"yes"| v
    v -->|"no"| e400
    v -->|"yes"| h
    h -->|"no"| e404
    h -->|"yes"| c
    c -->|"no"| e422
    c -->|"yes"| e
    e -->|"no"| e404b
    e -->|"yes"| ok
```

---

## 13. Several countries behind one address

Each country is its own private function. The front door works out which one a request belongs to, so the caller never has to choose.

```mermaid
flowchart LR
    app["Client app"] --> gw["API Gateway<br/>one address"] --> front["Front door<br/>tsroutes-front"]
    front -->|"handles start with loc_ie_ or rt_ie_"| ie["tsroutes-ie<br/>Ireland data"]
    front -->|"coordinates fall inside Andorra"| ad["tsroutes-ad<br/>Andorra data"]
    ie --> ddb1[("Route table for ie")]
    ad --> ddb2[("Route table for ad")]
    front --> pt[("Platform table<br/>usage per key")]
```

```mermaid
sequenceDiagram
    participant App as Client app
    participant GW as API Gateway
    participant R as Front door
    participant IE as tsroutes-ie
    participant AD as tsroutes-ad

    Note over App,AD: Case 1. The handles name the region.
    App->>GW: POST /v1/routes with two loc_ie_ handles
    GW->>R: invoke
    R->>R: both handles say region ie
    R->>IE: invoke with the same request
    IE-->>R: answer
    R-->>App: answer, unchanged

    Note over App,AD: Case 2. A place search with no hint goes to every region.
    App->>GW: POST /v1/locations/resolve, query Ordino
    GW->>R: invoke
    par ask every region at the same time
        R->>IE: search
        IE-->>R: candidates
    and
        R->>AD: search
        AD-->>R: candidates
    end
    R->>R: merge, best match first
    R-->>App: merged candidates

    Note over App,AD: Case 3. A trip cannot cross between regions.
    App->>GW: origin in ie, destination in ad
    GW->>R: invoke
    R-->>App: 422 CROSS_REGION_NOT_SUPPORTED
```

### Adding a country

Two commands: `scripts/new_region.sh nz --country "New Zealand" --timezone Pacific/Auckland --currency NZD`, then `scripts/add_region.sh nz`. Clients keep the same address and the same keys.

```mermaid
sequenceDiagram
    autonumber
    actor Dev as You
    participant New as new_region.sh
    participant Geo as download.geofabrik.de
    participant Add as add_region.sh
    participant Build as build.sh, on your computer
    participant Dep as deploy.sh
    participant Plat as deploy_platform.sh
    participant Aws as AWS

    Dev->>New: nz, country New Zealand, timezone, currency
    New->>Geo: which map file belongs to New Zealand?
    Geo-->>New: address of the file
    New-->>Dev: config/regions/nz.json written, nothing downloaded yet
    Dev->>Add: scripts/add_region.sh nz
    Add->>Aws: which regions are deployed?
    Aws-->>Add: ie, ad
    Add->>Build: build nz
    Build->>Geo: download the map file
    Build-->>Add: data/nz: road network, place index
    Add->>Dep: deploy nz
    Dep->>Aws: new private function tsroutes-nz and its route table
    Add->>Plat: deploy the public side for ie, ad, nz
    Plat->>Aws: front door now knows the outline of nz
    Add-->>Dev: done, same address, same client keys
```

`scripts/remove_region.sh nz` does the reverse: the public side is deployed without the region first, then the region's function is deleted.

---

## 14. Optional extras: public transport and weather

Both are off unless you switch them on when deploying. When off, the API says so instead of guessing.

```mermaid
sequenceDiagram
    participant Svc as service.py
    participant T as MOTIS server, optional
    participant W as Open-Meteo, optional
    participant DDB as DynamoDB

    alt a public-transport server is configured
        Svc->>T: GET /api/v6/plan with from, to, time
        T-->>Svc: itineraries
        Svc->>DDB: save the full itinerary, it cannot be recomputed
    else none configured
        Svc->>Svc: report transit as NOT_CONFIGURED
    end

    opt weather is switched on
        Svc->>DDB: is the forecast for this area and day cached?
        alt not cached
            DDB-->>Svc: no
            Svc->>W: hourly forecast
            W-->>Svc: temperature, rain, wind
            Svc->>DDB: cache it for 1 hour
        else cached
            DDB-->>Svc: forecast
        end
        Svc->>Svc: add a rain penalty to walking and cycling
    end
```

---

## 15. What is inside a location handle

A `location_id` is not a database key. It is the coordinates plus a signature, written as text. That is why nobody, including a chatbot, can make one up.

```mermaid
flowchart LR
    subgraph h["Example shape: loc_ie_mfrggzdfmztwq2lknnwg2"]
        direction LR
        p1["loc<br/>this is a place"]
        p2["ie<br/>the region"]
        p3["coordinates<br/>8 bytes"]
        p4["signature<br/>5 bytes"]
        p1 --- p2 --- p3 --- p4
    end

    secret["Secret known only<br/>to your deployment"]
    check{"Does the signature<br/>match the coordinates?"}
    use["The function reads the coordinates<br/>straight from the handle.<br/>No database lookup."]
    rej["404 UNKNOWN_HANDLE"]

    secret -->|"used to sign and to check"| check
    p3 --> check
    p4 --> check
    check -->|"yes"| use
    check -->|"no"| rej
```

A `route_id` works differently. It is a fingerprint of the request, and the record behind it lives in DynamoDB:

```mermaid
flowchart LR
    req["The exact engine request<br/>+ travel mode + time"]
    ver["Map data version"]
    sec["Deployment secret"]
    fp["Fingerprint"]
    rid["rt_ie_ + 20 characters"]
    rec[("DynamoDB record<br/>summary + engine request<br/>under 1 KB")]

    req --> fp
    ver --> fp
    sec --> fp
    fp --> rid
    rid -->|"is the key of"| rec
    same["Same question asked twice"] -.->|"gives the same route_id"| rid
```

---

## 16. The life of a stored route

```mermaid
stateDiagram-v2
    [*] --> Stored: route computed, small record written
    Stored --> Stored: details requested, engine recomputes them
    Stored --> Expired: 24 hours pass
    Stored --> Expired: map data rebuilt and redeployed
    Expired --> [*]: DynamoDB deletes the record

    note right of Expired
        The caller gets 410 ROUTE_EXPIRED
        and simply asks for the route again.
    end note
```

---

## 17. How the best option is chosen

All of this is plain arithmetic in `decision.py`. The caller never ranks anything itself.

```mermaid
flowchart TD
    c["Candidate routes<br/>one per travel mode, from the engine"]
    cost["Price each one<br/>using the tariffs in your region file"]
    known{"Is the price known?"}
    unknown["Price is reported as unknown<br/>caveat COST_UNKNOWN or COST_PARTIAL"]
    hard{"Does it break a hard rule?<br/>avoid, limits, excluded modes"}
    ex["Removed<br/>listed with the rule it broke"]
    score["Score in generalized minutes<br/>travel time<br/>+ walking x 2<br/>+ cycling x 1.5<br/>+ waiting x 1.5<br/>+ 8 per transfer<br/>+ cost turned into minutes<br/>+ minutes in rain"]
    sort["Sort, lowest score first"]
    reasons["Attach reason codes<br/>FASTEST, CHEAPEST, LEAST_WALKING"]
    out["Ranked options"]

    c --> cost --> known
    known -->|"yes"| hard
    known -->|"no"| unknown --> hard
    hard -->|"yes"| ex
    hard -->|"no"| score --> sort --> reasons --> out
```

Soft preferences change the weights. Hard rules remove options.

```mermaid
flowchart LR
    subgraph soft["Soft: change the weights"]
        f["fastest<br/>all weights 1, money ignored"]
        ch["cheapest<br/>money counts about 3 times more"]
        lw["least_walking<br/>walking x 5"]
        ft["fewest_transfers<br/>20 per transfer"]
        pt["public_transport_preferred<br/>car and taxi x 1.5"]
        cy["cycling_preferred<br/>cycling x 0.8"]
    end
    subgraph hardr["Hard: remove options"]
        av["avoid<br/>tolls, ferries, motorways, unpaved, stairs"]
        li["limits<br/>max walk, transfers, duration, cost"]
        exm["exclude_modes"]
    end
    soft --> order["A different order"]
    hardr --> fewer["Fewer options"]
```

---

## 18. Keeping it up to date

Two things go out of date: the map, because OpenStreetMap changes every day, and the code, when you pull a new version or change prices or plans. `scripts/update_all.sh` updates both, for everything that is deployed.

```mermaid
flowchart TD
    you(["scripts/update_all.sh<br/>on your computer"])
    check["check.sh<br/>tools and AWS login"]
    find["Ask AWS which regions are deployed"]
    build["For each region: build.sh --fresh<br/>download the newest map, rebuild"]
    ok{"Every map built?"}
    stop(["Stop. Nothing on AWS was changed."])
    deploy["For each region: deploy.sh<br/>new function image, new data version,<br/>same options as the last deploy"]
    old["Older images are deleted from ECR<br/>so storage does not grow"]
    platform["deploy_platform.sh<br/>same options as the last deploy"]
    done(["Up to date.<br/>Clients, keys and the address are unchanged."])

    you --> check --> find --> build --> ok
    ok -->|"no"| stop
    ok -->|"yes"| deploy --> platform --> done
    deploy --> old
```

When only one thing changed, a smaller script does less work:

```mermaid
flowchart LR
    q{"What changed?"}
    all["update_all.sh<br/>maps + regions + public side"]
    map["update_map.sh ie, or --all<br/>maps + those regions"]
    code["update_code.sh<br/>regions + public side, no download"]
    plat["update_code.sh --only-platform<br/>public side only, no Docker"]

    q -->|"everything, or not sure"| all
    q -->|"only the map"| map
    q -->|"code, or trip prices"| code
    q -->|"plans, AWS prices, the console"| plat
```

What a caller sees when the map of a region is replaced:

```mermaid
sequenceDiagram
    participant App as Client app
    participant Fn as Region function
    participant DB as Route table

    Note over Fn: before the update, data version 2026-10-01
    App->>Fn: POST /v1/routes
    Fn->>DB: store the route under rt_ie_abc, with its data version
    Fn-->>App: route_id rt_ie_abc
    Note over Fn: update_map.sh ie, data version 2026-11-01
    App->>Fn: GET /v1/routes/rt_ie_abc
    Fn->>DB: read rt_ie_abc
    Fn-->>App: 410 ROUTE_EXPIRED, made on an older map
    App->>Fn: POST /v1/routes, the same question again
    Fn-->>App: a new route_id, on the new map
```

The update runs on your computer, because building a map needs more memory and time than a Lambda function has. How to start it on a schedule is in [scripts.md](./scripts.md#run-the-update-on-a-schedule).

---

## 19. Where the money goes

The split of about 8 US dollars per million requests. These are approximate list prices; check the AWS pricing pages. The admin console shows the same split for each client, from what that client really used.

```mermaid
pie showData
    title Cost of 1 million requests, in US dollars, approximate
    "API Gateway" : 3.50
    "Lambda compute, routing engine" : 2.70
    "DynamoDB writes, routes and usage" : 1.25
    "Lambda invocations" : 0.40
    "Lambda compute, front door" : 0.40
```

What is charged, and when:

```mermaid
flowchart LR
    subgraph free["Costs nothing"]
        f1["Request with an unknown or retired key"]
        f2["Request over the client's quota"]
        f3["Nobody calling the API"]
    end
    subgraph idle["Fixed, small"]
        i4["ECR storage: about 10 cents per GB per month"]
    end
    subgraph busy["Per accepted request"]
        b1["API Gateway: per request"]
        b2["Lambda: per call and per millisecond"]
        b3["DynamoDB: one write per route, one per request for usage"]
    end
    guard["Plan limits per client<br/>+ a cap on the whole API<br/>+ optional budget e-mail"]
    guard --> busy
```

---

## 20. Clients, plans and keys

A client is one customer. It has one plan and one or more keys. API Gateway holds the real keys and enforces the plan.

```mermaid
flowchart TB
    subgraph console["What you see in the admin console"]
        c1["Client: Acme Travel<br/>plan: pro"]
        c2["Client: Globex<br/>plan: starter"]
    end
    subgraph gateway["What API Gateway holds"]
        p1["Usage plan tsroutes-pro<br/>100,000 a day, 20 a second"]
        p2["Usage plan tsroutes-starter<br/>1,000 a day, 2 a second"]
        k1["Key ...Y5hS, active"]
        k2["Key ...sWIM, retiring"]
        k3["Key ...q81Z, active"]
    end
    subgraph table["What the platform table holds"]
        r1["Client record:<br/>name, plan, status,<br/>last four characters of each key"]
        r2["Usage record per key per day:<br/>requests, cache hits, errors,<br/>function time, database writes"]
    end
    c1 --> k1
    c1 --> k2
    c2 --> k3
    k1 --- p1
    k2 --- p1
    k3 --- p2
    c1 -.-> r1
    k1 -.-> r2
    k2 -.-> r2
```

---

## 21. The life of an API key

A key is never edited. It is created, used, and retired.

```mermaid
stateDiagram-v2
    [*] --> Active: client created, or key replaced
    Active --> Retiring: replaced, with a grace period
    Active --> Retired: replaced immediately, or Retire now
    Retiring --> Retired: grace period over, hourly check
    Retiring --> Retired: Retire now
    Active --> SwitchedOff: client suspended
    SwitchedOff --> Active: client resumed
    Retired --> [*]

    note right of Retiring
        Still works. The client has
        time to switch to the new key.
    end note
    note right of Retired
        Deleted from API Gateway.
        Requests get 403 FORBIDDEN.
    end note
```

---

## 22. Replacing a key without downtime

The admin creates the new key first. Both keys work during the grace period, so the client can switch when it suits them.

```mermaid
sequenceDiagram
    autonumber
    actor Admin
    participant Con as Admin console
    participant Fn as Admin function
    participant GW as API Gateway
    participant PT as Platform table
    actor Client as Client's developer
    participant App as Client app

    Admin->>Con: Replace API key, old key stops in 7 days
    Con->>Fn: POST /admin/api/clients/ID/rotate
    Fn->>GW: create a new key in the client's plan
    GW-->>Fn: new key value
    Fn->>PT: old key marked retiring with a date, new key active
    Fn-->>Con: the new key, shown once
    Admin->>Client: send the new key over a safe channel
    Note over App,GW: During the 7 days both keys work.
    App->>GW: request with the old key
    GW-->>App: 200
    Client->>App: switch to the new key
    App->>GW: request with the new key
    GW-->>App: 200
    Note over Fn,GW: Every hour the platform looks for keys whose date has passed.
    Fn->>GW: delete the old key
    Fn->>PT: old key marked retired
    App->>GW: request with the old key
    GW-->>App: 403 FORBIDDEN
```

If a key has leaked, choose "Immediately" instead. The old key is then deleted in the same moment the new one is created, and there is no grace period.

---

## 23. How usage and cost per client are counted

Every accepted request adds a few numbers to the key's record for the day. The console turns those numbers into a cost.

```mermaid
sequenceDiagram
    autonumber
    participant App as Client app
    participant GW as API Gateway
    participant Front as Front door
    participant Region as Region function
    participant PT as Platform table

    App->>GW: request with key K
    GW->>Front: invoke, and say which key was used
    Front->>Region: forward the request
    Region-->>Front: answer + report: time used, memory, database writes, cache hit or miss
    Front->>Front: add its own time and memory
    Front->>PT: add to the record of key K for today
    Front-->>App: answer
```

```mermaid
flowchart LR
    subgraph counted["Counted for each key, each day"]
        n1["requests"]
        n2["function time x memory<br/>front door and region"]
        n3["functions called"]
        n4["database writes and reads"]
        n5["answers served from memory"]
    end
    prices["Prices from config/project.json"]
    calc["pricing.py<br/>multiply and add"]
    subgraph shown["Shown in the console"]
        o1["Estimated cost per client"]
        o2["Cost per 1,000 requests"]
        o3["Split by AWS service"]
        o4["Cache hit rate"]
    end
    n1 --> calc
    n2 --> calc
    n3 --> calc
    n4 --> calc
    prices --> calc
    calc --> o1
    calc --> o2
    calc --> o3
    n5 --> o4
```

What is in the estimate and what is not:

```mermaid
flowchart LR
    subgraph incl["Included, per client"]
        a["API Gateway requests"]
        b["Lambda calls and compute"]
        c["DynamoDB writes and reads"]
    end
    subgraph excl["Not included"]
        d["The free tier<br/>so real bills are often lower"]
        e["Shared costs:<br/>image storage, pings, logs"]
        f["Requests rejected at the door<br/>they cost nothing"]
    end
```

---

## 24. Signing in to the admin console

The password is never stored. Parameter Store holds a salted hash, encrypted.

```mermaid
sequenceDiagram
    autonumber
    actor Admin
    participant Con as Console page
    participant GW as API Gateway
    participant Fn as Admin function
    participant Ssm as Parameter Store
    participant PT as Platform table

    Admin->>Con: username and password
    Con->>GW: POST /admin/api/login
    GW->>GW: at most 5 console requests a second
    GW->>Fn: invoke
    Fn->>PT: failed attempts from this address?
    alt 8 or more failures in 15 minutes
        Fn-->>Con: 429 locked out
    else allowed to try
        Fn->>Ssm: read the login record, encrypted
        Ssm-->>Fn: username, password hash, session secret
        Fn->>Fn: hash the typed password and compare
        alt wrong
            Fn->>PT: count one more failure
            Fn-->>Con: 401 wrong username or password
        else right
            Fn-->>Con: session token, valid 8 hours
        end
    end
    Con->>GW: every later call carries the token
    GW->>Fn: invoke
    Fn->>Fn: token signed by us and not expired?
    Fn-->>Con: data, or 401 sign in again
```

Where the login comes from:

```mermaid
flowchart LR
    tool["create_login.sh<br/>run by you before the first deploy<br/>(reset_password.sh for a new password)"]
    gen["You type a password,<br/>or a random one is made<br/>and printed once"]
    hash["Salted scrypt hash<br/>+ new session secret"]
    ssm[("Parameter Store<br/>/tsroutes/console-login<br/>encrypted SecureString")]
    fn["Admin function<br/>the only reader"]
    tool --> gen --> hash --> ssm --> fn
    reset["A reset changes the session secret,<br/>which signs everyone out"]
    hash -.-> reset
```

---

## 25. Names and your own address

One file names everything. The prefix keeps this project apart from others in the same AWS account.

```mermaid
flowchart LR
    cfg[("config/project.json<br/>slug: tsroutes<br/>domain: tourstruct.net<br/>subdomain: routes")]
    subgraph names["Every name starts with the prefix"]
        s1["Stacks<br/>tsroutes-ie, tsroutes-platform"]
        s2["Functions<br/>tsroutes-ie, tsroutes-front, tsroutes-admin"]
        s3["Table<br/>tsroutes-platform"]
        s4["Usage plans and keys<br/>tsroutes-pro, tsroutes-acme-1"]
        s5["Console login<br/>/tsroutes/console-login"]
    end
    addr["Address<br/>routes.tourstruct.net"]
    cfg --> names
    cfg --> addr
```

How `routes.tourstruct.net` reaches the API:

```mermaid
flowchart LR
    client["Client app"] -->|"looks up routes.tourstruct.net"| r53["Route 53 zone tourstruct.net<br/>one record added: routes"]
    r53 --> custom["API Gateway custom domain<br/>routes.tourstruct.net"]
    cert["Certificate from AWS Certificate Manager<br/>free, renewed by AWS"] --- custom
    custom --> api["API 'tsroutes', stage prod"]
    api --> v1["/v1/...  the API"]
    api --> adm["/admin  the console"]
    other["Other records in tourstruct.net<br/>are not touched"] -.- r53
```

If the DNS zone is not in this AWS account, the deploy still works and the API is reached at the address AWS assigns.

---

More detail in words: [how it works](./architecture.md), [deploy guide](./deploy-aws.md), [admin console](./admin-console.md), [API reference](./api-reference.md).
