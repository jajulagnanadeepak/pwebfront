# Deployment engine

Phase 2 turns a deployment request into a stored, checked artifact. Serving it is described in
[Hosting architecture](HOSTING_ARCHITECTURE.md) (Phase 3). This document covers the pipeline, the build worker and its sandbox, framework
detection, GitHub, live logs, the API, configuration, and how it was tested.

## The pipeline

```mermaid
flowchart LR
  api[POST /api/deployments] -->|checks access, branch, commit| q[(deployments row: queued)]
  q -->|NOTIFY + SKIP LOCKED claim| w[worker]
  w --> clone[clone] --> detect[detect] --> install[install] --> build[build] --> package[package]
  package --> store[(artifact .tar.gz + manifest)]
  package --> ready[status: ready]
```

1. **Request.** `POST /api/deployments` (or `/api/projects/{slug}/deployments`). The API checks
   that the caller owns the project, that it has a repository and is not sample data, and that
   the branch is valid. For a GitHub repository it asks GitHub for the branch's latest commit,
   using the caller's own GitHub token when linked. For a private repository GitHub must
   confirm that the caller can still read it, or the request is refused. A public repository is
   still queued when GitHub cannot be reached; the worker checks it while cloning.
2. **Queue.** A `deployments` row is written as `queued`, with the commit if known, and
   `pg_notify('pweb_deployments', id)` is sent in the same transaction.
3. **Claim.** A worker claims the oldest queued row the limits allow and sets it to `cloning`.
4. **Clone** one commit over HTTPS into the build workspace.
5. **Detect** the framework, package manager, commands, output folder and Node.js version.
6. **Install** dependencies (network allowed).
7. **Build** (no network by default).
8. **Package**: export the output folder, check every entry, store a `.tar.gz` and a manifest.
9. **Finish**: `ready` with an artifact row, or `failed` with a reason, or `cancelled`.

### Statuses

| Status       | Meaning                                                           |
| ------------ | ----------------------------------------------------------------- |
| `queued`     | Waiting for a worker.                                             |
| `cloning`    | A worker holds it and is fetching the commit.                     |
| `installing` | Running the install command.                                      |
| `building`   | Running the build command.                                        |
| `packaging`  | Checking and storing the output.                                  |
| `ready`      | The artifact is stored with its SHA-256, and the hosting agent unpacks and serves it. |
| `failed`     | A step failed. `failed_step` names it; `error_message` and the log say why. |
| `cancelled`  | Taken out of the queue, or stopped while building.                |

Steps without a command are skipped, so a plain HTML site goes `cloning` → `packaging`.
Migration `0002` renamed the Phase 1 status `succeeded` to `ready`; existing rows were updated.

## The worker

`python -m app.worker` is a separate process (`worker` service in Docker Compose). It never
serves HTTP and is the only part of the platform that talks to Docker.

| Command                                    | What it does                                         |
| ------------------------------------------ | ---------------------------------------------------- |
| `python -m app.worker`                     | Run builds until stopped (SIGTERM/SIGINT)            |
| `python -m app.worker once`                | Build the oldest queued deployment, then exit        |
| `python -m app.worker health`              | Exit 0 if this host's worker reported in the last minute (the container health check) |
| `python -m app.worker build-local --project SLUG --path DIR` | Build a local git repository through the real pipeline |

### Queue rules

All of these are enforced in PostgreSQL, so they hold across any number of workers.

- **Duplicate requests.** One deployment per project and environment can wait in the queue (a
  unique index; a second request gets `409 already_queued`), and a commit that is already being
  built for that project and environment is not queued again (`409 already_building`). Webhook
  bursts coalesce into the waiting deployment instead.
- **Duplicate prevention.** A claim takes `pg_advisory_xact_lock`, so claims are serial, then
  locks the chosen row `FOR UPDATE SKIP LOCKED`, then changes it with
  `UPDATE … WHERE status = 'queued'`. A row is claimed exactly once; the test suite runs twelve
  competing workers over eight rows to show it.
