# Hosting architecture

Phase 3 turns a successful build into a website. Every successful deployment keeps its own
address; one per project is **live** at the project's address; switching which one is live
is atomic; a failed build can never replace a working site; and everything still serves if
the API, the database or the hosting agent stops.

This document covers the parts, the data model, the operations, local URLs and HTTPS, domains,
webhooks, reliability, configuration and how it was tested.

## The parts

```mermaid
flowchart LR
  visitor([Visitor]) -->|"http://shop.localhost :80<br/>https://shop.localhost :443"| gateway
  subgraph web [web network]
    gateway[Traefik gateway]
    sites[Nginx sites, read-only]
    backend[FastAPI]
  end
  subgraph data [data network]
    postgres[(PostgreSQL)]
    worker[Build worker]
    agent[Hosting agent]
  end
  gateway -->|one router per hostname| sites
  sites -->|"hosts/&lt;hostname&gt; → releases/&lt;id&gt;"| files[(site-files volume)]
  worker -->|.tar.gz + SHA-256| artifacts[(artifacts volume)]
  agent -->|verify, unpack| artifacts
  agent -->|releases, atomic links| files
  agent -->|sites.yml, certificates| routes[(gateway-routes volume)]
  gateway -->|watches| routes
  backend -->|is_live, is_published + NOTIFY| postgres
  worker -->|ready + release pending + NOTIFY| postgres
  agent -->|LISTEN pweb_hosting| postgres
```

| Part | Job | Can write | Never has |
| --- | --- | --- | --- |
| API (`backend`) | Decides what should be served: flips rows in one transaction, then `NOTIFY pweb_hosting` | the database | site files, Docker |
| Build worker | Builds; on success stores the artifact and marks the deployment `ready` with `release_status = pending`, in one transaction | `artifacts` | site files, routes |
| Hosting agent (`hosting`, `python -m app.hosting`) | Makes files and routes match the database | `site-files`, `gateway-routes`, `hosting-ca` | Docker socket, a port, the web network |
| Nginx (`sites`) | Serves files | nothing (read-only mount, read-only root) | |
| Traefik (`gateway`) | Terminates HTTP and HTTPS, routes each hostname | nothing it uses (see Reliability) | Docker socket |

The database is the only source of truth; the agent is a reconciler, the way a Kubernetes
controller is. It runs a pass on every `NOTIFY` and every `PWEB_HOSTING_POLL_SECONDS` (5),
and passes are idempotent, so a lost notification, a crash in the middle of a pass, or two
agents at once change nothing.

## Storage

```text
artifacts volume      <project id>/<deployment id>.tar.gz          immutable, SHA-256 in the database
                      <project id>/<deployment id>.manifest.json
site-files volume     releases/<deployment id>/…                   one unpacked release, read-only (0444/0555)
                      releases/.staging-<id>-<random>/             an unpack in progress
                      hosts/<hostname> -> ../releases/<deployment id>
gateway-routes volume sites.yml                                    Traefik routers (the agent writes it)
                      platform.yml                                 dashboard, API, catch-all (this repository)
                      certs/<hostname>.crt, .key                   local certificates (key 0600)
hosting-ca volume     ca.crt, ca.key                               the local certificate authority
```

- **Unique identifier.** Every deployment's UUID names its artifact and its release folder.
  Each one also has a number per project and its own address `<subdomain>--<number>.<domain>`.
- **Immutable artifacts.** The worker writes the archive once; the agent opens it only through
  `open_verified`, which refuses it if its SHA-256 changed. A release is unpacked under a staging
  name, made read-only, and renamed into place, so a release folder is always complete.
- **Atomic switching.** A hostname is a symbolic link. A switch creates a new link beside it and
  `rename(2)`s it over the old one. Nginx resolves the link on every request (no file cache),
  so each request is served wholly by the old release or wholly by the new one. The unit test
  `test_links_switch_atomically_and_never_to_a_missing_release` reads continuously while
  switching 400 times and sees only complete pages.
