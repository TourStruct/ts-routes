# Admin console

The admin console is a web page for the person who runs the platform. It answers three questions:

1. **Who may use the API?** Create clients and give each one its own API key.
2. **How do I take a key away and give a new one?** Replace, retire or suspend keys.
3. **What does each client cost me?** See requests, cache hits, errors and estimated cost per client.

It lives at `https://routes.tourstruct.net/admin` after you deploy, and at `http://127.0.0.1:8080/admin` when you run `scripts/run_local.sh ad` on your computer.

Diagrams of everything on this page are in the [visual guide](./visual-guide.md#20-clients-plans-and-keys).

## Signing in

The console has one login: a username and a password. You create it yourself, before the first deploy:

```bash
scripts/create_login.sh --ask                    # username "admin"; you type the password
scripts/create_login.sh --username root --ask    # or choose the username too
scripts/create_login.sh                          # or get a strong random password, printed once
```

If you skip that, the first deploy creates the login `admin` with a random password and prints it **once**. The login belongs to this console only. It is not the root user of your AWS account and gives no access to AWS.

| | |
|---|---|
| Who creates it | You, with `scripts/create_login.sh`. It never overwrites a login that exists. |
| Where the login is stored | AWS Systems Manager Parameter Store, at `/tsroutes/console-login` (`/<your prefix>/console-login`), as an encrypted `SecureString` |
| What is stored | The username, a salted hash of the password, and a secret for signing sessions. The password itself is not stored anywhere, so it cannot be read back. Write it down when you create it. |
| Session length | 8 hours, then you sign in again |
| Wrong password | After 8 failed attempts from one address, that address is locked out for 15 minutes |
| Forgot the password | `scripts/reset_password.sh` prints a new one and signs everyone out |
| Choose your own password | `scripts/reset_password.sh --ask` |
| Different username | `scripts/reset_password.sh --username alice` |

There is one admin account. Share it only with people who should be able to create and retire keys.

## The pages

### Dashboard

Pick a range: today, 7 days, 30 days or 90 days. Days are counted in UTC.

| Card | What it means |
|---|---|
| Requests received | Requests that arrived with a valid key. Requests with a bad key are stopped by API Gateway and are not counted (they also cost nothing). |
| Served from cache | Requests answered from memory because the same question was asked earlier in the same minute. These use no engine time and write nothing to the database. |
| Errors | Caller errors (4xx: bad input, place not found, outside the region) and server errors (5xx) |
| Average response | Time from the front door receiving the request to the answer being ready |
| Estimated cost | What these requests cost you in AWS charges, from list prices |
| Cost per 1,000 requests | The estimated cost divided by the number of requests, times 1,000 |

Below the cards:

- **Requests per day**: blue is all requests, green the part served from cache, red the errors.
- **Cost and usage by client**: one row per client. Click a row to open the client.
- **Where the money goes**: the estimate split by AWS service.
- **Endpoint** and **Region**: which parts of the API are used.

### Clients

A **client** is one customer of your API: an app, a website, a partner. Each has a plan and at least one key.

| Action | What happens |
|---|---|
| **New client** | Creates the client and its first API key. The key is shown **once**. Copy it and send it to the client over a safe channel. |
| **Replace API key** | Creates a new key and shows it once. You choose when the current key stops: immediately, in 24 hours, in 7 days or in 30 days. During that time both keys work, so the client can switch without downtime. |
| **Retire now** (on one key) | That key stops working at once and cannot be brought back. |
| **Suspend client** | All keys of the client stop working. Nothing is deleted. **Resume client** switches them back on. |
| **Change plan** | Moves the client's keys to another plan. The new limits apply straight away. |
| **Delete client** | Retires every key for good. The usage history stays, so old reports remain correct. |

Which one to use:

| Situation | Do this |
|---|---|
| A key was leaked or posted publicly | Replace API key → **Immediately** |
| Routine rotation every few months | Replace API key → **In 7 days**, send the new key, done |
| A customer has not paid | Suspend client |
| A customer left | Delete client |
| A customer lost their key | Replace API key. A lost key cannot be shown again: only its last four characters are kept. |

A key in its grace period is marked `retiring`. Once an hour the platform checks for keys whose time is up and retires them.

### Plans and prices

Shows the plans and the prices used for cost estimates. Both come from `config/project.json` and change when you run `scripts/deploy_platform.sh` again.

```json
"plans": {
  "starter":  {"requests_per_day": 1000,   "requests_per_second": 2,  "burst": 5},
  "standard": {"requests_per_day": 10000,  "requests_per_second": 5,  "burst": 20},
  "pro":      {"requests_per_day": 100000, "requests_per_second": 20, "burst": 50}
}
```

API Gateway enforces these limits for every key before any function runs. A client over its limit gets `429 RATE_LIMITED`.

## How the cost per client is worked out

Every request that reaches the platform is measured, and one small usage record is added to the key's total for the day.

| What is measured | Used for |
|---|---|
| One request arrived | API Gateway charge |
| How long the front door ran, and with how much memory | Lambda compute, front door |
| How long each region function ran, and with how much memory | Lambda compute, routing engine |
| How many functions were called | Lambda invocation charge |
| How many database records were written and read | DynamoDB charges |
| Whether the answer came from memory | The "served from cache" count |

The console multiplies those totals by the prices on the Plans and prices page.

A worked example, for one ordinary request (one region function, 0.1 seconds on 2 GB, one route saved):

| Item | Calculation | Cost in US dollars |
|---|---|---|
| API Gateway | 1 request × $3.50 per million | 0.0000035 |
| Lambda invocations | 2 functions × $0.20 per million | 0.0000004 |
| Lambda compute, front door | 0.12 s × 0.25 GB × $0.0000133 | 0.0000004 |
| Lambda compute, routing engine | 0.1 s × 2 GB × $0.0000133 | 0.0000027 |
| DynamoDB writes | 1 route record + 1 usage record, × $0.625 per million | 0.0000013 |
| **Total** | | **about 0.0000082** (about $8 per million requests) |

What the estimate leaves out:

- **The free tier.** A small deployment usually pays less than shown.
- **Shared costs** that belong to no single client: storing the function images, the keep-warm pings, logs.
- **Requests rejected at the door.** A bad key or a client over its quota never reaches a function.
- **Rounding.** AWS rounds each invocation in its own way; the functions measure themselves, which is close but not identical.

Treat the numbers as a fair way to compare clients and to spot an expensive one. For the exact amount, look at your AWS bill.

## How it is protected

| Risk | Protection |
|---|---|
| Someone guesses an API key | Keys are 40 random characters generated by API Gateway |
| Someone uses a retired or made-up key | API Gateway rejects it with `403` before any function runs |
| One client floods the API | Per-key rate limit and daily quota from its plan |
| Someone tries many console passwords | 8 failures lock that address for 15 minutes; API Gateway also limits the console to 5 requests a second |
| The password leaks from storage | Only a salted scrypt hash is stored, in an encrypted parameter |
| Someone reads a key from the database | Only the last four characters of each key are kept |
| A stolen session | Sessions end after 8 hours; a password reset ends all of them at once |
| The page is tampered with | The page loads nothing from other sites and cannot be framed by another site |
| A function is misused | Each function has only the permissions it needs. The front door cannot read clients or keys; the admin function cannot change the API itself. |

Two things the console does not have, so you know the limits: separate user accounts with different rights, and two-factor sign-in. If you need those, put the console address behind a VPN or an identity provider.

## The admin API

The page talks to a small JSON API. You can call it yourself, for example to create clients from a script.

Sign in first:

```bash
curl -X POST https://routes.tourstruct.net/admin/api/login \
  -H 'Content-Type: application/json' \
  -d '{"username": "admin", "password": "..."}'
```

The answer contains a `token`. Send it with every other call as `Authorization: Bearer <token>`.

| Method and path | What it does |
|---|---|
| `POST /admin/api/login` | Sign in. Body: `username`, `password`. |
| `GET /admin/api/overview?days=7` | Totals, per-client usage and cost, per-day series, endpoints, regions |
| `GET /admin/api/clients` | All clients with their keys (last four characters only) |
| `POST /admin/api/clients` | Create a client. Body: `name`, `contact`, `plan`. Answers with `api_key`, once. |
| `GET /admin/api/clients/{id}?days=30` | One client: usage, cost, keys, per-day series |
| `POST /admin/api/clients/{id}/rotate` | Replace the key. Body: `grace_hours` (0 to 720). Answers with the new `api_key`, once. |
| `POST /admin/api/clients/{id}/keys/{key_id}/retire` | Retire one key now |
| `POST /admin/api/clients/{id}/suspend` | Switch all keys off |
| `POST /admin/api/clients/{id}/resume` | Switch them on again |
| `POST /admin/api/clients/{id}/plan` | Change plan. Body: `plan`. |
| `DELETE /admin/api/clients/{id}` | Retire every key and mark the client deleted |
| `GET /admin/api/settings` | Plans, prices and notes on the estimates |

Errors look like `{"error": {"code": "CLIENT_NOT_FOUND", "message": "No such client."}}`.

## What has and has not been tried

The console was driven in a real browser against the local platform: signing in, a wrong password, creating clients, replacing a key with a grace period, suspending and resuming, and watching usage and cost appear. The calls to API Gateway for keys and to Parameter Store for the login were tested against simulated AWS services. It has **not** yet been used on a real AWS deployment.
