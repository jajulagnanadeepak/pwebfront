# Troubleshooting

Start with two commands; most problems show up in one of them:

```powershell
docker compose ps                      # every service: running, healthy?
curl.exe -s http://localhost:3000/api/health
```

Administrators get the same health checks with details, the containers' CPU and memory, and the
latest failures on the **Monitoring** page. Every API error that is not your fault ends with
`Reference: <request id>`; find its log line with:

```powershell
docker compose logs backend | Select-String <request id>
```

Logs of one service: `docker compose logs -f --tail 200 <service>`, where the services are
`postgres`, `migrate`, `backend`, `worker`, `hosting`, `frontend`, `sites` and `gateway`.

## Starting

| Symptom | Cause and fix |
| --- | --- |
| `start.ps1`: "Docker is not installed" | Install Docker Desktop and start it once so it finishes its setup |
| `start.ps1`: "Docker Desktop did not start within 5 minutes" | Open Docker Desktop and look at its own error (often WSL 2 needs an update: `wsl --update`) |
| `start.ps1`: "port 80 ... is used by ..." | Another program holds a port. Pick free ones in `.env` (`PWEB_FRONTEND_PORT`, `PWEB_BACKEND_PORT`, `PWEB_GATEWAY_PORT`, `PWEB_DB_PORT`, `PWEB_SITES_HTTP_PORT`, `PWEB_SITES_HTTPS_PORT`). If you change the dashboard or gateway port, update `PWEB_ALLOWED_ORIGINS` and `PWEB_PUBLIC_URL` to match. Find the program: `Get-NetTCPConnection -LocalPort 80 -State Listen \| Select OwningProcess; Get-Process -Id <id>` |
| `docker compose up --build` fails once with "image ... already exists" | Two services share the backend image and parallel builds race on its name. Run it again (`start.ps1` retries by itself) |
| `Run scripts/setup-env first` | `.env` is missing: `powershell -ExecutionPolicy Bypass -File scripts\setup-env.ps1` |
| `migrate` exits with an error, `backend` never starts | `docker compose logs migrate`. "password authentication failed" means `.env` was recreated after the database volume was made: restore the old `.env`, or start over with `scripts\stop.ps1 -RemoveData` (deletes all data) |
| A service stays `starting` or `unhealthy` | `docker compose logs <service>`. The backend waits for PostgreSQL and the migration; the frontend for the backend; the gateway for the frontend, sites and hosting agent |
| Settings in `.env` seem ignored (another sites domain, secrets, origins) | Docker Compose prefers variables set in your shell to `.env`. Check `Get-ChildItem Env:PWEB_*` (or `env \| grep PWEB_`), remove them, and run `docker compose up --detach` again. The hosting agent then puts addresses and certificates back as they were |
| Everything is up but the dashboard says "Could not reach the server" | The backend is not healthy, or the frontend was built for another API address. `docker compose logs frontend backend` |

## Accounts

| Symptom | Fix |
| --- | --- |
| Forgot the password | `docker compose exec backend python -m app.cli reset-password --email you@example.com` (asks for the new one; ends every session) |
| "Too many failed attempts. Try again in 15 minutes." | Ten wrong passwords for that email in 15 minutes. Wait, or reset the password as above |
| "Too many sign-in attempts from this address." (429) | 60 sign-ins or sign-ups from one address in 5 minutes. Wait for the time in the message |
| No administrator left (the account was deleted or disabled) | `docker compose exec backend python -m app.cli set-role --email you@example.com --role admin` |
| Signed out unexpectedly | Sessions last `PWEB_SESSION_HOURS` (12). Changing the password, "Sign out all other sessions", or an administrator disabling the account ends sessions. Upgrading to the Phase 4 schema ended every older session once |
| "Sign-up is turned off" | `PWEB_ALLOW_REGISTRATION=false` in `.env` |

## Builds

The deployment page names the step that failed and the reason; the build log has the detail.

