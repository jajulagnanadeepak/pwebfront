# Testing

Nothing in these suites fakes a build or a deployment. Builds run in real Docker containers,
sites are served by the real Nginx and Traefik, and browser tests drive Microsoft Edge (or
Chrome) against the running stack. The only stand-in is GitHub's API for the GitHub App flow
(`backend/tests/github_fake.py`), because a live App needs the owner's GitHub account; public
repositories are cloned from the real GitHub.

## Suites

| Suite | Where | Needs | Runs |
| --- | --- | --- | --- |
| Backend unit | `backend/tests/unit` | Python | detection, redaction, packager, hosting store, crypto, tokens, metrics, host report |
| Backend database | `backend/tests/database` | PostgreSQL | schema, constraints, migrations up and down, concurrent queueing |
| Backend integration | `backend/tests/integration` | PostgreSQL | every API route: accounts, sessions, rate limits, projects, variables, domains, deployments, logs (SSE), GitHub (against a fake), hosting, webhooks, monitoring, audit, query counts |
| Worker | `backend/tests/worker` | PostgreSQL | queue claims under contention, limits, leases, sweeper, retries, orphan clean-up |
| Deployment engine | `backend/tests/engine` (`-m docker`) | Docker, internet | real builds of Vite React, Vue, Angular and static samples, a git bundle, failures, path traversal, timeout, disk limit, sandbox probe, cancel, a real GitHub repository |
| Hosting on Linux | the `test` stage of `backend/Dockerfile` | Docker | the whole non-Docker suite on Linux, including 25 hosting tests that need symbolic links |
| Docker Compose | `backend/tests/stack` (`PWEB_STACK_URL`) | the running stack | service health, both entry points, migrations, serving through restarts, a queue that waits for its worker, `down` and `up` keep everything, container monitoring |
| Frontend | `frontend/src/**/*.test.ts(x)` | Node.js | components, forms, live log reducer, hosting controls, monitoring page, audit log, command menu, formatting |
| Browser | `tests/e2e` | the running stack, internet | sign-up and login, projects, a real build and live log, hosting, rollback, deletion, accessibility (axe) on desktop and phone, health, headers, sessions, keyboard menu, and the whole workflow |

## Running them

```powershell
# Backend (PostgreSQL from the stack must be running)
cd backend
uv run pytest -m "not docker"                 # unit, database, integration, worker (~4 minutes)
uv run pytest -m docker                       # real builds (~15 minutes)
uv run ruff check . ; uv run ruff format --check .

# The same suite on Linux, with the hosting tests that need symbolic links
docker build --target test -t pweb-backend-test .
docker run --rm --network pweb-deployment_data -e PWEB_DB_HOST=postgres -e PWEB_DB_PORT=5432 `
  -e PWEB_DB_PASSWORD=<from .env> pweb-backend-test pytest -m "not docker" -p no:cacheprovider

# Docker Compose integration (restarts services and takes the stack down and up)
$env:PWEB_STACK_URL = "http://localhost:3000"; uv run pytest tests/stack -p no:cacheprovider

# Frontend
cd ../frontend
npm test ; npm run typecheck ; npm run lint ; npm run build

# Browser tests against the running stack (Edge here; any Chromium works)
cd ../tests
$env:PWEB_E2E_BROWSER = "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"
npx playwright test                           # everything (~10 minutes)
npx playwright test e2e/workflow.spec.ts      # only the full workflow (~8 minutes)
```

Before the browser tests start, `tests/e2e/global-setup.ts` waits until `/api/health` says `ok`
and loads the main pages once, so the first test does not race a stack that has just started.

Run one backend suite at a time: they share the `pweb_test` database. Do not run the Docker
build suite and the browser tests together; the load slows sign-up past its 5-second check.

## The full workflow test

`tests/e2e/workflow.spec.ts` does what a person would, in a real browser:

1. **Sign up** through the form.
2. **GitHub**: checks the account page states that this platform has no GitHub App, so public
   repositories are used (creating an App needs the owner's GitHub account).
3. **Select a repository**: `https://github.com/mdn/todo-react`, a real Vite + React app; *Check
   repository* reads it through GitHub's API and previews Vite, yarn and the commands.
4. **Configure** the build: the app's Vite config points its assets at GitHub Pages, so the build
   command is set to `yarn build --base=/`.
5. **Deploy** from the project page.
6. **Watch the live log**: the page reports "Live", lines keep arriving during the build
   (`yarn install`, then `vite build`), and it ends with "Finished in …: ready."
7. **Open the site** at `http://<project>.localhost`: the title and heading are right, and every
   request went to that address (no assets from GitHub Pages).
8. **A new commit**: clones the repository, changes the title and heading, commits.
9. **Redeploy** it with `scripts/deploy-local.ps1`; deployment 2 goes live and the site shows the
   new title.
10. **Roll back** to deployment 1 from the dashboard; automatic publishing pauses.
11. **The site still works**: the old title is back, adding a to-do item works (the app's
    JavaScript runs), and deployment 2 is still served at its own address.

The account and project are deleted at the end. GitHub cannot deliver webhooks to `localhost`,
and the test must not write to anyone's GitHub account, so the new commit is made in a local
clone and sent to the worker as a git bundle: the same build as a push would get.

## Latest results

Run on 2026-12-23 on Windows 11 with Docker Desktop 28.5.1 (12 CPUs, 8 GB for Docker), Python
3.13.3, Node.js 26.14 and Playwright 1.66.1 driving Microsoft Edge.