- **Concurrency limits.** At most `PWEB_WORKER_MAX_ACTIVE` builds run across all workers, at
  most `PWEB_WORKER_MAX_PER_OWNER` per account (others' builds go ahead), and at most
  `PWEB_WORKER_CONCURRENCY` in one worker process.
- **Leases.** A claimed row carries `worker_id` and `heartbeat_at`. The worker refreshes
  `heartbeat_at` every `PWEB_WORKER_HEARTBEAT_SECONDS`. Every write it makes, including every
  status change, matches only while it still holds the row; if the match fails, the build stops
  and cleans up without writing anything else.
- **Recovery.** Every 15 seconds each worker sweeps rows whose heartbeat is older than
  `PWEB_WORKER_LEASE_SECONDS`: their worker died. The sweeper removes the dead build's containers
  and either queues the row again (`attempt` is kept) or, after `PWEB_WORKER_MAX_ATTEMPTS`
  attempts, fails it. A cancellation asked for meanwhile wins. If a newer deployment of the same
  project and environment is already waiting, the old one fails instead of queueing twice.
- **Retries.** Two levels. A clone that fails for a network reason is retried in place, 3 times
  with backoff. An infrastructure failure (Docker error, GitHub unreachable while minting a
  token) puts the deployment back in the queue while attempts remain. A failure of the user's
  own code (install or build exits non-zero, no output) is never retried.
- **Timeouts.** One deadline per build, `PWEB_BUILD_TIMEOUT_SECONDS`, across all steps. At the
  deadline the running container is killed and the build fails with the time it was given.
- **Cancellation.** A queued deployment is cancelled at once. For a running one the API sets
  `cancel_requested_at`; the worker's next heartbeat sees it and kills the container within
  seconds; the status becomes `cancelled`.
- **Wake-ups.** Workers `LISTEN pweb_deployments` and also poll every `PWEB_WORKER_POLL_SECONDS`,
  so a build starts within a second, and still starts if a notification is lost.
- **Shutdown.** On SIGTERM a worker stops claiming, waits up to 30 seconds for running builds,
  then stops them and puts them back in the queue.
- **Leftovers.** Every container and volume is labelled with its deployment and attempt. Each
  build removes its own at the end, whatever happened. At start and every 5 minutes a worker
  also removes any labelled resource whose deployment is no longer building, and the stored
  artifacts of deleted projects. Labels also name the platform instance (from its database), so
  two platforms on one Docker host, such as the test suite next to a running stack, never remove
  each other's builds.

Each worker keeps a row in `build_workers`. `GET /api/platform/info` reports
`build_engine_available: true` while one has reported in the last minute; the dashboard's
"No build worker is running" notice depends on it, and the platform settings page lists workers.

## The build sandbox

Repository contents and build scripts are treated as hostile. Each step (clone, detect, install,
build, package) runs in its **own container** started by the worker:

| Setting                     | Value                                                                  |
| --------------------------- | ---------------------------------------------------------------------- |
| User                        | `1000:1000`, never root                                                |
| Capabilities                | all dropped (`--cap-drop ALL`), `no-new-privileges`                    |
| Root filesystem             | read-only; `/tmp` is a private tmpfs (`PWEB_BUILD_TMP_MB`)              |
| Memory                      | `PWEB_BUILD_MEMORY_MB` + disk + tmp, swap disabled (see below)          |
| CPU, processes              | `--cpus PWEB_BUILD_CPUS`, `--pids-limit PWEB_BUILD_PIDS`               |
| Disk                        | the workspace is a tmpfs volume of exactly `PWEB_BUILD_DISK_MB`         |
| Network                     | clone and install: the `pweb-builds` bridge, with container-to-container traffic disabled. detect, build, package: none |
| Docker socket, host folders | never mounted                                                          |
| Environment                 | only what the worker passes; never the worker's own (database password, keys) |
| Image                       | `pweb-builder:node<major>-<hash>`, no setuid/setgid binaries           |

**Why each step is its own `docker run`.** BuildKit cannot limit a build's memory or CPU with
the default driver (`docker buildx build` has no such flags), and the driver that can runs
BuildKit itself as a privileged container. So BuildKit builds the **builder image**, a two-stage
Dockerfile (`backend/builder/Dockerfile`: a stage with network fetches the package managers, the
runtime stage keeps only the result), and the user's code runs in plain containers where every
limit above is enforced by the kernel. The image is rebuilt automatically when any file in
`backend/builder/` changes, once per Node.js version (22, 24, 26).

**Disk limit.** The workspace is a Docker volume of type tmpfs with a `size=` option, so the
kernel answers `ENOSPC` at the limit. Two consequences: Docker empties a tmpfs volume when no
container uses it, so a tiny "holder" container (sleeping, no network, read-only, 32 MB) keeps it
mounted between steps; and files written to tmpfs count as the writer's memory, so each step's
memory limit is the process limit plus the disk limit. A build that fills its disk fails with
"ran out of disk space (limit N MB)", one that exhausts memory with "ran out of memory".

**Secrets.** Each step reads a one-line JSON header from standard input with its command and
environment (`backend/builder/scripts/step.mjs`). The project's environment variables and the
clone token travel only this way: never in a command line, a file, or the container
configuration that `docker inspect` shows. The variables are those of the deployment's
environment (production or preview), decrypted by the worker just before the build. Names the
platform sets (`PATH`, `HOME`, `PWEB_*`, …) cannot be overridden. Builds also get
`PWEB_ENVIRONMENT`, `PWEB_BRANCH`, `PWEB_COMMIT_SHA` and `PWEB_DEPLOYMENT_NUMBER`, and `CI=1`.

**What build code can still do.** The install step has internet access, as any CI does, so
install scripts can reach the internet. Every container shares the host's kernel; a kernel
exploit would escape it. On Docker Desktop, containers on a bridge network can reach the host
through `host.docker.internal`, which includes ports published on 127.0.0.1 (PostgreSQL still
needs its password, the API a session). For hostile multi-tenant use, run the worker on a
dedicated host or VM, or with a sandboxing runtime such as gVisor.

## Source code

`backend/builder/scripts/clone.sh` initialises an empty repository, fetches exactly the commit
the API resolved (or the branch head when the host does not serve single commits) with
`--depth=1`, and checks it out detached. It allows only the `https` protocol, disables hooks,
submodules and fsmonitor, ignores system and global git configuration, and never prompts. The
`.git` folder holds no credential.

**Private GitHub repositories.** The worker asks the GitHub App for an installation token scoped
to that one repository with `contents: read` only. Git receives it through a credential helper
that reads the step's environment. It is added to the log redactor before cloning and revoked
(`DELETE /installation/token`) as soon as the clone ends; GitHub would expire it within an hour
anyway.

`clone-bundle.sh` checks out a git bundle from standard input. Only the tests and `build-local`
use it, to build local repositories; nothing in the API can select it.

**Local commits.** `scripts/deploy-local.ps1 -Project <slug> -Path <repository>` (or
`deploy-local.sh`) runs `git bundle create - HEAD` on your computer and pipes it to
`python -m app.worker build-local --project <slug> --bundle -` inside the worker container, so
nothing is written there and the worker needs no git. Only committed work is bundled. The build
is an ordinary deployment with trigger `local` (production by default), built in the same
containers, and goes live like any other. It is how the end-to-end test makes "a new commit"
without writing to GitHub.

## Framework detection

`app/services/detection.py` decides from facts only: the names in the app folder and at the
repository root, and the text of a fixed list of configuration files. Nothing from the
repository is executed to decide. In the worker the facts come from
`backend/builder/scripts/inspect.mjs`, which runs with no network, never follows a symbolic link,
and refuses an app folder that resolves outside the repository. The API's preview
(`POST /api/github/detect`) reads the same facts through GitHub's contents API.

| Detected when                                          | Framework                 | Output folder                     |
| ------------------------------------------------------ | ------------------------- | --------------------------------- |
| `next` and `output: 'export'` in next.config           | Next.js (static export)   | `out`                             |
| `next` without it                                      | **unsupported**: needs a server | -                           |
| `@angular/core` and `angular.json`                     | Angular                   | from angular.json, `…/browser` for the application builder |
| `@sveltejs/kit` with `adapter-static`                  | SvelteKit (static)        | `pages` option, else `build`      |
| `vite` with `react`, `vue`, `svelte`, `preact` or `lit`| Vite + …                  | `build.outDir`, else `dist`       |
| `react-scripts`                                        | Create React App          | `build`                           |
| `@vue/cli-service`                                     | Vue CLI                   | `outputDir`, else `dist`          |
| `astro` (not `output: 'server'`)                       | Astro                     | `outDir`, else `dist`             |
| `index.html` and no build script                       | Plain HTML                | `.`                               |
| a `build` script, nothing recognised                   | Other (with a warning)    | `dist`                            |
| neither `package.json` nor `index.html`                | **invalid**: nothing to build | -                             |

SvelteKit without the static adapter, Nuxt without `generate`, Astro with `output: 'server'`,
Remix and React Router in server mode are also reported as unsupported, with the change that
would make them static. A server-rendered app is never built as if it were static, even when a
project picks "Next.js (static export)" by hand.

**Package manager**: `packageManager` in package.json, else the lockfile (`pnpm-lock.yaml`,
`yarn.lock`, `package-lock.json`), else npm. A pinned version runs through corepack. The install
command is the lockfile-respecting one (`npm ci`, `pnpm install --frozen-lockfile`,
`yarn install --frozen-lockfile` or `--immutable` for Yarn 2+). In a monorepo whose lockfile is at
the top, dependencies install at the top and the build runs in the app folder. Bun lockfiles fall
back to npm, with a warning.

**Node.js**: `engines.node`, else `.nvmrc`, else `.node-version`, else 24. Ranges choose 24 when
allowed, otherwise the highest supported version that fits; a version that is not available
(such as 18) uses the closest one, with a warning.

**Overrides.** A project's framework "Detect automatically" (`auto`, the default for new
projects) detects everything, and any of install command, build command, output folder or
Node.js version set on the project overrides that one value. A named framework uses the
project's settings exactly, as in Phase 1. Either way the deployment stores its **build plan**:
what ran and where each value came from (`detected` or `project`), shown on the deployment page.
A folder that came from a repository file is checked again and must stay inside the app folder.

