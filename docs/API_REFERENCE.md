# API reference

Every path starts with `/api`. The dashboard calls the API through its own origin
(`http://localhost:3000/api/...`, proxied by Next.js) or through the gateway
(`http://localhost:8080/api/...`, routed by Traefik). Outside production the interactive schema is
at `/api/docs` and the machine-readable one at `/api/openapi.json`; this page summarises them and
adds what they cannot show: who may call each route, and its rate limit.

## Conventions

**Authentication.** Signing in sets the `pweb_session` cookie: HttpOnly, SameSite=Lax, Secure
when `PWEB_COOKIE_SECURE=true`. It holds a signed token that names a row in `user_sessions`; the
token counts only while that row is open and unexpired, so logging out, "sign out other sessions"
and an administrator disabling the account take effect on the server at once. There are no API
keys for people; scripts sign in like a browser. `/api/metrics` also accepts a bearer token.

**Cross-site protection.** Requests other than GET, HEAD and OPTIONS that carry an `Origin`
header outside `PWEB_ALLOWED_ORIGINS` are refused with `403 bad_origin`.

**Access levels** used below:

| Access | Meaning |
| --- | --- |
| Public | No session needed |
| Signed in | Any active account |
| Owner | The project's owner. Another person's project (and its deployments) answers 404, exactly like a missing one, and administrators get no exception |
| Admin | An administrator; others get `403 forbidden` |
| Signed delivery | No session: the body must carry a valid GitHub HMAC-SHA256 signature |

**Errors** all have one shape, and validation errors never repeat the submitted value:

```json
{ "error": { "code": "already_queued", "message": "A production deployment is already waiting. Cancel it to queue again.", "fields": {} } }
```

| Status | Typical codes |
| --- | --- |
| 400 | `wrong_password` |
| 401 | `not_authenticated`, `invalid_credentials`, `invalid_signature` |
| 403 | `bad_origin`, `forbidden`, `account_disabled`, `registration_closed` |
| 404 | `not_found` |
| 409 | `already_queued`, `already_building`, `repository_required`, `fixture_project`, `not_cancellable`, `email_taken`, `subdomain_taken`, `last_admin`, `live_deployment` |
| 410 | `artifact_missing` |
| 413 | `too_large`: bodies over 1 MB (`PWEB_MAX_REQUEST_BYTES`), webhooks over 5 MB |
| 422 | `validation_error` (with `fields`), `branch_not_found` |
| 429 | `rate_limited` (with a `Retry-After` header), `too_many_attempts` (login lockout) |
| 500 | `internal_error`, whose message ends with `Reference: <request id>` |
| 503 | `github_unavailable`, `github_rate_limited` (GitHub allows 60 requests an hour without a GitHub App; `Retry-After` says when it resets), and `/api/health` when the database is down |

