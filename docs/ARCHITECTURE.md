# Architecture

## Services

```mermaid
flowchart LR
  browser([Browser])
  subgraph web [web network]
    gateway[Traefik gateway]
    frontend[Next.js frontend]
    backend[FastAPI backend]
    sites[Nginx sites]
  end
  subgraph data [data network]
    postgres[(PostgreSQL)]
    migrate[Alembic, runs once]
    worker[Build worker]
    hosting[Hosting agent]
  end
  docker[[Docker engine]]
  builds[Build containers]
  browser -->|localhost:3000| frontend
  browser -->|localhost:8080| gateway
  browser -->|"project.localhost :80 / :443"| gateway
  gateway -->|localhost| frontend
  gateway -->|localhost/api| backend
  gateway -->|site hostnames| sites
  hosting --> postgres
  hosting -.->|releases, links, routes| sites
  frontend -->|/api rewrite| backend
  backend --> postgres
  migrate --> postgres
  worker --> postgres
  worker -->|socket| docker
  docker --> builds
```

| Service    | Role                                                                                     |
| ---------- | ---------------------------------------------------------------------------------------- |
| `frontend` | Serves the website and dashboard. Passes `/api` on to the backend.                       |
| `backend`  | Holds all rules: validation, authorization, encryption, audit trail.                     |
| `postgres` | The only store. Data lives in the `database` volume.                                     |
| `migrate`  | Brings the schema up to date before the backend starts.                                  |
| `worker`   | Claims queued deployments and builds them in locked-down containers. No port, no web network. The only service with the Docker socket. |
| `hosting`  | Unpacks ready builds, switches hostnames atomically, writes the gateway's site routes and local certificates. No socket, no port. |
| `sites`    | Nginx. Serves `/srv/sites/hosts/<hostname>`, a link to one release, read-only.           |
| `gateway`  | Traefik. One entry point: the dashboard on localhost, sites on 80 and 443. Routes come from files, so it never talks to Docker. |

Finished builds go to the `artifacts` volume: the worker writes it, the backend and the hosting
agent read it. [Deployment engine](DEPLOYMENT_ENGINE.md) covers the pipeline, the worker and its
sandbox; [Hosting architecture](HOSTING_ARCHITECTURE.md) covers publishing, switching, rollback,
domains, HTTPS and webhooks.

The browser sees one origin, so the session cookie is first-party and the API needs no CORS rules.

## Backend

```text
app/
  api/routes/   HTTP only: parse the request, call a service, shape the response
  api/deps.py   Session, current user, admin check, "a project this user owns"
  services/     Business rules and transactions; detection.py, github.py, artifacts.py
  models/       SQLAlchemy tables
  schemas/      Pydantic bodies and field rules
  core/         Settings, encryption, passwords and tokens, error format, log redaction
  worker/       The build worker: queue runner, pipeline, sandbox, packager, sources
  hosting/      The hosting agent: site store, gateway routes, local certificates
  cli.py        reset-password, set-role, seed, unseed, rotate-keys
builder/        The build image (BuildKit) and the scripts that run inside build containers
migrations/     Alembic
```

Every error has the same shape: `{"error": {"code", "message", "fields"}}`. Validation errors never repeat the submitted value.

## Frontend

```text
src/
  app/(public)/   Landing, sign-up, login, documentation
  app/(app)/      Dashboard pages, inside the shared navigation (monitoring/ for administrators)
  components/ui/  shadcn/ui components
  components/shell/  Sidebar, health indicator, theme switch, command menu (Ctrl+K)
  components/     Components of this product
  lib/api.ts      Typed API client
  lib/queries.ts  Every TanStack Query hook, and what each change refreshes
  lib/schemas.ts  Zod form rules
  proxy.ts        Sends visitors without a session to the login page; strips forwarding headers from /api
```

`proxy.ts` only checks that a cookie exists, to avoid a flash of an empty page; the API makes every authorization decision. It also deletes `X-Forwarded-For` and its relatives from API requests, because the API believes them from this proxy.

The recurring visual is the **build trace**: one bar per build, height is build time, and failures hang below the line. The result can be read without seeing color.

## Database

```mermaid
erDiagram
  users ||--o{ projects : owns
  users ||--o{ deployments : requests
  users ||--o{ audit_events : causes
  users ||--o| github_accounts : links
  users ||--o{ user_sessions : "signs in as"
  projects ||--o| repositories : "builds from"
  projects ||--o{ deployments : has
  projects ||--o{ environment_variables : has
  projects ||--o{ domains : has
  projects ||--o{ webhook_deliveries : receives
  projects ||--o{ audit_events : "is subject of"
  deployments ||--o{ build_logs : writes
  deployments ||--o{ deployment_artifacts : produces
```