- **Nothing is trusted twice.** Unpacking checks every name again (no absolute paths, `..`,
  backslashes, control characters, duplicates), accepts only files and folders, and enforces
  the output size and file limits. Nginx follows only the hostname link
  (`disable_symlinks on from=$document_root`); a release holds no links.
- **Cache safety.** Every response says `Cache-Control: public, max-age=0, must-revalidate`, so a
  switch is seen at once, and revalidation is cheap with ETags. Nginx's ETag is the file's time
  and size, so every file of a release gets a time derived from the deployment's UUID: two
  releases never share ETags for the same path.

## The data model

Migration `0003` adds, on `deployments`:

| Column | Meaning |
| --- | --- |
| `release_status` | `pending` (agent will unpack), `available`, `failed` (`release_error` says why), `removed` (cleaned up); null until the build is ready |
| `is_published` | served at its own address |
| `is_live` (Phase 1) | served at the project's addresses |
| `published_at`, `activated_at` | when it was published, and last went live |
| `trigger` | `manual`, `redeploy`, `webhook`, `local` (a commit from this computer: `scripts/deploy-local.ps1`) |

and on `projects`: `subdomain` (unique), `auto_publish`, `spa_fallback`, `auto_deploy`,
`webhook_secret_encrypted` and `webhook_key_id`. New tables: `hosting_agents` (status for the
admin page) and `webhook_deliveries` (replay and duplicate detection).

The database enforces the rules that matter most, so no code path can break them:

| Constraint | Rule |
| --- | --- |
| `uq_deployments_one_live` (Phase 1) | at most one live deployment per project |
| `ck_deployments_live_requires_release` | live ⇒ `ready`, release `available`, published, production |
| `ck_deployments_published_requires_release` | published ⇒ release `available` |
| `ck_deployments_release_requires_success` | a release exists only for a `ready` build |
| `uq_projects_subdomain` | one project per subdomain |

The checks are written NULL-safe (`release_status IS NOT NULL AND …`); a plain comparison with a
NULL passes a CHECK in SQL, which a test caught.

## Operations

All are API calls, shown with their dashboard control. Each changes rows in one transaction that
holds the project row lock (so changes to one project are serial), records an audit event, and
ends with `NOTIFY`. The agent applies it within about a second.

| Operation | API | What happens |
| --- | --- | --- |
| Publish deployment | `POST /api/deployments/{id}/publish` | Served at `<sub>--<n>`. If its files were cleaned up, they are unpacked again from the artifact first |
| Unpublish deployment | `POST /api/deployments/{id}/unpublish` | Its own address stops. **Refused for the live deployment** |
| Activate / switch production | `POST /api/deployments/{id}/activate` | It becomes the only live one. Must be ready, production, release available |
| Roll back | the same, with an older deployment | Also pauses `auto_publish`, so the next push does not undo it (shown in the dashboard) |
| Redeploy | `POST /api/projects/{slug}/redeploy` `{deployment_id?}` | A new production build of that deployment's commit (default: the live one's) |
| Take offline | `POST /api/projects/{slug}/hosting/offline` | No deployment is live; every deployment and its own address stay |
| Delete deployment artifacts | `DELETE /api/deployments/{id}/artifact` | Artifact row and files, and the release, are removed. **Refused for the live deployment** |
| Delete project | `DELETE /api/projects/{slug}` | Rows go at once; the agent removes routes, then links, then releases; the worker the archives |
| Settings | `PATCH /api/projects/{slug}/hosting` | `subdomain`, `auto_publish`, `spa_fallback`, `auto_deploy` |
| Read | `GET /api/projects/{slug}/hosting` | addresses, live deployment, every route, production history, agent status |

**Going live automatically.** When the agent has unpacked a production release, it publishes it
and makes it live if the project's `auto_publish` is on **and** no newer deployment is live. So:

- a failed build never has a release, so it never replaces anything;
- a build whose files fail to unpack (bad archive, checksum mismatch) is `release_status =
  failed` and never goes live;
