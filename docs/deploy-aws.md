# Deploy to AWS, step by step

This guide takes you from nothing to a working API on AWS. It assumes you have never deployed anything to AWS before. Allow about an hour the first time.

**What you will end up with:**

- an API at `https://routes.tourstruct.net/v1/...` that answers routing questions,
- an admin console at `https://routes.tourstruct.net/admin` where you create clients and their API keys and watch usage and cost,
- a bill of about 10 cents a month when nobody uses it.

**What AWS services are used:**

| Service | Role | Charged how |
|---|---|---|
| Amazon API Gateway | The public address. Checks each client's API key, daily quota and rate limit. | Per request |
| AWS Lambda | Three kinds of function: the front door, the admin console, and one routing function per region | Per request and per millisecond |
| Amazon DynamoDB | Route handles (kept 24 hours), clients, and usage per key per day | Per read and write |
| Amazon ECR | Stores the routing function's package | About 10 cents per GB per month |
| Parameter Store (Systems Manager) | Holds the console login, encrypted | Free |
| Route 53 and Certificate Manager | Your own address and its HTTPS certificate | The certificate is free; the DNS zone you already have |

**No ECS. No EC2. No Fargate. No load balancer. No private network.** Nothing is switched on all day.

**Deployment tool:** the AWS CDK. The resources are described in Python in `infra/stacks.py`, and shell scripts run the CDK for you.

**One script per activity.** Every step below is one short command. Each script explains itself with `--help`, and [scripts.md](./scripts.md) lists them all with every parameter. If you already have the tools and an AWS login, the whole guide comes down to four lines:

```bash
scripts/setup.sh                                          # get this computer ready
scripts/configure.sh                                      # your project name and prefix
scripts/create_login.sh --ask                             # your admin console username and password
scripts/deploy_all.sh ad --budget-email you@example.com   # build and deploy
```

The steps below do the same thing one piece at a time, so you can see what happens.

**Everything is prefixed.** Every stack, function, table and parameter starts with `tsroutes` (from `config/project.json`), so this project does not collide with anything else in the same AWS account.