| Table                   | Main columns                                                                                 | Rules the database enforces                                                     |
| ----------------------- | -------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------- |
| `users`                 | email, full_name, password_hash, role, is_active, token_version                              | Email is unique and lowercase                                                   |
| `projects`              | owner_id, name, slug, subdomain, framework, commands, output_directory, node_version, auto_publish, spa_fallback, auto_deploy, webhook secret (sealed), is_fixture | Slug and subdomain are unique |
| `repositories`          | project_id, provider, url, default_branch, root_directory                                    | One per project                                                                 |
| `deployments`           | project_id, number, status, environment, branch, commit, trigger, failed_step, release_status, is_published, is_live, times, attempt, worker_id, heartbeat_at, cancel_requested_at, build_plan | One live per project, only a ready, unpacked, published production one. Published only when unpacked. One queued per project and environment. The build queue |
| `build_logs`            | deployment_id, sequence, stream, step, message                                               | Sequence is unique per deployment                                               |
| `github_accounts`       | user_id, github_user_id, login, tokens_encrypted, expiry times                               | One per user. Tokens sealed with AES-256-GCM, bound to the row                  |
| `build_workers`         | id, hostname, concurrency, running, last_seen_at, host_report                                | Says whether builds can run now; the Docker host's containers for monitoring    |
| `hosting_agents`        | id, hostname, last_seen_at, routes, releases, last_error                                     | Says whether hosting changes are being applied                                  |
| `webhook_deliveries`    | delivery_id, payload_sha256, project_id, outcome, deployment_id                              | Delivery id and body hash unique per project: replays and duplicates            |
| `environment_variables` | project_id, key, environment, value_encrypted, encryption_key_id                             | Key is unique per project and environment                                       |
| `domains`               | project_id, hostname, status, verification_token                                             | Many projects may claim a hostname, but only one can verify it                  |
| `deployment_artifacts`  | deployment_id, kind, storage_path, size_bytes, content_bytes, file_count, sha256             | Size and count are not negative                                                 |
| `audit_events`          | user_id, project_id, action, summary, details, ip_address                                    | Outlives the user and project it names                                          |
| `user_sessions`         | user_id, created_at, last_seen_at, expires_at, revoked_at, ip_address, user_agent            | A session cookie counts only while its row is open                              |
| `rate_limits`           | key, window_start, window_end, count                                                         | UNLOGGED: counters, shared by every API process                                 |

IDs are UUIDs, except for the two append-only tables, which use a big integer. Migrations:
`0001` accounts and projects, `0002` the build engine, `0003` hosting, `0004` sessions, rate
limits, failure statistics and host reports. All times are stored with a time zone. Deleting a user or project deletes everything it owns, except audit events. Statuses are text with CHECK constraints.

## API

All paths start with `/api`. The full reference is [API reference](API_REFERENCE.md), and `/api/docs` outside production.

| Area                  | Paths                                                                                              |
| --------------------- | -------------------------------------------------------------------------------------------------- |
| Authentication        | `/auth/signup`, `/auth/login`, `/auth/logout`                                                      |
| Account               | `/users/me`, and `/password`, `/sessions`, `/revoke-sessions`, `/delete` below it                  |
| Projects              | `/projects`, `/projects/{slug}`, `/projects/{slug}/repository`                                     |
| Deployments           | `/projects/{slug}/deployments`, `/deployments`, `/deployments/{id}`, `/deployments/{id}/cancel`, `/deployments/{id}/artifact` |
| Build logs            | `/deployments/{id}/logs`, `/deployments/{id}/logs.txt`, `/deployments/{id}/logs/stream` (SSE)      |
| GitHub                | `/github/status`, `/github/connect`, `/github/callback`, `/github/connection`, `/github/repositories`, `/github/detect` |
| Environment variables | `/projects/{slug}/variables`                                                                       |
| Domains               | `/projects/{slug}/domains`, `/projects/{slug}/domains/{id}/verify`                                 |
| Hosting               | `/projects/{slug}/hosting` (GET, PATCH), `/hosting/offline`, `/projects/{slug}/redeploy`, `/deployments/{id}/activate`, `/publish`, `/unpublish`, `DELETE /deployments/{id}/artifact` |
| Webhooks              | `/projects/{slug}/webhook/secret`, `/webhooks/github/{project_id}`, `/webhooks/github`             |
| Insights              | `/dashboard`, `/analytics`                                                                         |
| Platform              | `/platform/info`, `/health/live`, `/health/ready`, `/health`, `/metrics`, `/admin/status`, `/admin/users`, `/admin/audit`, `/admin/monitoring` |