- an older build that finishes after a newer one (two builds in flight) does not go live;
- the previous live deployment stays published at its own address, ready for rollback.

**Never delete what serves.** The live deployment's unpublish, artifact deletion and retention are
all refused or skipped, in code and by the `live_requires_release` constraint (a live row cannot
lose its release).

## Local URLs, DNS and HTTPS

| Address | Serves |
| --- | --- |
| `https://<subdomain>.localhost` | the live deployment |
| `https://<subdomain>--<number>.localhost` | one published deployment |
| `http://…` the same names | the same, without TLS: **the local fallback** |
| `https://<verified domain>` | the live deployment, once DNS points at the platform |
| `http://localhost:3000`, `http://localhost:8080` | the dashboard (direct, and through the gateway) |

These addresses exist **only on this computer**: every port is published on 127.0.0.1. There is
no public URL; see "Public domains", below.

**DNS.** Nothing needs configuring. RFC 6761 reserves `localhost` and its subdomains for the
loopback address. Chrome, Edge and Firefox resolve `*.localhost` themselves, and so does Windows
11's resolver (`Resolve-DnsName shop.localhost` answers `127.0.0.1` and `::1`), as does curl. On
systems whose resolver does not, add lines to the hosts file (one per name; hosts files have no
wildcards):

```text
127.0.0.1 shop.localhost
127.0.0.1 shop--1.localhost
```

**HTTPS.** The hosting agent creates a local certificate authority on first start (in the
`hosting-ca` volume) and issues each `*.localhost` hostname its own certificate (ECDSA P-256,
365 days, renewed 30 days before expiry). Traefik serves them on port 443. The authority carries
a critical X.509 **name constraint** that permits only `localhost` and its subdomains, so even if
you trust it and its key leaks, it cannot vouch for any real website.

Browsers warn until you trust it. To trust it on Windows, for your user only:

```powershell
docker compose cp hosting:/var/lib/pweb/ca/ca.crt pweb-local-ca.crt
Import-Certificate -FilePath pweb-local-ca.crt -CertStoreLocation Cert:\CurrentUser\Root
```

(macOS: `security add-trusted-cert -r trustRoot -k ~/Library/Keychains/login.keychain-db
pweb-local-ca.crt`; Linux: copy it to `/usr/local/share/ca-certificates/` and run
`update-ca-certificates`; Firefox has its own store: Settings → Certificates → Import.)

**The HTTP fallback.** If you do not trust the authority, use `http://<subdomain>.localhost`. It
serves the same release; HTTP is never redirected to HTTPS locally, for this reason. The
dashboard shows the fallback address beside every HTTPS one. Set `PWEB_SITES_HTTPS=false` to show
`http://` addresses throughout.

**Command-line checks.** OpenSSL verifies the chain:
`openssl s_client -connect 127.0.0.1:443 -servername shop.localhost -CAfile pweb-local-ca.crt`.
curl on Windows uses Schannel, which insists on revocation data that a local authority does not
publish, so add `--ssl-no-revoke`: `curl --ssl-no-revoke --cacert pweb-local-ca.crt
https://shop.localhost`.

**Ports.** Sites use 80 and 443 (`PWEB_SITES_HTTP_PORT`, `PWEB_SITES_HTTPS_PORT`). If another
program holds them, choose others; addresses then include the port, such as
`https://shop.localhost:8443`.

## Domains

- **Generated subdomains.** A project's subdomain starts as its slug. It is one DNS label of 1 to
  50 lowercase letters, digits and hyphens, never starting or ending with a hyphen, never
  containing `--` (deployment addresses use it, so they cannot collide with a project), and not a
  reserved name (`api`, `www`, `admin`, `localhost`, …). The API and the dashboard check the same
  rules; the database guarantees uniqueness.
- **Changing it** (Domains → Platform address) moves the site within seconds: the new hostname is
  linked and routed, the old one removed.
- **Custom domains.** Phase 1's TXT verification proves ownership; only one project can hold a
  verified hostname. A verified domain is routed to the project's live deployment, by the same
  link and router as the generated one.