To see the build and deploy steps as diagrams, open the [visual guide](./visual-guide.md#5-local-pipeline-building-the-map-data).

A note on the word *container*: Lambda accepts its code as a zip file (up to 250 MB) or as a *container image* (up to 10 GB). Map data for a country is bigger than 250 MB, so the routing function uses the container image format. It is only a packaging format. The function still runs on Lambda and is billed as Lambda. Docker is used on your computer to build that package, and for nothing else.

---

## Step 1. Install the tools

You need six things on your computer.

| Tool | What it is for | Check it works |
|---|---|---|
| Python 3.12 or newer | Builds the map data, runs the tests | `python3 --version` |
| Git | Gets the code | `git --version` |
| Docker Desktop | Builds the routing function's package | `docker info` |
| AWS CLI | Talks to your AWS account | `aws --version` |
| Node.js 22 or newer | Needed by the AWS CDK | `node --version` |
| AWS CDK | Creates the AWS resources | `cdk --version` |

Where to get them:

- Docker Desktop: <https://www.docker.com/products/docker-desktop/>. Start it after installing. It must be running whenever you deploy a region.
- AWS CLI: <https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html>
- Node.js: <https://nodejs.org/>
- AWS CDK: after installing Node.js, run `npm install -g aws-cdk`

The **AWS CDK** (Cloud Development Kit) lets you describe AWS resources in ordinary code instead of clicking through the console. This project describes its resources in Python, in `infra/stacks.py`. The `cdk` command reads that file and creates everything for you.

On Windows, use WSL (Windows Subsystem for Linux) and run every command in this guide inside it.

Your computer also needs free memory and disk for the map build. As a guide, building Ireland (a 418 MB map file) took 3.5 minutes on a 16 GB laptop. Have at least 8 GB of memory and 5 times the map file's size in free disk space.

## Step 2. Connect the tools to your AWS account

1. Create an AWS account at <https://aws.amazon.com/> if you do not have one.
2. In the AWS console, open **IAM** and create a user for yourself. Do not use the root account for daily work. For a personal learning account, attaching the `AdministratorAccess` policy is the simplest choice.
3. Create an **access key** for that user (IAM → Users → your user → Security credentials → Create access key → Command Line Interface).
4. On your computer run:

   ```bash
   aws configure
   ```

   Paste the access key and secret key. For **Default region name**, choose the AWS Region closest to your users, for example `ap-southeast-2` (Sydney), `eu-west-1` (Ireland) or `us-east-1` (Virginia). For output format, type `json`.

5. Check it worked:

   ```bash
   aws sts get-caller-identity
   ```

   You should see your account number.

Keep the access key private. Never put it in your code or in Git.

## Step 3. Get the code and install it

```bash
git clone https://github.com/TourStruct/ts-routes.git
cd ts-routes

scripts/setup.sh
scripts/check.sh
```

`scripts/setup.sh` creates a private folder, `.venv/`, for this project's Python packages and installs them. The scripts find that folder by themselves, so there is nothing to switch on when you open a new terminal.

`scripts/check.sh` checks every tool from step 1 and your AWS login from step 2. Each line says `ok` or `MISSING` with how to fix it. Carry on when it reports that everything is there.

## Step 4. Check the project settings

`config/project.json` is the one place that names things. If this is your own copy of the project, give it your own name first:

```bash
scripts/configure.sh                                                     # asks you each question
scripts/configure.sh --name "Acme Routes" --slug acmeroutes --no-domain   # or all in one line
```

It changes `name`, `slug`, `domain` and `subdomain` in the file, which looks like this:

```json
{
  "name": "TourStruct Routes",
  "slug": "tsroutes",
  "domain": "tourstruct.net",
  "subdomain": "routes",
  "plans": { "starter": {...}, "standard": {...}, "pro": {...} },
  "prices_usd": { ... }
}
```

| Setting | What it does |
|---|---|
| `name` | Shown in the admin console |
| `slug` | The prefix on every AWS resource: stacks `tsroutes-ie` and `tsroutes-platform`, functions `tsroutes-front` and `tsroutes-admin`, table `tsroutes-platform`, parameter `/tsroutes/console-login`. Choose it before the first deploy and do not change it afterwards. |
| `domain`, `subdomain` | The API is served at `https://<subdomain>.<domain>` |
| `plans` | Daily quota and rate limit a client can be given |
| `prices_usd` | AWS prices used for the cost estimates in the console. Adjust them to your AWS Region if you want closer numbers. |

## Step 5. Create the admin console login

The admin console is the web page where you create clients and their API keys. It has one login. Choose it now:

```bash
scripts/create_login.sh --ask                    # username "admin"; you type the password, twice
scripts/create_login.sh --username root --ask    # or choose the username as well
scripts/create_login.sh                          # or get a strong random password, printed once
```

The script stores the login in your AWS account, in **Systems Manager Parameter Store**, at `/tsroutes/console-login` (your prefix instead of `tsroutes` if you changed it). The parameter is encrypted.

| Stored in Parameter Store | Not stored anywhere |
|---|---|
| The username | The password itself |
| A salted hash of the password | |
| A secret used to sign console sessions | |

A *hash* is a one-way scramble: the console can check a password against it, but nobody can turn it back into the password. That is why the password cannot be shown again later. **Write it down now**, ideally in a password manager.

- This login is for this project's console only. It is **not** the root user of your AWS account, and it gives no access to AWS.
- Running the script again does nothing when a login exists. To change the password later, use `scripts/reset_password.sh`.
- If you skip this step, step 9 creates the login `admin` with a random password and prints it once.
- Parameter Store charges nothing for this.

## Step 6. Choose and build your region

A **region** is one country (or a few neighbouring ones) with its own map data. Region files live in `config/regions/`. Three are included:

| Id | Region | Notes |
|---|---|---|
| `ad` | Andorra | Tiny. Good for a first test. Builds in seconds. |
| `ie` | Ireland and Northern Ireland | Built and measured while making this project. |
| `au` | Australia | Ready to use, but not yet built or measured. |

For any other country, one command creates the region file for you. It looks up the country's map file on <https://download.geofabrik.de/>:

```bash
scripts/new_region.sh nz --country "New Zealand" --timezone Pacific/Auckland --currency NZD
scripts/new_region.sh --search zealand       # not sure what the country is called there?
```

`scripts/list_regions.sh --local` shows every region and whether it is built.

Build it:

```bash
scripts/build.sh ad
```

This downloads the map file, builds the road network and the place index, and writes them to `data/ad/`. Nothing is uploaded yet and nothing costs money.

> For a large country, create the region with `--no-elevation` (or set `"elevation": false` in the region file) for your first build. Elevation needs many extra downloads. You can switch it on later.

## Step 7. Test on your computer first

```bash
scripts/run_local.sh ad
```

It prints an address and a password. Leave it running, then:

1. Open `http://127.0.0.1:8080/admin` and sign in.
2. Go to **Clients**, press **New client**, and copy the API key it shows.
3. In a second terminal:

   ```bash
   scripts/smoke_test.sh http://127.0.0.1:8080 <the API key>
   ```

You should see a list of `ok` lines ending with `All calls behaved as expected.` Refresh the console: the requests and their estimated cost now show against your client. Press Ctrl+C in the first terminal to stop.

If this works, the same code and data will run on AWS.

## Step 8. Deploy the region

Make sure Docker Desktop is running, then:

```bash
scripts/deploy.sh ad
```

What the script does, in order:

1. Checks that Docker, the AWS CLI and the CDK are ready.
2. Checks that the region is built.
3. Creates a random secret for signing handles and saves it in `.tsroutes/` (do not delete that folder).
4. Prepares your AWS account for the CDK. This runs `cdk bootstrap` once; it creates a storage bucket and a package store that the CDK needs.
5. Runs `cdk deploy`: builds the function's package with Docker, uploads it and creates the function and its route table.
6. Deletes older packages of this region, so you do not keep paying to store them.

The first deploy takes 5 to 15 minutes, mostly uploading. The function it creates, `tsroutes-ad`, is **private**: nothing on the internet can reach it yet.

Options you can add:

| Option | What it does | Default |
|---|---|---|
| `--memory 2048` | Memory for the function in MB. More memory also means a faster processor. | 2048 |
| `--no-keep-warm` | Stop the 5-minute ping that keeps the function ready | Ping is on |
| `--aws-region eu-west-1` | Deploy somewhere other than your default Region | Your default |
| `--weather open-meteo` | Switch on weather | Off |
| `--transit-url https://...` | Switch on public transport through a MOTIS server | Off |
| `--contact you@example.com` | Contact address sent to the weather and transit providers | Empty |

## Step 9. Deploy the public side

```bash
scripts/deploy_platform.sh ad --budget-email you@example.com
```

List **every** region you have deployed, for example `scripts/deploy_platform.sh ie ad`. Docker is not needed for this step.

What the script does, in order:

1. Checks that each region's function exists.
2. Looks for the DNS zone of your domain in Route 53.
3. Looks for the console login in Parameter Store. If you skipped step 5, it creates the login `admin` with a random password and prints it.
4. Runs `cdk deploy` for the stack `tsroutes-platform`: the API, the plans, the front door, the admin console, and your own address with its certificate.

At the end you see:

```
  API for clients:  https://routes.tourstruct.net
  Admin console:    https://routes.tourstruct.net/admin
  AWS address:      https://abc123.execute-api.ap-southeast-2.amazonaws.com/prod
```

You sign in to the admin console with the login from step 5. If you skipped that step, a username and a random password are printed here too. **Save that password now.** It is shown once and stored nowhere. If you lose it: `scripts/reset_password.sh`.

The options you give here are remembered for later deploys and updates; see [Options are remembered](./scripts.md#options-are-remembered).

Options you can add:

| Option | What it does | Default |
|---|---|---|
| `--budget-email you@example.com` | E-mails you when your AWS bill for the month passes the budget | No alert |
| `--budget-usd 5` | The budget for that alert | 5 |
| `--no-domain` | Use only the address AWS assigns | Your domain is used if its DNS zone is found |
| `--subdomain NAME` | Serve the API at `NAME.tourstruct.net` instead | `routes` |
| `--hosted-zone-id ID` | Tell the script which Route 53 zone to use | Looked up by name |
| `--no-keep-warm` | Stop the 5-minute ping of the front door | Ping is on |
| `--aws-region eu-west-1` | Must be the same Region as your regions | Your default |

### Your own domain

The script serves the API at `https://routes.tourstruct.net` when the DNS zone for `tourstruct.net` is a **Route 53 hosted zone in the same AWS account**. It then:

- asks AWS Certificate Manager for a free HTTPS certificate for `routes.tourstruct.net` and proves ownership with a DNS record (this can add a few minutes to the first deploy),
- adds one DNS record, `routes.tourstruct.net`, pointing at the API.

It touches nothing else in the zone, so other projects under `tourstruct.net` are not affected.

If the script says the zone is not in this account, the deploy still succeeds and the API works at the AWS address. To use your own name you then have two choices:

| Choice | How |
|---|---|
| Move or delegate DNS to Route 53 | Create a hosted zone for `tourstruct.net` in this account, point the domain's name servers at it, and run the script again |
| Keep DNS where it is | Run with `--no-domain`, then in the API Gateway console add a custom domain name with a certificate you request yourself, and create a CNAME record at your DNS provider pointing to the target API Gateway shows |

## Step 10. Create your first client and test

1. Open the admin console address and sign in with the login from step 5.
2. **Clients → New client.** Give it a name and a plan. Copy the API key; it is shown once.
3. Test from your computer:

   ```bash
   curl -H "x-api-key: YOUR_KEY" https://routes.tourstruct.net/v1/coverage
   scripts/smoke_test.sh YOUR_KEY
   ```

   The smoke test finds your API's address by itself. `scripts/status.sh` shows the addresses again at any time.

Run the smoke test twice. The first run includes a *cold start*: AWS has to load the functions before they can answer, so the first call is slow. The second run shows normal speed. These are the real numbers for your deployment; the timings in the documentation come from a laptop.

Your clients call the API the same way, each with their own key in the `x-api-key` header. The [API reference](./api-reference.md) lists every endpoint. What you can do in the console is described in [admin-console.md](./admin-console.md).

Tell clients not to put their key in a web page or a mobile app where anyone can read it. They should call the API from their own backend.

## Step 11. Keep the bill small

Four things protect you:

1. **Bad keys cost nothing.** API Gateway rejects unknown or retired keys before any function runs.
2. **Daily quota per client.** Each key stops for the day when its plan's quota is used up.
3. **Rate limit per client**, and a cap of 100 requests a second on the whole API.
4. **Budget alert.** With `--budget-email`, AWS e-mails you when your monthly bill passes 80% of the budget. The first time, AWS sends a confirmation e-mail; click the link in it.

What you pay for, roughly (US list prices, check the AWS pricing pages):

| Requests per month | Rough bill |
|---|---|
| None | About 10 cents (storing the package) |
| 10,000 | Under 50 cents |
| 100,000 | About 1 dollar |
| 1,000,000 | About 8 to 10 dollars |

New AWS accounts also get free allowances that cover most of this in the first year. The console's dashboard shows the estimate per client.

## Step 12. Keep it up to date

Two things go out of date: the **map**, because OpenStreetMap changes every day, and the **code**, when you pull a new version of the project or change prices or plans. One command updates both, for everything you have deployed:

```bash
scripts/update_all.sh
```

What it does, in order:

1. Checks the tools and the AWS login.
2. Asks AWS which regions are deployed. You do not have to list them.
3. Downloads the newest map file for each region and rebuilds it on your computer.
4. Deploys each region: new map, current code.
5. Deploys the public side.

Nothing is deployed until every map has been built, so a failed download changes nothing on AWS. Add `--smoke-test <an API key>` and it also tests the live API at the end. Once a month is plenty for most apps.

When only one thing changed, a smaller script is quicker:

| You changed | Run |
|---|---|
| Nothing; you just want a newer map | `scripts/update_map.sh ad`, or `scripts/update_map.sh --all` |
| You pulled a new version of the project (`git pull`) | `scripts/setup.sh`, then `scripts/update_code.sh` |
| Routing code in `src/tsroutes/`, or trip prices in `config/regions/<id>.json` | `scripts/update_code.sh` |
| The console, the front door, plans or AWS prices in `config/project.json` | `scripts/update_code.sh --only-platform` |
| The options of one region, such as its memory | `scripts/deploy.sh <id> --memory 3008` |
| Several of these, or you are not sure | `scripts/update_all.sh` |

What does not change in any update:

- Clients, their API keys, quotas and usage numbers.
- The address of the API.
- The options you deployed with. The scripts remember them (memory, weather, budget alert, domain) in the folder `.tsroutes/` and use them again. Keep that folder.

What callers notice: routes created before a map update answer `ROUTE_EXPIRED`; the caller simply asks again.

To see how old each map is, run `scripts/list_regions.sh`. To start the update automatically once a month, see [Run the update on a schedule](./scripts.md#run-the-update-on-a-schedule). The update runs on your computer, because building a map needs more memory and time than a Lambda function has.

## Step 13. Add another country

Two commands. The first writes a small settings file; the second builds and deploys.

```bash
scripts/new_region.sh nz --country "New Zealand" --timezone Pacific/Auckland --currency NZD
scripts/add_region.sh nz
```

| Command | What it does |
|---|---|
| `scripts/new_region.sh` | Looks up the map file of the country on download.geofabrik.de and writes `config/regions/nz.json`. With only the id (`scripts/new_region.sh nz`) it asks you the questions. Skip it for `ie` and `au`, which already have a file. |
| `scripts/run_local.sh nz` | Optional. Builds the region and runs it on your computer, so you can try it before it costs anything. |
| `scripts/add_region.sh` | Builds the region if needed, deploys its routing function, then deploys the public side again with every region, old and new. |

Clients keep the same address and the same keys. The front door sends each request to the right country by itself.

The region id (`nz`) is your own short name: 2 to 8 lowercase letters or digits. `new_region.sh` prints the size of the map download and warns when the area looks too large for one Lambda function; a very large country must be split into states or provinces, each its own region. A new region has no trip prices until you fill in `tariffs` in its file.

To take a country off AWS again while the others keep running:

```bash
scripts/remove_region.sh nz
```

## Step 14. Remove everything

```bash
scripts/destroy_all.sh                  # lists what will go, then asks you to type the prefix to confirm
scripts/destroy_all.sh --delete-login   # also removes the console login from Parameter Store
```

It removes the public side first (the API, every client key, usage data, the console) and then every region. Only this project's stacks are touched; anything else in the account is left alone. To remove one part only, use `scripts/destroy.sh ad` or `scripts/destroy.sh platform`.

After that, nothing is charged. One harmless leftover stays: the one-time CDK preparation (a stack named `CDKToolkit`, which costs nothing while empty).

## What gets created in your account

Region stack `tsroutes-<region>`:

| Resource | Name | Purpose |
|---|---|---|
| Lambda function | `tsroutes-<region>` | Routing engine, map data and API code. Private. |
| DynamoDB table | Created by the stack | Route handles, deleted automatically after 24 hours |
| EventBridge rule | Created by the stack | The 5-minute keep-warm ping |
| CloudWatch log group | `/aws/lambda/tsroutes-<region>` | Logs, kept one month |

Platform stack `tsroutes-platform`:

| Resource | Name | Purpose |
|---|---|---|
| API Gateway REST API | `tsroutes` | Public address, stage `prod` |
| Usage plans | `tsroutes-starter`, `tsroutes-standard`, `tsroutes-pro` | Quota and rate limit per key |
| API keys | `tsroutes-<client>-<n>` | One or more per client. Created from the console, not by the stack. |
| Lambda function | `tsroutes-front` | Front door: forwards requests, records usage |
| Lambda function | `tsroutes-admin` | Admin console and its API |
| DynamoDB table | `tsroutes-platform` | Clients, usage per key per day |
| EventBridge rules | Created by the stack | Hourly: retire keys whose grace period ended. Every 5 minutes: keep the front door warm. |
| Certificate, custom domain, DNS record | `routes.tourstruct.net` | Only when the DNS zone is in this account |
| Budget | `tsroutes-monthly` | Only with `--budget-email` |

Outside the stacks:

| Resource | Name | Purpose |
|---|---|---|
| Parameter Store parameter | `/tsroutes/console-login` | Console login, encrypted. Created by `scripts/create_login.sh` (step 5), or by the first deploy if you skipped it. |
| ECR repository | Created once by `cdk bootstrap` | Stores the routing function's package |

All stack resources are described in `infra/stacks.py`. To see the exact CloudFormation templates without deploying anything, run `cdk synth -c region=ad` or `cdk synth -c platform=ad`.

## When something goes wrong

Start with `scripts/check.sh`. It tests the tools and the AWS login and says how to fix what is missing. `scripts/status.sh` shows what is deployed.

| What you see | Likely cause | What to do |
|---|---|---|
| `Docker is installed but not running` | Docker Desktop is closed | Start it, wait until it says it is running, try again |
| `AWS credentials are not set up` | `aws configure` was not done, or the key was deleted | Repeat step 2 |
| `AWS CDK CLI not found` | The CDK is not installed | `npm install -g aws-cdk` |
| `Python packages are missing` | The project's packages are not installed | `scripts/setup.sh` |
| `This stack uses assets, so the toolkit stack must be deployed` | The one-time CDK preparation did not run in this AWS Region | `cdk bootstrap` |
| `data/<id>/tiles.tar is missing` | The region is not built | Run `scripts/build.sh <id>` |
| `config/regions/<id>.json does not exist` | The country has no settings file yet | Run `scripts/new_region.sh <id> --country NAME --timezone ZONE --currency CODE` |
| `'ireland' matches 2 downloads` | The name fits more than one map download | Give `--country` the value in the first column of the list that was printed |
| `data/<id>/manifest.json is missing on this computer` | A region is deployed, but its map data is not on this computer | Run `scripts/build.sh <id>`; updates and adding a region need the data of every deployed region |
| `Console login already exists` | `create_login.sh` was run before | Nothing to do. For a new password: `scripts/reset_password.sh` |
| An update switched an option off | The folder `.tsroutes/` was deleted, or the deploy was run from another computer | Deploy once more with the options: `scripts/deploy.sh <id> --memory ...` |
| `Function tsroutes-<id> does not exist` | The platform was deployed before the region | Run `scripts/deploy.sh <id>` first |
| The build stops or the computer freezes | Not enough memory for that country | Close other programs, or build a smaller region first |
| `FORBIDDEN` from the API | The `x-api-key` header is missing, or the key was retired or suspended | Check the key in the console; replace it if needed |
| `RATE_LIMITED` | The client's daily quota is used up, or requests came too fast | Wait, or give the client a bigger plan in the console |
| Console says `Wrong username or password` | Wrong login, or a password reset less than 5 minutes ago | Wait 5 minutes after a reset; otherwise `scripts/reset_password.sh` |
| Console says `Too many failed sign-ins` | 8 wrong attempts from your address | Wait 15 minutes |
| The platform deploy waits a long time at the certificate | AWS is checking that you own the domain | Normal for a few minutes. If it never finishes, the DNS zone found is not the one the domain really uses. |
| `routes.tourstruct.net` does not open, the AWS address does | DNS has not spread yet, or the zone is not the live one | Wait a few minutes; check the domain's name servers |
| The first request takes several seconds | Cold start | Normal. Keep the 5-minute pings on. Raising `--memory` also helps. |
| `Task timed out` in the logs | The function ran out of time or memory | Deploy the region with `--memory 3008` |
| The deploy fails on memory size | New AWS accounts can have a lower Lambda memory limit | Deploy with `--memory 1024`, or ask AWS to raise the limit |
| `image size exceeds the limit` | The region is larger than 10 GB | Split it into smaller regions |
| `exec format error` in the logs | The package was built for a different processor type | Deploy from the same computer each time |
| `UNKNOWN_HANDLE` for handles that used to work | The `.tsroutes/` folder was deleted, so a new secret was created | Nothing is broken. Callers ask for the places again. |

To read a function's logs:

```bash
scripts/logs.sh ad --follow        # a region's routing function
scripts/logs.sh front --follow     # the front door
scripts/logs.sh admin --since 1d   # the admin console, the last day
```

## What has and has not been tried

The code, the map builds, the API, the client keys and the admin console were tested on a laptop with the real routing engine. The CDK stacks synthesise into valid templates, automated tests check their contents, and every script (deploy, update, add and remove a country, create the console login) was run against stand-in tools. **A real deployment to AWS was not made while writing this project.** In particular, the package was not built with Docker (Docker was not available on that machine), and the custom domain, certificate and DNS record were not created on real AWS. If a step in this guide fails for you, the error message and the table above are the place to start, and the fix is likely to be small.