## Security

- **Passwords** are hashed with Argon2id. Ten failed logins for one email within 15 minutes block that email until the window passes. Someone who knows an address can use this to lock its owner out for a while. Sign-in and sign-up are also limited per address, and deployments, hosting changes, GitHub calls and webhooks per account or project.
- **Sessions** are rows in `user_sessions`, named by a signed token in an HttpOnly, SameSite=Lax cookie. Logging out, signing out one or all other sessions, changing the password and disabling the account end them on the server at once.
- **Cross-site requests**: the API refuses unsafe requests from origins that are not in `PWEB_ALLOWED_ORIGINS`.
- **Ownership**: another person's project returns 404, the same as a missing one. Administrators cannot open other people's projects.
- **Variables** are sealed with AES-256-GCM and bound to their row, so a value copied to another row does not decrypt. No endpoint returns a value. Only the backend has the key.
- **Build input** (branches, paths, commands, repository URLs) is restricted by the API, and checked again by the worker, which treats the repository and its build scripts as hostile. See [Deployment engine](DEPLOYMENT_ENGINE.md#the-build-sandbox).
- **Docker**: only the worker mounts the Docker socket. It runs no user code, serves nothing, and is on the data network only. User code runs in build containers with no socket, no capabilities, a read-only root, user 1000 and fixed limits. Service containers drop all capabilities, except PostgreSQL, which needs some to start.
- **GitHub**: a GitHub App. User tokens expire and are stored encrypted; clones use read-only tokens for one repository, revoked after the clone. No password is ever asked for.
- **Networks**: the frontend and gateway cannot reach PostgreSQL. Published ports listen on 127.0.0.1.
- **Limits**: request bodies over 1 MB are refused; every container has memory, CPU and process limits.

[Security](SECURITY.md) has the threat model, every control and the Phase 4 audit.

## Observability

```mermaid
flowchart LR
  worker[Build worker] -->|every 30 s: docker info, ps, stats| report[(build_workers.host_report)]
  api[API] -->|reads| report
  api -->|HTTP| gw[Gateway /__pweb/health]
  api -->|HTTP| sites[Sites /__pweb/health]
  api --> health["/api/health (public)"]
  api --> mon["/api/admin/monitoring"]
  api --> prom["/api/metrics (Prometheus)"]
  mon --> page[Monitoring page]
```

- **Health**: every container has a Docker health check; `/api/health` combines the database,
  migrations, workers, hosting agents, the queue, the containers, the gateway and Nginx.
- **Metrics**: deployment counts, build and queue-wait times, failures by step, containers' CPU and
  memory, storage, and the API's request counts and latency, as JSON for the Monitoring page and
  in Prometheus format.
- **Containers**: only the worker can reach Docker, so it reports what it sees (names, states,
  health, CPU, memory, processes; never environment or commands) into its `build_workers` row.
- **Logs**: every service writes to standard output, as text or JSON (`PWEB_LOG_FORMAT`). The API
  logs one line per request with a request id it also returns, never query strings.
- **Audit**: who changed what, from which address; searchable and paged in Platform settings.
- **Hosting**: only the hosting agent writes site files and routes; Nginx and Traefik mount them and run with read-only roots. Releases are checked again when unpacked and contain no links. The local certificate authority is name-constrained to `localhost`. Webhooks are verified by HMAC and checked for replays. See [Hosting architecture](HOSTING_ARCHITECTURE.md).

## Phase 2: the deployment engine

Done. Builds run in isolated containers, their logs stream live with secrets removed, and each
finished build is stored as a checked artifact. GitHub accounts link through a GitHub App.
[Deployment engine](DEPLOYMENT_ENGINE.md) describes it in full.

## Phase 3: hosting

Done. Ready builds are unpacked and served at their own address and, for the live one, at the
project's; switching and rollback are atomic; local HTTPS; GitHub push webhooks; clean-up of old
releases and artifacts. [Hosting architecture](HOSTING_ARCHITECTURE.md) describes it in full.

## Phase 4: completion

Done. Server-side sessions, rate and body limits, security headers, container limits, monitoring
(health, metrics, containers, failures), a searchable audit trail, a command menu and other
dashboard work, local deployments from a commit (`scripts/deploy-local.ps1`), a one-command
start (`scripts/start.ps1`), and a real end-to-end test of the whole product.

## What comes next

See [Production readiness](PRODUCTION_READINESS.md). In short: public domains with ACME
certificates, a separate build host, backups, alerting, a live GitHub App, server-rendered apps,
and visitor analytics.