- **Mapping.** `GET /api/projects/{slug}/hosting` lists every route: hostname, kind
  (`production`, `domain`, `deployment`) and the deployment it serves. The Domains page shows it.

### Public domains and DNS, later

What exists: routing by hostname for any verified domain, and ownership proof. What a public
deployment needs, in order:

1. Run the stack on a server with a public IP, publishing 80 and 443 on all interfaces instead of
   127.0.0.1, and set `PWEB_SITES_DOMAIN` to a domain you control, such as `pweb.example.com`.
2. DNS: a wildcard `*.pweb.example.com` A/AAAA record to the server, for generated subdomains.
   Each custom domain gets a CNAME to `<subdomain>.pweb.example.com` (an A record at an apex),
   in addition to the TXT record that proves ownership.
3. Certificates: add an ACME resolver to Traefik (Let's Encrypt). The agent would write
   `tls: {certResolver: letsencrypt}` on routers for hostnames outside `.localhost`, instead of
   the empty `tls: {}` it writes now; a DNS-01 challenge gives the wildcard for generated
   subdomains. The local authority stays for `.localhost` only, which its name constraint
   enforces anyway.
4. Before serving a custom domain, check that its DNS points here (not only the TXT record).
5. Redirect HTTP to HTTPS on the public entry point, with HSTS.

## Automatic redeployment (GitHub webhooks)

```mermaid
sequenceDiagram
  participant GH as GitHub
  participant API
  participant DB as PostgreSQL
  participant W as Worker
  participant A as Hosting agent
  GH->>API: POST /api/webhooks/github/{project} (push, signed)
  API->>API: HMAC-SHA256 signature, event, age
  API->>API: repository and branch match the project
  API->>DB: delivery id + body hash unique (replay, duplicate)
  API->>GH: branch head commit
  API->>DB: queue production build (or coalesce into the waiting one)
  W->>DB: claim, build, artifact, ready + release pending
  A->>DB: unpack, publish, live if newest and auto_publish
  Note over A: a failed build is never live; the previous stays for rollback
```

Two ways in, one handler (`app/services/webhooks.py`):

- **Repository webhook**, per project: Settings → Deploy on push → *Create webhook secret*. The
  secret is shown once, stored sealed with AES-256-GCM like variables, and re-encrypted by
  `rotate-keys`. On GitHub: repository → Settings → Webhooks → Add webhook, payload URL
  `<PWEB_PUBLIC_URL>/api/webhooks/github/<project id>`, content type `application/json`, the secret,
  "Just the push event".
- **GitHub App webhook**, platform-wide: turn on the App's webhook with URL
  `<PWEB_PUBLIC_URL>/api/webhooks/github`, subscribe to push, and set `PWEB_GITHUB_WEBHOOK_SECRET`.
  One push queues a build of every project that builds that repository and has deploy on push on.

Each delivery is checked in this order and stops at the first failure:

1. **Signature** (`X-Hub-Signature-256`), HMAC-SHA256 of the raw body, constant-time compare.
   A bad signature, an unknown project, or a project without a secret all answer 401 alike.
2. **Event**: `ping` is answered, `push` handled, others ignored. Body at most 5 MB.
3. **Age**: the signed `repository.pushed_at` must be within `PWEB_WEBHOOK_MAX_AGE_SECONDS` (a day).
4. **Repository and branch**: GitHub's repository id (or address) must be the project's, the ref its
   default branch; deletions and tags are ignored; deploy on push must be on.
5. **Replay and duplicates**: `webhook_deliveries` keeps the delivery id and the SHA-256 of the
   body, each unique per project. GitHub signs the body, not the delivery id, so a captured
   delivery replayed under a new id still has the same body and is recognised; rows are kept 30
   days, longer than the age limit, so an older replay is refused by its age. Concurrent identical
   deliveries race on the unique index: exactly one queues.
6. **Commit**: GitHub's current branch head (deliveries can arrive out of order; the newest commit
   is what should be live), or the pushed commit if GitHub is unreachable. If that commit is
   already queued, building or live, nothing new is queued.