## Artifacts

`backend/builder/scripts/export.sh` refuses an output folder that is a symbolic link, is
missing, is not a folder, or resolves outside the repository. It writes the folder as a tar with
symbolic links stored as links, hard links as files, and version-control files left out. The
worker reads that tar as untrusted input (`app/worker/packager.py`):

- names must be relative and normalised: no absolute paths, `..`, backslashes, control
  characters or duplicates; any of these fails the build;
- only regular files and folders are kept: symbolic links, devices and pipes are dropped and
  listed in the log, so nothing published can point outside the artifact;
- `.git`, `.svn`, `.hg` and `.env*` files are dropped;
- the output must hold at most `PWEB_BUILD_MAX_OUTPUT_MB` and `PWEB_BUILD_MAX_OUTPUT_FILES`, and
  an `index.html` at its top.

Nothing is extracted: entries are copied into a new gzip-compressed tar with fixed owners and
permissions, written to a temporary file, synced, and renamed into place. Under
`PWEB_ARTIFACTS_DIR` (the `artifacts` volume):

```text
<project id>/<deployment id>.tar.gz          the files
<project id>/<deployment id>.manifest.json   every file with size and SHA-256
```

The `deployment_artifacts` row records the relative path, compressed size, file count, content
size and the archive's SHA-256. `GET /api/deployments/{id}/artifact` checks the SHA-256 before it
sends the file. Deleting a project or an account deletes its artifacts. In Docker Compose the API
mounts the artifact volume read-only, so there the worker removes them, at start and every 5
minutes, by deleting every folder whose project no longer exists.

