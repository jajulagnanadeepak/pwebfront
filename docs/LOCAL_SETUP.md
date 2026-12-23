# Local setup

Commands are for PowerShell on Windows. They are the same on macOS and Linux unless noted.

## Requirements

- Docker Desktop with Docker Compose. This is all you need to run the platform.
- To run tests or work without Docker: [uv](https://docs.astral.sh/uv/) (it installs Python 3.13) and Node.js 22 or newer.

## First start

One command on Windows:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\start.ps1
```

It checks Docker (and starts Docker Desktop if needed), creates `.env` with new random secrets
the first time, checks that the ports are free, builds and starts every service, waits until all
of them are healthy, checks `/api/health`, and prints the addresses. Options:

| Option | Effect |
| --- | --- |
| `-NoBuild` | Start the images built last time (faster) |
| `-TrustCertificate` | Trust the local HTTPS authority for your Windows user (it can only vouch for `localhost` names) |
| `-Open` | Open the dashboard when ready |
| `-TimeoutSeconds 1200` | Wait longer on a slow first build |

`scripts\stop.ps1` stops everything and keeps the data; `-RemoveData` deletes it (asks first).

The same by hand, and on macOS or Linux:

```powershell
powershell -ExecutionPolicy Bypass -File scripts/setup-env.ps1   # macOS, Linux: sh scripts/setup-env.sh
docker compose up --build --detach
docker compose ps
```

`setup-env` writes `.env` with new random secrets and never overwrites an existing one. **Back up `PWEB_ENCRYPTION_KEY`.** Without it, stored variables cannot be read.

Every service should report `healthy`. `migrate` runs the database migrations and then exits, which is correct.

| Address                                | What it is                                                     |
| -------------------------------------- | -------------------------------------------------------------- |
| <http://localhost:3000>                | Dashboard                                                      |
| <http://localhost:8080>                | The same dashboard through the Traefik gateway                 |
| <http://localhost:3000/api/docs>       | Interactive API reference; the written one is [API reference](API_REFERENCE.md) |
| `https://<project>.localhost`          | A project's live deployment (trust the local CA, or use http)  |
| `http://<project>.localhost`           | The same, without TLS: the local fallback                      |
| `https://<project>--<number>.localhost` | One deployment, while it is published                         |
| `localhost:5433`                       | PostgreSQL, user and database `pweb`                           |

All ports listen on this computer only.

## Everyday commands

```powershell
docker compose up --build --detach     # start, and rebuild after a code change
docker compose logs --follow backend   # read a service's log
docker compose logs --follow worker    # what the build worker is doing
docker compose logs --follow hosting   # what is published and switched
docker compose exec hosting python -m app.hosting once   # one hosting pass, printed
docker compose down                    # stop, and keep all data
docker compose down --volumes          # stop, and DELETE the database
```

### Sample data

The dashboard is empty at first. This adds three projects with invented build history to your account. The interface marks them as sample data everywhere.

```powershell
docker compose exec backend python -m app.cli seed --email you@example.com
docker compose exec backend python -m app.cli unseed --email you@example.com
```

### Forgotten password, lost administrator

There is no email service, so passwords and roles are changed on the server:

```powershell
docker compose exec backend python -m app.cli reset-password --email you@example.com
docker compose exec backend python -m app.cli set-role --email you@example.com --role admin
```

### Deploy a local commit

Without a GitHub App, or for a repository that only exists on this computer, commit and run:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\deploy-local.ps1 -Project <slug> -Path C:\code\my-app
# macOS, Linux: sh scripts/deploy-local.sh <slug> ~/code/my-app
```

It sends the latest commit (never uncommitted files) to the worker as a git bundle, which builds it
in the usual build containers; a production build then goes live like a push. The project needs a
repository address for its settings, but this build comes from the bundle.

### New encryption key

1. In `.env`, move the current key to `PWEB_ENCRYPTION_KEYS_PREVIOUS` and put a new one in `PWEB_ENCRYPTION_KEY` (32 random bytes in base64).
2. `docker compose up --detach`
3. `docker compose exec backend python -m app.cli rotate-keys`
4. Remove the old key from `.env` and run step 2 again.

## Work on the code without rebuilding images

Keep only the database in Docker. The backend reads `.env` from the top folder by itself.

```powershell
docker compose stop frontend backend gateway
docker compose up --detach postgres

cd backend
uv sync
uv run alembic upgrade head
uv run uvicorn app.main:app --reload

# in a second terminal: the build worker (needs Docker)
cd backend
uv run python -m app.worker

# in a third terminal
cd frontend
npm ci
npm run dev
```

After you change a model, create a migration and read it before you apply it:

```powershell
uv run alembic revision --autogenerate -m "describe the change"
uv run alembic upgrade head
```

## Tests and checks

[Testing](TESTING.md) lists every suite, what each covers and the latest results. In short:

Backend tests need the `postgres` service. They create, use and drop a separate database named `pweb_test`, so your data is not touched.

```powershell
cd backend
uv run pytest -m "not docker"   # needs only PostgreSQL
uv run pytest -m docker         # real builds: needs Docker and the internet, about 10 minutes
# The whole suite on Linux, including hosting tests that need symbolic links (Windows skips them):
docker build --target test -t pweb-backend-test .
docker run --rm --network pweb-deployment_data -e PWEB_DB_HOST=postgres -e PWEB_DB_PORT=5432 -e PWEB_DB_PASSWORD=<from .env> pweb-backend-test
uv run ruff check .
uv run ruff format --check .

cd ../frontend
npm ci
npm test
npm run typecheck
npm run lint
npm run build

cd ../tests            # needs the whole stack running
npm ci
npx playwright install chromium
npm test
```

The browser tests create accounts named `e2e-…@example.com` and delete them when they finish. On an empty platform the first test account becomes the administrator, so create your own account first. One of them deploys a public GitHub repository with the real worker, so the stack needs internet access. To use an installed Chrome or Edge instead of Playwright's download, set `PWEB_E2E_BROWSER` to its path.

Do not run two backend test sessions at once: they share the `pweb_test` database.

## Problems

[Troubleshooting](TROUBLESHOOTING.md) covers starting, accounts, builds, sites and tests in
detail. The most common:

- **`Run scripts/setup-env first`**: `.env` is missing. Run the setup script.
- **A port is already in use**: change it in `.env`, for example `PWEB_FRONTEND_PORT=3001`. Add the new address to `PWEB_ALLOWED_ORIGINS`, or the API refuses changes with `bad_origin`.
- **`password authentication failed`**: `.env` was made again while the old database volume still exists. Restore the old `.env`, or delete the data with `docker compose down --volumes`.
- **`<project>.localhost` does not open**: Chrome, Edge, Firefox and Windows 11 resolve `*.localhost` by themselves. Other systems may need lines in the hosts file; see [Hosting architecture](HOSTING_ARCHITECTURE.md#local-urls-dns-and-https).
- **The browser warns about the certificate**: trust the local certificate authority ([how](HOSTING_ARCHITECTURE.md#local-urls-dns-and-https)) or open the `http://` address.
- **Port 80 or 443 is already in use**: set `PWEB_SITES_HTTP_PORT` and `PWEB_SITES_HTTPS_PORT` in `.env` (for example 8081 and 8443). Addresses then include the port.
- **"No hosting agent is running"**: `docker compose up --detach hosting`, then `docker compose logs hosting`. Sites keep serving meanwhile; changes apply once it runs.
- **"No build worker is running"**: start it with `docker compose up --detach worker`, then read `docker compose logs worker`. On Linux, set `PWEB_DOCKER_GID` in `.env` to the group of `/var/run/docker.sock` (`getent group docker`).
- **The first build takes a few minutes**: the worker builds its build image once per Node.js version.
- **A build fails with "ran out of memory" or "disk space"**: raise `PWEB_BUILD_MEMORY_MB` or `PWEB_BUILD_DISK_MB` in `.env` and restart the worker.