7. **Queue** a production build with trigger `webhook`; if one is already waiting, it is moved to
   the newest commit instead (*coalesced*), so a burst of pushes builds once.

Ignored deliveries answer 200 with the reason, so GitHub does not retry them; the outcome of every
delivery is recorded. **GitHub cannot reach `localhost`.** To receive real pushes on a laptop, put
the API behind a tunnel (for example `cloudflared tunnel --url http://localhost:3000`) and use the
tunnel's address as `PWEB_PUBLIC_URL`; tests deliver signed payloads exactly as GitHub does.

## Reliability

- **Restarts.** Every service has `restart: unless-stopped` and a health check: Nginx
  (`/__pweb/health`), Traefik (`traefik healthcheck --ping`), the agent (a pass in the last minute),
  plus Traefik's own health check on the Nginx service.
- **Persistence.** Artifacts, releases, routes, certificates and the authority are in named
  volumes, so they survive container restarts and `docker compose down` (not `down --volumes`). A
  restarted agent finds everything in place and changes nothing (tested). If releases are lost (a
  wiped volume), the agent unpacks them again from their artifacts.
- **Serving does not depend on the control plane.** Nginx serves from links and Traefik from its
  last route file. With the API, the database or the agent stopped, every site keeps serving what
  it served. An agent pass that fails changes nothing. The Compose test
  `test_sites_keep_serving_while_the_control_plane_restarts` loads a site five times a second while
  the API, the worker and the agent restart, and every request must succeed.
- **Watched.** `/api/health` checks the agent's last pass, Traefik and Nginx (through
  `/__pweb/health`), and the Monitoring page shows each container's state, CPU and memory.
- **Stable routing.** The route file is rewritten only when its content changes, atomically
  (temporary file, then rename; Traefik ignores the `.tmp` name). An empty route set is written as
  an empty document, because Traefik refuses an empty `http` section and would then drop the
  platform's routes too (found while bringing the stack up). A hostname whose new release is
  missing keeps its old link and route.
- **Failures never interrupt the live site**: see "Going live automatically".
- **Clean-up.** Per project, the agent keeps the newest `PWEB_HOSTING_KEEP_RELEASES` (10) releases
  unpacked and published and the newest `PWEB_ARTIFACT_KEEP` (20) artifacts stored; older ones are
  unpublished, their releases removed, their artifact rows deleted. The worker deletes archive
  files no row points to once they are older than the longest possible build, never those of a
  deployment still building. Releases nothing points to, crashed unpacks and webhook rows older
  than 30 days are removed. **The live deployment is never counted out.**
- **Bounded resources.** Nginx: 128 MB, 1 CPU, 64 processes, read-only root. Traefik: 256 MB, 1
  CPU, 128 processes, read-only root, runs as uid 10001. Agent: 256 MB, half a CPU, 64 processes.
  All drop every capability and set `no-new-privileges`. Site size and file count are limited by
  the build limits.
- **Why Traefik mounts the routes volume writable.** Docker must create the `platform.yml` mount
  point inside it (a read-only volume makes the container fail to start: "read-only file system").
  Traefik itself writes nothing.

## Configuration

| Variable | Default | Meaning |
| --- | --- | --- |
| `PWEB_SITES_DOMAIN` | `localhost` | Projects are `<subdomain>.<this>` |
| `PWEB_SITES_HTTP_PORT`, `PWEB_SITES_HTTPS_PORT` | 80, 443 | Ports the gateway serves sites on |
| `PWEB_SITES_HTTPS` | true | Show `https://` addresses (HTTP always works) |
| `PWEB_HOSTING_KEEP_RELEASES` | 10 | Releases kept published per project, besides the live one |
| `PWEB_ARTIFACT_KEEP` | 20 | Artifacts kept per project, besides the live one (0 = all) |
| `PWEB_HOSTING_POLL_SECONDS` | 5 | Agent pass interval without notifications |
| `PWEB_GITHUB_WEBHOOK_SECRET` | empty | The GitHub App webhook's secret |
| `PWEB_WEBHOOK_MAX_AGE_SECONDS` | 86400 | Oldest signed push accepted |
| `PWEB_SITES_DIR`, `PWEB_ROUTES_DIR`, `PWEB_CA_DIR`, `PWEB_GATEWAY_ROUTES_DIR` | set in the image | Agent paths |