**Hosting.** The transaction that marks a deployment `ready` also sets `release_status = pending`
and notifies the hosting agent, which opens the artifact with `open_verified` (it refuses a file
that no longer matches its checksum), unpacks it and publishes it. Artifacts deleted on request or
by retention lose their row; the worker then deletes their files.

## Live logs

The worker stores each line in `build_logs` with its sequence, stream (`stdout`, `stderr`,
`system`) and step (`setup`, `clone`, `detect`, `install`, `build`, `package`), in batches
about three times a second. Progress-bar redraws and terminal colours are removed. A build keeps
at most `PWEB_BUILD_LOG_MAX_LINES` lines; system lines are always kept.

**Redaction happens before a line is stored.** Every value of the build's environment variables
(4 characters or longer, except words like `true`), its URL-encoded form, and each line of a
multi-line value; the GitHub token; and the platform's own secrets are replaced by `[redacted]`.
So are credential shapes whatever their value: passwords in URLs, GitHub, npm, AWS, Slack and
OpenAI-style tokens, Authorization headers, `_authToken=` and private key blocks. A secret a build
transforms first (printed in base64, for example) cannot be recognised.

| Endpoint                                   | Use                                                        |
| ------------------------------------------ | ---------------------------------------------------------- |
| `GET /api/deployments/{id}/logs/stream`    | Server-Sent Events: `log` (id = sequence), `status`, `end` |
| `GET /api/deployments/{id}/logs?after=&limit=` | Pages of stored lines                                  |
| `GET /api/deployments/{id}/logs.txt`       | The whole log as a file                                    |