| Suite | Result | Time |
| --- | --- | --- |
| Backend on Windows (`-m "not docker"`) | **294 passed**, 33 skipped (25 need symbolic links; 8 Compose tests need `PWEB_STACK_URL`) | 2 min 28 s |
| Backend on Linux (test image, same selection) | **319 passed**, 8 skipped (the Compose tests) | 1 min 36 s |
| Deployment engine (`-m docker`, real builds) | **19 passed** | 7 min 26 s |
| Docker Compose (`tests/stack`, running stack) | **8 passed** | 3 min 51 s |
| Frontend (Vitest) | **63 passed**; typecheck, lint and Prettier clean; `next build` succeeds (in the Docker image) | 14 s |
| Browser (Playwright, Edge) | **18 passed** (16 desktop, 2 phone), including the full workflow (4.8 min) | 6 min 54 s |
| Backend lint | `ruff check` and `ruff format --check` clean (114 files) | |

### What the tests found in Phase 4

| Found by | Problem | Fixed |
| --- | --- | --- |
| Engine `test_cancelling_a_running_build` (hung) | A cancel or the build deadline that arrived while Docker was creating a container was lost; the step ran on unchecked | The watchdog retries the kill; two unit tests reproduce the race |
| Manual check of the audit trail | Clients could choose their recorded address through the dashboard's proxy | The proxy deletes forwarding headers |
| Compose `test_data_survives_taking_the_whole_stack_down` | The test process's `PWEB_*` variables reached `docker compose up` (Compose prefers the shell to `.env`), so the stack came back with test settings and sites answered 404 | The tests run Docker with a clean environment and check the settings after the restart; the stack was restored at once, nothing was encrypted with the test key |
| Browser suite, sign-up flow | Under load every API request paused for 2 to 4 seconds at once: Argon2 uses four threads per hash and the API was limited to 2 CPUs, so Docker throttled the whole process; every open page also polled the full health check | The API gets 4 CPUs; the public health answer is reused for 10 seconds |
| Browser suite, workflow | After a day of test runs, GitHub's 60 anonymous requests an hour ran out, and the dashboard said only "GitHub could not be reached" | The API now says the limit is used up, for how long, and that a GitHub App raises it (`github_rate_limited`, `Retry-After`) |
| Clean-up check after the runs | A test run killed mid-build (by a time limit) left its containers; the stack's worker cleans up only its own platform's | The engine suite removes its own instance's leftovers when it starts |
| Workflow test (first runs) | Its own selectors ("Build logs" is "Live logs" while building; `/projects/new` matched the project pattern) | The test |

## Performance

Measured on the same machine with `scripts/measure_performance.py` (a fresh account, a real
project, two real builds, then 40 requests per route). Clients used `127.0.0.1`; see
[Troubleshooting](TROUBLESHOOTING.md) for why `localhost` adds 2 seconds per new connection from
scripts on Windows.

| API route (signed in) | Through the gateway, median / 95th | Through the dashboard proxy, median / 95th |
| --- | --- | --- |
| `GET /api/health/live` | 7.7 / 8.7 ms | 27.1 / 55.6 ms |
| `GET /api/projects` | 28.7 / 39.9 ms | 40.2 / 65.0 ms |
| `GET /api/dashboard` | 23.6 / 31.6 ms | 42.0 / 61.1 ms |
| `GET /api/deployments?limit=25` | 14.4 / 19.1 ms | 48.7 / 83.0 ms |
| `GET /api/deployments/{id}` | 16.1 / 20.4 ms | 49.2 / 70.3 ms |
| `GET /api/deployments/{id}/logs?limit=1000` | 14.3 / 17.7 ms | 55.8 / 81.9 ms |
| `GET /api/projects/{slug}/hosting` | 18.2 / 23.9 ms | 79.4 / 98.3 ms |
| `GET /api/health` (8 checks, 2 over HTTP) | 34.5 / 44.1 ms | 139.3 / 189.3 ms |
| Log stream of a finished build, first event | 17.8 ms | 32.2 ms |

The dashboard's Next.js proxy adds 20 to 60 ms per call; the gateway routes `/api` straight to the
API. Database reads use a fixed number of statements whatever the number of projects
(`test_performance.py`: at most 8 per page).

| Hosting | Result |
| --- | --- |
| Serving a site, 10 at a time | 626 requests/s, median 15 ms, 95th 22 ms, 0 errors (1,000 requests) |
| Serving a site, 50 at a time | 227 requests/s, median 198 ms, 95th 453 ms, 0 errors (2,000 requests; Nginx and Traefik have 1 CPU each, and the client shares the machine) |
| Roll back, then forward | API 114 ms and 73 ms; visitors get the other release 0.63 s and 0.58 s after the request |
| Build finished to live | 0.08 to 0.4 s |
| Queue wait (idle worker) | 0.1 to 0.6 s |

| Real build | Total | Clone | Install | Build | Package |
| --- | --- | --- | --- | --- | --- |
| `mdn/beginner-html-site-styled` (plain HTML) | 14.0 s | 4.0 s | | | 2.2 s |
| `mdn/todo-vue` (Vite + Vue, npm, Node 24) | 35.8 s | 3.3 s | 18.6 s | 4.6 s | 2.5 s |
| `mdn/todo-react` (Vite + React, yarn, Node 26) | 119.1 s | 3.5 s | 95.0 s | 11.7 s | 2.6 s |
| Angular 22 sample (engine test) | 77.6 s | | | | |

Installing from the internet dominates: there is no shared dependency cache, on purpose (one
build must not be able to poison another's). Idle, the platform's seven running containers use
about 600 MB of memory together (Monitoring page).