| Step | Typical message | What to do |
| --- | --- | --- |
| Queued forever | "No build worker is running" banner | `docker compose logs worker`. On Linux the worker needs the Docker socket's group: set `PWEB_DOCKER_GID` (`getent group docker`). The first build after an update also builds the builder image, which takes a few minutes |
| Clone | "Could not read the repository" | The address is wrong, the repository is private (needs the GitHub App), or the branch does not exist |
| Clone | "Cloning kept failing because of network problems" | No internet from Docker. Check Docker Desktop's network and proxy settings |
| Before building | "GitHub's limit on requests is used up for about N more minutes" | Without a GitHub App, GitHub allows 60 API requests an hour from your address, shared by everything on this computer (checking a repository, deploying, webhooks). Wait for the time given, or add a GitHub App (5,000 an hour) |
| Detect | "Found neither package.json nor index.html" | Set the App folder to the subfolder that holds the app |
| Detect | "... renders pages on a server, which this platform does not host yet" | Server-rendered Next.js, Nuxt, Remix, SvelteKit or Astro. Configure a static export (`output: "export"` for Next.js) |
| Install | exit code, `ERR!`, `lockfile` | Commit a lockfile that matches `package.json`, or override the install command (Settings) |
| Build | the compiler's error, then "The build command failed with exit code 1." | Fix the code; it fails the same way locally with the same Node.js version |
| Build | "ran out of memory" / exit code 137 | Raise `PWEB_BUILD_MEMORY_MB` |
| Build | "took longer than 15 minutes" | Raise `PWEB_BUILD_TIMEOUT_SECONDS` |
| Build | `ENOTFOUND`, `fetch failed` during the build command | The build command has no network by design. Download in the install step, or set `PWEB_BUILD_NETWORK_DURING_BUILD=true` |
| Build | "No space left on device" | Raise `PWEB_BUILD_DISK_MB` |
| Package | "The output folder dist does not exist after the build" | The framework writes elsewhere. Set the Output folder (Angular 17+: `dist/<name>/browser`) |
| Package | "The output has no index.html" | Point the Output folder at the folder that holds `index.html` |
| 409 "already building this commit" | A build of that commit is running | Wait for it or cancel it |

Rebuild after a fix with **Redeploy** (the same commit) or **New deployment** (the branch's latest).

## Sites

| Symptom | Cause and fix |
| --- | --- |
| `https://<project>.localhost` shows a certificate warning | The local authority is not trusted. Use `http://`, or trust it: `scripts\start.ps1 -TrustCertificate` (or the manual steps in [Hosting architecture](HOSTING_ARCHITECTURE.md#local-urls-dns-and-https)) |
| The name does not resolve (macOS, Linux, old Windows) | Add `127.0.0.1 <project>.localhost` to the hosts file (no wildcards there) |
| "Nothing is served here" page | No deployment of that project is live, or the address is wrong. The project page shows its addresses; **Make live** or **Redeploy** |
| A new build finished but the old version still shows | It is published at its own address but not live: automatic publishing is paused after a rollback (the project page says so), or the build was a preview. Use **Make live**, or turn automatic publishing back on |
| Blank page, scripts or styles 404 | The app expects another base path. Vite: `vite build --base=/` (or `base: "/"`); Create React App: remove `homepage`; Angular: `--base-href /` |
| Routes other than `/` give 404 on reload | Turn on the single-page app fallback (Settings → Hosting) |
| Release "failed" on the deployment page | Its archive could not be unpacked (`release_error` says why). `docker compose logs hosting` |
| Sites do not update at all | The hosting agent is down: Monitoring shows it; `docker compose logs hosting`. Sites keep serving what they served |

## Live logs and the dashboard

| Symptom | Fix |
| --- | --- |
| The build log appears all at once at the end | A proxy is buffering or compressing it. The API sends `Cache-Control: no-transform`; a proxy of your own must pass `text/event-stream` through unbuffered (Nginx: `proxy_buffering off`) |
| "Connection lost, reconnecting" | The API restarted; the browser reconnects and resumes after the last line by itself |
| A script (Python, PowerShell) takes about 2 seconds per new connection to `localhost` or `<project>.localhost` | Windows resolves those names to `::1` first, Docker publishes on `127.0.0.1` only, and a refused IPv6 connection takes about 2 seconds before the client falls back. Browsers and curl try both at once and are not affected. In scripts, use `http://127.0.0.1:3000`, and for sites `http://127.0.0.1` with a `Host: <project>.localhost` header |
| Pages load slowly the first time after a start | Next.js compiles nothing at run time, but the first API calls warm PostgreSQL's cache. If it stays slow, check the Monitoring page's API request times |

## Disk space

```powershell
docker system df                       # images, containers, volumes, build cache
docker builder prune                   # BuildKit cache (the builder image is rebuilt when needed)
docker image ls pweb-builder           # one builder image per Node.js version in use
```

Per project the platform keeps `PWEB_HOSTING_KEEP_RELEASES` (10) unpacked releases and
`PWEB_ARTIFACT_KEEP` (20) archives besides the live deployment; lower them to save space.
Monitoring shows how much the archives and the database use.

## Tests

| Symptom | Fix |
| --- | --- |
| Backend tests fail with "database pweb_test is being accessed" | Two pytest runs at once share that database. Run one at a time |
| 25 hosting tests are skipped on Windows | They need symbolic links, which Windows allows only with Developer Mode or as administrator. Run them in the Linux image (see [Testing](TESTING.md)) |
| Docker tests are skipped | Docker is not running, or `-m "not docker"` was given |
| A Playwright test times out on "Create account" | Running the Docker build tests at the same time slows Argon2 enough to miss the 5-second check. Run them one after the other |
| Playwright cannot find a browser | Install one (`npx playwright install chromium`) or point `PWEB_E2E_BROWSER` at Edge or Chrome |

## Starting over

```powershell
powershell -File scripts\stop.ps1                 # stop; keeps every account, build and site
powershell -File scripts\stop.ps1 -RemoveData     # also delete all data (asks first)
```