The stream sends every stored line, then new ones as they arrive (within about half a second),
then `end` once the deployment has finished and every line was sent. A browser that reconnects
sends `Last-Event-ID` and resumes after it. Each poll opens and closes its own database session,
so a long stream holds no connection. Logs belong to the deployment's project, and only the
project's owner can read them, as with every other deployment endpoint.

## API

New and changed in Phase 2. All paths start with `/api`.

| Method and path                                   | Notes                                                    |
| ------------------------------------------------- | -------------------------------------------------------- |
| `POST /deployments`                               | Body `{project, environment?, branch?}`. Same as `POST /projects/{slug}/deployments` |
| `GET /deployments`, `GET /deployments/{id}`       | Now include `attempt`, `cancel_requested`, `commit_author`; detail adds `build_plan` |
| `POST /deployments/{id}/cancel`                   | Queued: cancelled at once. Running: stops within seconds |
| `GET /deployments/{id}/logs/stream`               | Live log, see above                                      |
| `GET /deployments/{id}/artifact`                  | The `.tar.gz`, checksum-verified, header `X-Checksum-SHA256` |
| `GET /github/status`                              | Whether a GitHub App is set up and this account linked   |
| `POST /github/connect`                            | Returns GitHub's sign-in address                         |
| `GET /github/callback`                            | Where GitHub returns; redirects to the dashboard         |
| `DELETE /github/connection`                       | Unlink, and revoke the authorization on GitHub           |
| `GET /github/repositories?query=`                 | Repositories the app can read for you, searchable        |
| `GET /github/repositories/{owner}/{repo}/branches`| Works without linking for public repositories            |
| `GET /github/repositories/{owner}/{repo}/commit?ref=` | A commit: SHA, message, author, date                 |
| `POST /github/detect`                             | Detection preview through GitHub's API; nothing cloned   |
| `PUT /projects/{slug}/repository`, `POST /projects` | Confirm GitHub repositories (see GitHub, below)        |

Project build settings accept `framework: "auto"` with empty `output_directory` and
`node_version`. Deployment statuses in filters are the eight listed above; `succeeded` is gone.

## GitHub

The platform uses a **GitHub App**, not an OAuth App: user tokens expire, access is limited to the
repositories a person installs the app on, and clone tokens are per repository and read-only.
Nobody's GitHub password is asked for or stored.

**Linking an account.** `POST /github/connect` creates a `state` value: signed, valid for 10
minutes, naming the user, and matched to an HttpOnly cookie set for `/api/github`. GitHub sends
the browser back to `/api/github/callback`, which accepts it only from the same signed-in user and
the same browser, exchanges the code, and stores the access and refresh tokens sealed with
AES-256-GCM, bound to their row (`github_accounts`). Expired access tokens are refreshed when
needed. `rotate-keys` also re-encrypts them.

**Attaching a repository.** When a GitHub address is saved, GitHub must show it to the person
(their token, or anonymously for public repositories). A private repository also needs the app
installed on it, and its installation is recorded. If GitHub is unreachable, the repository is
saved as public, and a private one then fails to clone. Replacing a repository clears everything
recorded about the previous one.

**Creating the app** (an administrator, once):