Commands: `python -m app.hosting` (serve), `once` (one pass, prints what it did), `health`.

## Tests

```powershell
cd backend
uv run pytest -m "not docker"     # on Windows, tests that need symbolic links skip
docker build --target test -t pweb-backend-test .
docker run --rm --network pweb-deployment_data -e PWEB_DB_HOST=postgres -e PWEB_DB_PORT=5432 `
  -e PWEB_DB_PASSWORD=<from .env> pweb-backend-test   # the whole suite on Linux, links included
cd ../tests; npx playwright test e2e/hosting.spec.ts   # the running stack, a real build, a real browser
```

Creating symbolic links on Windows needs Developer Mode or administrator rights, so the hosting
tests that use them are skipped there and run in the Linux test image (`backend/Dockerfile`,
target `test`), which is how production runs them anyway.

| Scenario | Tests |
| --- | --- |
| Multiple projects | `test_multiple_projects_are_served_side_by_side` |
| Multiple deployments per project | `test_new_builds_replace_the_live_one_and_old_ones_stay_for_rollback` |
| Simultaneous requests | `test_simultaneous_deployment_requests`, `test_concurrent_activations_leave_exactly_one_live`, `test_concurrent_identical_deliveries_deploy_once` |
| Failed builds | `test_a_failed_build_never_replaces_the_working_site`, `test_a_build_whose_files_are_bad_never_goes_live`, `test_a_tampered_artifact_is_refused`, `test_an_older_build_that_finishes_last_does_not_go_live` |
| Rollback | `test_rollback_switches_atomically_and_pauses_automatic_publishing`, e2e `hosting.spec.ts` |
| URL routing | `test_a_successful_build_goes_live_at_its_addresses`, `test_subdomain_changes_move_the_site`, `test_verified_custom_domains_serve_the_live_deployment`, `test_spa_fallback_is_a_route_setting`, `test_routes_render_…`, e2e |
| Redeployment | `test_redeploy_rebuilds_the_live_commit`, e2e |
| Webhook delivery | `tests/integration/test_webhooks.py` (signature, events, branch, repository, age, replay, duplicates, coalescing, App webhook, push → build → live) |
| Artifact persistence | `test_files_survive_a_restart_and_are_restored_if_lost`, `test_retention_bounds_disk_use_but_never_touches_the_live_deployment` |
| Project deletion | `test_deleting_a_project_takes_its_sites_down`, e2e |
| Restart and persistence | `tests/stack/test_stack.py`: serving through restarts, `docker compose down` and `up` keep archives (same SHA-256), releases and routes, a build queued without a worker is built when it returns |
| The whole workflow | e2e `workflow.spec.ts`: deploy from GitHub, a local commit goes live, roll back, the site keeps working |
| Safety | `test_unsafe_entries_are_refused_and_nothing_is_left`, `test_links_switch_atomically_…`, `test_the_live_deployment_cannot_be_unpublished_or_deleted`, `test_only_a_served_production_release_can_be_live`, `test_local_ca_is_name_constrained_…`, `test_hosting_endpoints_belong_to_the_owner` |

## Known limits

- Local only: no public URL, no ACME, HTTP not redirected to HTTPS (see above).
- One site store: several agents on one volume are safe, but agents on different hosts would each
  need the volume (or a shared filesystem) and the gateway in front of them.
- Static sites only, as in Phase 2: server-rendered apps are refused at detection.
- Webhook-triggered builds use the project owner's GitHub access, like a manual deploy by them.
- No visitor analytics yet.
