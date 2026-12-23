# PWeb Deployment

A self-hosted platform for deploying frontend applications, built only from free and open source
parts. Point it at a Git repository; it detects the framework, builds the app in a locked-down
container while you watch the log live, and serves the result at its own address on this computer.
Every deployment is kept, so switching production and rolling back take a second.

These addresses exist only on this computer; nothing here is reachable from the internet.

## Start on Windows

You need [Docker Desktop](https://www.docker.com/products/docker-desktop/). In PowerShell, in this
folder:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\start.ps1
```

The script starts Docker Desktop if needed, creates `.env` with new secrets the first time, checks
the ports, builds and starts every service, waits until all are healthy and prints the addresses.
Add `-Open` to open the dashboard, and `-TrustCertificate` to trust the local HTTPS authority.
Stop with `powershell -File scripts\stop.ps1` (your data is kept).

Open <http://localhost:3000> and create an account. **The first account becomes the
administrator.** Deployed sites open at `https://<project>.localhost` (`http://` works too).

On macOS or Linux: `sh scripts/setup-env.sh`, then `docker compose up --build --detach`.

## What it does

| Area | Features |
| --- | --- |
| Projects | Import a repository (public GitHub repositories without setup; private ones through a GitHub App), framework detection with a preview before the first build, build settings with overrides, encrypted environment variables, custom domains with TXT verification |
| Builds | Vite, React, Vue, Angular, Svelte, Next.js static export and plain HTML; npm, pnpm and yarn (Bun projects install with npm); Node.js 22, 24 or 26. Each step in its own container with no capabilities, a read-only root, CPU, memory, disk and time limits, and no network while building. Retries, cancellation, a queue with fair limits |
| Live logs | Streamed as they are written, searchable, filterable by step, with errors and warnings marked; secrets are redacted before they are stored |
| Hosting | Every successful build at its own address, one live per project, atomic switching, rollback, redeploy, HTTPS with a local authority, single-page-app fallback, deploy on push (GitHub webhooks), local commits (`scripts\deploy-local.ps1`) |
| Dashboard | Overview, projects, deployment history with filters and paging, analytics, account sessions, dark and light themes, phone to desktop, keyboard command menu (Ctrl+K) |
| Operations | Platform health, Monitoring page (containers, CPU and memory, build metrics, failures), Prometheus metrics, searchable audit trail, rate limits, structured logs |

## How it fits together

```mermaid
flowchart LR
  you([Browser]) -->|localhost:3000| frontend[Next.js dashboard]
  you -->|"project.localhost"| gateway[Traefik gateway]
  frontend -->|/api| backend[FastAPI API]
  gateway -->|/api| backend
  gateway --> sites[Nginx: deployed sites]
  backend --> postgres[(PostgreSQL)]
  worker[Build worker] --> postgres
  worker -->|Docker socket| builds[Build containers]
  hosting[Hosting agent] --> postgres
  hosting -->|releases, routes, certificates| sites
```

[Architecture](docs/ARCHITECTURE.md) explains each part.

## Folders

| Folder | Contents |
| --- | --- |
| `frontend/` | Next.js dashboard and website |
| `backend/app/` | FastAPI API (`api/`, `services/`, `models/`), build worker (`worker/`), hosting agent (`hosting/`), command line (`cli.py`) |
| `backend/builder/` | The build image and the scripts that run inside build containers |
| `backend/migrations/` | Database migrations (Alembic) |
| `backend/tests/` | Unit, integration, database, worker, Docker build (`engine/`) and Compose (`stack/`) tests |
| `infrastructure/` | Traefik and Nginx configuration |
| `scripts/` | `start.ps1`, `stop.ps1`, `deploy-local.ps1` / `.sh`, `setup-env.ps1` / `.sh` |
| `tests/e2e/` | Playwright browser tests, including the full workflow |
| `docs/` | The documentation below |

## Documentation

| Document | For |
| --- | --- |
| [Local setup](docs/LOCAL_SETUP.md) | Starting, everyday commands, working on the code |
| [Architecture](docs/ARCHITECTURE.md) | Services, data model, API overview, observability |
| [Deployment engine](docs/DEPLOYMENT_ENGINE.md) | The pipeline, worker, sandbox, detection, artifacts, live logs, GitHub |
| [Hosting architecture](docs/HOSTING_ARCHITECTURE.md) | Publishing, switching, rollback, domains, HTTPS, webhooks |
| [API reference](docs/API_REFERENCE.md) | Every endpoint, access, limits, errors, streaming, metrics |
| [Security](docs/SECURITY.md) | Threat model, controls, the audit and what remains |
| [Testing](docs/TESTING.md) | Every test suite, how to run it, latest results |
| [Troubleshooting](docs/TROUBLESHOOTING.md) | Symptoms and fixes |
| [Production readiness](docs/PRODUCTION_READINESS.md) | Checklist and the limits of local hosting |