1. GitHub → Settings → Developer settings → GitHub Apps → New GitHub App.
2. Callback URL: `<PWEB_PUBLIC_URL>/api/github/callback`. Turn on "Expire user authorization
   tokens". Webhook: off, or on with URL `<PWEB_PUBLIC_URL>/api/webhooks/github`, a secret in
   `PWEB_GITHUB_WEBHOOK_SECRET`, and the push event, to deploy on push (see
   [Hosting architecture](HOSTING_ARCHITECTURE.md)).
3. Repository permissions: **Contents: Read-only** (Metadata: Read-only is automatic). Nothing
   else.
4. Create it, generate a client secret and a private key, and fill in `.env`:
   `PWEB_GITHUB_APP_ID`, `PWEB_GITHUB_APP_SLUG` (from the app's address),
   `PWEB_GITHUB_CLIENT_ID`, `PWEB_GITHUB_CLIENT_SECRET`, and `PWEB_GITHUB_PRIVATE_KEY` (the PEM on
   one line with `\n` between lines). Then `docker compose up --detach`.

Without the app, public repositories still work: branches, commits and detection previews use
GitHub's anonymous API (60 requests an hour per address).

## Configuration

Set in `.env`; defaults in brackets.

| Variable                                    | Meaning                                                      |
| ------------------------------------------- | ------------------------------------------------------------ |
| `PWEB_BUILD_MEMORY_MB` [2048]               | Memory for a step's processes                                |
| `PWEB_BUILD_CPUS` [2]                       | CPUs per step                                                |
| `PWEB_BUILD_PIDS` [1024]                    | Processes per step                                           |
| `PWEB_BUILD_DISK_MB` [2048]                 | Workspace size (checkout, dependencies, output)              |
| `PWEB_BUILD_TMP_MB` [256]                   | `/tmp` in each step                                          |
| `PWEB_BUILD_TIMEOUT_SECONDS` [900]          | Whole build, all steps                                       |
| `PWEB_BUILD_NETWORK_DURING_BUILD` [false]   | Give the build command network access                        |
| `PWEB_BUILD_MAX_OUTPUT_MB` [512], `PWEB_BUILD_MAX_OUTPUT_FILES` [50000] | Output limits     |
| `PWEB_BUILD_LOG_MAX_LINES` [20000]          | Lines kept per deployment                                    |
| `PWEB_WORKER_CONCURRENCY` [1]               | Builds at once in one worker                                 |
| `PWEB_WORKER_MAX_ACTIVE` [4]                | Builds at once across all workers                            |
| `PWEB_WORKER_MAX_PER_OWNER` [2]             | Builds at once per account                                   |
| `PWEB_WORKER_MAX_ATTEMPTS` [3]              | Attempts before a lost or failing-infrastructure build fails |
| `PWEB_WORKER_LEASE_SECONDS` [90], `PWEB_WORKER_HEARTBEAT_SECONDS` [5] | Lease length and refresh rate |
| `PWEB_ARTIFACTS_DIR`                        | Artifact storage (`/var/lib/pweb/artifacts` in containers, `.data/artifacts` in a checkout) |
| `PWEB_PUBLIC_URL` [http://localhost:3000]   | Where GitHub sends people back                               |
| `PWEB_GITHUB_*`                             | See GitHub, above                                            |
| `PWEB_DOCKER_GID` [0]                       | On Linux, the group of `/var/run/docker.sock`                |

A step's memory limit is `MEMORY + DISK + TMP`. With the defaults that is 4.25 GB per running
build at most, which is why one build at a time is the default on a laptop.

## Tests

```powershell
cd backend
uv run pytest -m "not docker"          # everything that needs only PostgreSQL
uv run pytest -m docker                # real builds: needs Docker and the internet
uv run pytest -m "docker and not network"   # real builds without reaching GitHub
```

Docker tests are in `backend/tests/engine/` (not `build/`: pytest skips folders of that name)
and skip when Docker is not running. They build the sample apps in `backend/tests/samples/` (made with `npm create vite`, `ng new`, and by hand), turned into real
git repositories at test time: through the API, the queue, the worker, the sandbox, packaging and
the artifact download, with nothing faked. One test deploys a public GitHub repository over
HTTPS.

| Scenario                         | Test                                                         | Checks                                  |
| -------------------------------- | ------------------------------------------------------------ | --------------------------------------- |
| Vite React app                   | `test_vite_react_app`                                        | `npm ci`, offline `vite build`, statuses in order, checksum, logs per step, no leftovers |
| Vue app                          | `test_vue_app`                                               | detected as Vite + Vue, builds          |
| Angular app                      | `test_angular_app`                                           | output folder read from angular.json    |
| Static HTML                      | `test_static_site`                                           | no install or build, `.git` not published |
| Local commit (git bundle)        | `test_a_git_bundle_builds_like_a_clone`                      | only committed files, commit recorded   |
| Manual overrides                 | `test_manual_override_wins`                                  | project settings beat detection, Node 22 image |
| Invalid repository               | `test_invalid_repository_fails_at_detection`                 | fails before installing, clear reason   |
| Failed build                     | `test_failed_build_reports_the_compiler_error`               | real compiler error in the log          |
| Missing build output             | `test_missing_build_output`, `test_output_without_index_html` | named reason                           |
| Path traversal                   | `test_output_folder_symlink_to_root_is_refused`, `test_links_inside_the_output_are_never_published`, `test_app_folder_symlink_out_of_the_repository_is_refused`, `test_output_folder_from_config_cannot_leave_the_app`, `tests/unit/test_packager.py` | refused or dropped, never followed |
| Build timeout                    | `test_build_timeout`                                         | killed at the deadline, cleaned up      |
| Stop or deadline during start    | `tests/unit/test_operations.py` (`*_during_container_creation_*`) | the kill is retried until the container is gone |
| Disk limit                       | `test_disk_limit`                                            | `ENOSPC` reported as the disk limit     |
| Sandbox                          | `test_sandbox_isolation_and_log_redaction`                   | from inside a build: uid 1000, no capabilities, read-only root, no socket, no network, no platform secrets, cgroup limits; secret redacted |
| Cancel while building            | `test_cancelling_a_running_build`                            | stops within seconds, cleaned up        |
| Real GitHub repository           | `test_public_github_repository_end_to_end`                   | branches, preview, exact commit, HTTPS clone, artifact |
| Queue                            | `tests/worker/test_queue.py`                                 | no double claims, limits, leases, sweeper, retries, NOTIFY |
| GitHub App                       | `tests/integration/test_github.py`                           | OAuth state, encrypted tokens, refresh, private repositories, scoped tokens, revocation (against a fake GitHub) |
| Live logs, artifacts, API        | `tests/integration/test_build_api.py`                        | SSE backlog, live follow, resume, privacy, checksum checks |
| Detection                        | `tests/unit/test_detection.py`                               | every framework, package manager, Node range, override rule |

The browser tests (`tests/e2e`) deploy `mdn/beginner-html-site-styled` from the dashboard with the
real worker and read its live log, and `workflow.spec.ts` runs the whole product: sign up, import
`mdn/todo-react`, configure its build, deploy, watch the live log, open the site, commit locally,
deploy the commit, roll back. See [Testing](TESTING.md).

## Monitoring

Each failed build records the step it stopped in (`failed_step`). The Monitoring page and
`/api/metrics` report finished builds, success rate, build time and queue wait (median and 95th
percentile), failures by step and the latest failures, per 24 hours, 7 days or 30 days. The
worker also reports its Docker host every 30 seconds: the engine, the platform's containers with
their state, health, CPU, memory and processes, and running build containers. See
[API reference](API_REFERENCE.md#insights-health-monitoring-and-administration).

## Known limits

- One worker host: the sweeper's clean-up removes containers on its own Docker host only. Several
  workers on several hosts are safe for the queue, but a dead host's containers need that host.
- No shared dependency cache between builds, on purpose: one build could poison another's. Builds
  therefore download their dependencies each time.
- The builder image has git but no compilers, so packages that compile native code during install
  fail. Most frontend packages ship prebuilt binaries.
- The GitHub App flow was tested against a faithful fake of GitHub's API, not a live app, because
  creating one needs an administrator's GitHub account. Public GitHub access was tested live.
- Pushes start deployments through webhooks since Phase 3 ([Hosting architecture](HOSTING_ARCHITECTURE.md#automatic-redeployment-github-webhooks)).