**Every response** carries `X-Request-ID` (a trusted proxy's, or a new one), `Cache-Control:
no-store` unless the route sets its own, `X-Content-Type-Options: nosniff`, `X-Frame-Options:
DENY`, `Referrer-Policy: no-referrer` and `Cross-Origin-Resource-Policy: same-origin`. The request
log records method, path, status, time and request id, never query strings or bodies.

**Pagination.** Lists that grow without bound are paged with `limit` and `offset` and answer
`{"items": [...], "total": n}`: deployments (`limit` ≤ 100, default 25) and the audit trail
(≤ 100, default 25). Build logs page by sequence number instead: `after` (the last sequence you
have, default -1) and `limit` (≤ 1000), answering `next_after` until the end.

**Rate limits** are fixed windows counted in PostgreSQL, shared by every API process. The key is
the client address for signing in and up, the account for everything else, and the project for
repository webhooks. Turn them off only for load tests (`PWEB_RATE_LIMIT_ENABLED=false`).

| Limit | Allows | Per |
| --- | --- | --- |
| `auth` | 60 requests in 5 minutes | address (sign-in and sign-up together) |
| login lockout | 10 failed logins in 15 minutes | email address |
| `sensitive` | 10 in 15 minutes | account |
| `deploy` | 30 in 10 minutes | account |
| `hosting` | 120 in 10 minutes | account |
| `github` | 120 in 1 minute | account |
| `write` | 300 in 10 minutes | account |
| `webhook` | 60 in 1 minute | project (repository webhooks) or address (App webhook) |

## Authentication and account

| Method | Path | Access | Limit | What it does |
| --- | --- | --- | --- | --- |
| POST | `/auth/signup` | Public | auth | Create an account (`full_name`, `email`, `password` of 10 to 128 characters) and sign in. The first account becomes the administrator. 403 when sign-up is closed |
| POST | `/auth/login` | Public | auth, lockout | Sign in with `email` and `password` |
| POST | `/auth/logout` | Public | | End this session on the server and clear the cookie (204) |
| GET | `/users/me` | Signed in | | The signed-in account |
| PATCH | `/users/me` | Signed in | write | Change `full_name` |
| POST | `/users/me/password` | Signed in | sensitive | `current_password`, `new_password`. Ends every session, then starts a new one for this browser |
| GET | `/users/me/sessions` | Signed in | | Open sessions: address, browser, created, last seen, expiry, and which is this one |
| DELETE | `/users/me/sessions/{id}` | Signed in | sensitive | End one session (204). Ending this one also clears the cookie |
| POST | `/users/me/revoke-sessions` | Signed in | sensitive | End every session except this one |
| POST | `/users/me/delete` | Signed in | sensitive | Delete the account, its projects, deployments, sites and build archives (`password`). Refused for the last administrator while others have accounts |

## Projects, repositories, variables and domains

| Method | Path | Access | Limit | What it does |
| --- | --- | --- | --- | --- |
| GET | `/projects` | Signed in | | Your projects, each with its repository and its last builds |
| POST | `/projects` | Signed in | write | Create: `name`, `framework` (`auto` detects), commands, `output_directory`, `node_version`, optional `repository` {`url`, `default_branch`, `root_directory`}. A GitHub repository is checked first |
| GET | `/projects/{slug}` | Owner | | One project |
| PUT | `/projects/{slug}` | Owner | write | Change the name and build settings |
| DELETE | `/projects/{slug}` | Owner | write | Delete it with its deployments, build archives and sites (204); its addresses stop serving within seconds |
| PUT | `/projects/{slug}/repository` | Owner | write | Connect or replace the repository |
| DELETE | `/projects/{slug}/repository` | Owner | write | Disconnect it |
| GET | `/projects/{slug}/variables` | Owner | | Names and environments of build variables. **Values are never returned** |
| POST | `/projects/{slug}/variables` | Owner | write | Add one: `key`, `value`, `environment` (`production`, `preview`). Sealed with AES-256-GCM |
| PUT | `/projects/{slug}/variables/{id}` | Owner | write | Replace its `value` |
| DELETE | `/projects/{slug}/variables/{id}` | Owner | write | Remove it |
| GET | `/projects/{slug}/domains` | Owner | | Custom domains with their TXT verification record |
| POST | `/projects/{slug}/domains` | Owner | write | Claim a `hostname` |
| POST | `/projects/{slug}/domains/{id}/verify` | Owner | write | Look up the TXT record; mark it verified when it matches |
| DELETE | `/projects/{slug}/domains/{id}` | Owner | write | Remove it |

## Deployments and build logs

| Method | Path | Access | Limit | What it does |
| --- | --- | --- | --- | --- |
| POST | `/deployments` | Owner | deploy | Queue a build: `project` (slug), `environment` (default `production`), `branch` (default the repository's). The branch's latest commit is resolved now. 409 `already_queued` while one waits for that environment, `already_building` while the same commit builds |
| POST | `/projects/{slug}/deployments` | Owner | deploy | The same, with the project in the path |
| GET | `/deployments` | Signed in | | Your deployments, newest first. Filters: `project`, `status`, `environment`; paged |
| GET | `/deployments/{id}` | Owner | | One deployment with its build plan, artifact and log size |
| POST | `/deployments/{id}/cancel` | Owner | write | Cancel a queued deployment, or stop a running build (it stops within seconds; until then `cancel_requested` is true) |
| GET | `/deployments/{id}/artifact` | Owner | | Download the built files (`.tar.gz`), checked against the stored SHA-256 first; `X-Checksum-SHA256` header. 410 once removed |
| GET | `/deployments/{id}/logs` | Owner | | A page of log lines: `sequence`, `stream` (stdout, stderr, system), `step`, `message`, `created_at` |
| GET | `/deployments/{id}/logs.txt` | Owner | | The whole log as text |
| GET | `/deployments/{id}/logs/stream` | Owner | | Server-Sent Events, below |

A deployment's `status` is one of `queued`, `cloning`, `installing`, `building`, `packaging`,
`ready`, `failed`, `cancelled`. A failed one also has `failed_step` (`setup`, `clone`, `detect`,
`install`, `build`, `package`) and `error_message`. Hosting adds `release_status`, `is_published`,
`is_live` and its own `url`; see [Hosting architecture](HOSTING_ARCHITECTURE.md).

**The live log stream** (`text/event-stream`, `Cache-Control: no-store, no-transform`) sends:

| Event | Data |
| --- | --- |
| `log` | one line as JSON; the event id is its sequence |
| `status` | `status`, `cancel_requested`, `error_message`, `duration_seconds`, whenever one changes |
| `end` | `reason` (`finished` or `gone`), after the last line of a finished deployment |

Every stored line is sent first, then new ones as the worker writes them (about every half
second). A dropped connection reconnects by itself and resumes after `Last-Event-ID`. A comment
line keeps idle connections open every 15 seconds.

```text
id: 41
event: log
data: {"sequence": 41, "stream": "stdout", "step": "build", "message": "vite v5.4.21 building for production...", "created_at": "2026-12-23T13:20:11.120Z"}
```

## Hosting and webhooks

| Method | Path | Access | Limit | What it does |
| --- | --- | --- | --- | --- |
| GET | `/projects/{slug}/hosting` | Owner | | Addresses, the live deployment, every route, production history, agent status |
| PATCH | `/projects/{slug}/hosting` | Owner | hosting | `subdomain`, `auto_publish`, `spa_fallback`, `auto_deploy` |
| POST | `/projects/{slug}/hosting/offline` | Owner | hosting | Stop serving the project's addresses; every deployment keeps its own |
| POST | `/projects/{slug}/redeploy` | Owner | deploy | A new production build of a deployment's commit (`deployment_id`, default the live one) |
| POST | `/deployments/{id}/activate` | Owner | hosting | Make it live: promote a newer one, or roll back to an older one (which pauses automatic publishing) |
| POST | `/deployments/{id}/publish` | Owner | hosting | Serve it at its own address, unpacking it again if needed |
| POST | `/deployments/{id}/unpublish` | Owner | hosting | Stop serving its own address. Refused for the live deployment |
| DELETE | `/deployments/{id}/artifact` | Owner | hosting | Delete its stored files and release. Refused for the live deployment |
| POST | `/projects/{slug}/webhook/secret` | Owner | hosting | Create or replace the repository webhook secret; returned once |
| DELETE | `/projects/{slug}/webhook/secret` | Owner | hosting | Remove it |
| POST | `/webhooks/github/{project_id}` | Signed delivery | webhook | A repository webhook delivery (`X-Hub-Signature-256`, `X-GitHub-Event`, `X-GitHub-Delivery`) |
| POST | `/webhooks/github` | Signed delivery | webhook | The GitHub App's webhook (`PWEB_GITHUB_WEBHOOK_SECRET`) |

Webhook checks, in order: signature, event, age, repository and branch, replay and duplicate,
commit, queue. Ignored deliveries answer 200 with the reason so GitHub does not retry them.

## GitHub

| Method | Path | Access | Limit | What it does |
| --- | --- | --- | --- | --- |
| GET | `/github/status` | Signed in | github | Whether a GitHub App is configured and this account is linked |
| POST | `/github/connect` | Signed in | github | Start linking: returns `authorize_url` and sets a short-lived state cookie |
| GET | `/github/callback` | Signed in | | Where GitHub sends the browser back (not in the schema); redirects to the dashboard |
| DELETE | `/github/connection` | Signed in | github | Unlink, revoking the authorization on GitHub |
| GET | `/github/repositories` | Signed in | github | Repositories you can deploy; `query`, `limit` |
| GET | `/github/repositories/{owner}/{repo}/branches` | Signed in | github | Branches; public repositories work without linking |
| GET | `/github/repositories/{owner}/{repo}/commit` | Signed in | github | A branch's latest commit, or a commit by `ref` |
| POST | `/github/detect` | Signed in | github | Preview what a build would detect (framework, package manager, commands, output, Node.js) |

## Insights, health, monitoring and administration

| Method | Path | Access | Limit | What it does |
| --- | --- | --- | --- | --- |
| GET | `/dashboard` | Signed in | | Your numbers, recent deployments and activity |
| GET | `/analytics` | Signed in | | Your build results over `days` = 7, 30 or 90 |
| GET | `/platform/info` | Public | | Version, whether sign-up is open, whether builds and hosting are available, framework presets |
| GET | `/health/live` | Public | | The API process answers (container health check) |
| GET | `/health/ready` | Public | | The database answers and is migrated; 503 otherwise |
| GET | `/health` | Public | | Every part of the platform, below. Status names only, no details; the answer is reused for up to 10 seconds |
| GET | `/metrics` | Admin or token | | Prometheus text format |
| GET | `/admin/monitoring` | Admin | | Health with details, build metrics for `window` = `24h`, `7d` or `30d`, storage, containers and their resource use, workers, agents, busiest routes |
| GET | `/admin/status` | Admin | | Configuration: version, schema revision, limits, origins, encryption key fingerprint |
| GET | `/admin/users` | Admin | | Every account with its project count |
| PATCH | `/admin/users/{id}` | Admin | | `is_active`: disable (ends their sessions at once) or enable an account |
| GET | `/admin/audit` | Admin | | The audit trail, newest first: `action` (an action or prefix such as `login.`), `search` (summary, email or address); paged |

**`/api/health`** answers 200 with `status` `ok` or `degraded`, and 503 with `down` when the
database or its schema is unusable. Checks:

| Check | `error` or `warning` when |
| --- | --- |
| `database` | PostgreSQL does not answer |
| `migrations` | the schema is not at this version's revision |
| `build_worker` | no worker reported in the last minute (deployments wait) |
| `hosting_agent` | no agent reported in the last minute (sites keep serving; changes wait), or its last pass failed |
| `build_queue` | a deployment has waited over 10 minutes |
| `containers` | a platform container is stopped or unhealthy, or the worker's report is over 3 minutes old |
| `gateway` | `GET http://gateway:8080/__pweb/health` fails (Traefik, then Nginx) |
| `sites` | `GET http://sites:8080/__pweb/health` fails (Nginx alone) |

**`/api/metrics`** (Prometheus): `pweb_up`, `pweb_health_check{check}`,
`pweb_deployments{status}`, `pweb_build_failures{step}`, `pweb_build_duration_seconds{quantile}`
and `pweb_queue_wait_seconds{quantile}` over 24 hours, `pweb_queue_depth`, `pweb_active_builds`,
`pweb_build_workers`, `pweb_hosting_agents`, `pweb_live_sites`, `pweb_artifact_bytes`,
`pweb_database_bytes`, `pweb_container_up{service}`, `pweb_container_cpu_percent{service}`,
`pweb_container_memory_bytes{service}`, `pweb_build_containers`, and from the answering API
process `pweb_http_requests_total{method,route,status}`,
`pweb_http_request_duration_seconds{route}` (histogram) and `pweb_rate_limited_total{limit}`.

```yaml
# prometheus.yml
scrape_configs:
  - job_name: pweb
    metrics_path: /api/metrics
    authorization: { credentials: "<PWEB_METRICS_TOKEN>" }
    static_configs: [{ targets: ["localhost:8080"] }]
```

## Examples

```powershell
# Sign in, deploy, follow the log, then roll back (PowerShell 7 or curl.exe).
$base = "http://localhost:3000/api"
curl.exe -s -c jar -H "Content-Type: application/json" -H "Origin: http://localhost:3000" `
  -d '{"email":"you@example.com","password":"your password"}' "$base/auth/login"
curl.exe -s -b jar -H "Content-Type: application/json" -H "Origin: http://localhost:3000" `
  -d '{"project":"shop"}' "$base/deployments"
curl.exe -N -b jar "$base/deployments/<id>/logs/stream"
curl.exe -s -b jar -X POST -H "Origin: http://localhost:3000" "$base/deployments/<earlier id>/activate"
```
