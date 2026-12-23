# Production readiness

PWeb Deployment is complete as a **local** platform: one computer, `*.localhost` addresses,
Docker Desktop. This checklist says what is already in place for running it as a shared service,
and what must change first. **Done** items are built and tested; **To do** items are not built.

## Checklist

### Configuration and secrets

| | Item |
| --- | --- |
| Done | Secrets come from the environment; `.env` is created with random values and is ignored by Git and by Docker build contexts |
| Done | The API refuses to start in production without `PWEB_COOKIE_SECURE=true`, and with a JWT secret under 32 characters |
| Done | Encryption keys rotate without downtime (`PWEB_ENCRYPTION_KEYS_PREVIOUS`, `app.cli rotate-keys`) |
| To do | Keep secrets in a secret manager (Docker secrets, Vault, a cloud KMS) instead of `.env` |
| To do | Back up `PWEB_ENCRYPTION_KEY` apart from the database: without it, variables cannot be read |

### Network and TLS

| | Item |
| --- | --- |
| Done | Every port is published on 127.0.0.1; the database and the worker are on an internal network |
| Done | Security headers on the dashboard and API; Origin check; SameSite cookies |
| To do | Publish only the gateway (80, 443) on the public interface; never publish the API, frontend or database ports |
| To do | Real certificates: an ACME resolver in Traefik (see [Hosting architecture](HOSTING_ARCHITECTURE.md#public-domains-and-dns-later)); HTTP to HTTPS redirect and HSTS on the dashboard |
| To do | Serve sites from a separate registrable domain from the dashboard (`*.example-sites.net` vs `app.example.com`) |
| To do | Set `PWEB_PUBLIC_URL`, `PWEB_ALLOWED_ORIGINS` and `PWEB_SITES_DOMAIN` to the public names |

### Build isolation

| | Item |
| --- | --- |
| Done | One locked-down container per build step, with limits, no socket, no network while building, secrets on stdin, redacted logs |
| To do | Run the worker on a separate host or VM from the API and the database; the Docker socket is root on its host |
| To do | Add gVisor or Kata (`--runtime`) or rootless Docker for untrusted public users |
| To do | An egress proxy allow-list for the install step (npm registry, GitHub) |
| To do | A shared dependency cache (each build installs from scratch today) |

### Data

| | Item |
| --- | --- |
| Done | Migrations run before the API starts; all are reversible and tested both ways |
| Done | Database constraints enforce the rules that matter (one live deployment, live implies released, unique subdomains) |
| Done | Retention bounds artifacts and releases per project; housekeeping removes ended sessions and old rate-limit counts |
| To do | Scheduled PostgreSQL backups (`pg_dump` or WAL archiving) with a tested restore |
| To do | Back up the `artifacts` volume, or move artifacts to object storage (S3-compatible) |
| To do | Managed PostgreSQL, or a replica, for failover |

### Operations

| | Item |
| --- | --- |
| Done | Health checks on every container; `/api/health` for the whole platform; restart policies |
| Done | Prometheus metrics at `/api/metrics` (token or administrator), monitoring page, audit trail |
| Done | Structured logs (`PWEB_LOG_FORMAT=json`) with request ids, without query strings |
| Done | Rate limits, body limits, container resource limits |
| Done | Builds survive a worker crash (leases, retries); sites keep serving with the API, database or agent down (tested) |
| To do | A Prometheus server and alerting (health check not `ok`, queue wait, failure rate, disk) |
| To do | Ship logs to a central store (Loki, ELK) |
| To do | More than one API process or host behind the gateway; the API is stateless apart from in-process request counters |
| To do | Outbound email (password reset, build notifications); today the CLI resets passwords |

### Product

| | Item |
| --- | --- |
| Done | Static frontends (Vite, React, Vue, Angular, Svelte, Next.js static export, plain HTML); deployment history; rollback; webhooks |
| To do | A live GitHub App (create it with the platform owner's GitHub account; steps in [Deployment engine](DEPLOYMENT_ENGINE.md#github)) |
| To do | Server-rendered apps (Next.js, Nuxt, SvelteKit) |
| To do | Teams and roles beyond administrator and member |
| To do | Visitor analytics for deployed sites |

## Limits of the local hosting environment

- **Addresses exist only on this computer.** `*.localhost` resolves to the loopback address, and
  every port listens on 127.0.0.1. Nobody else can open the sites; GitHub cannot deliver webhooks
  (use a tunnel for that, see [Hosting architecture](HOSTING_ARCHITECTURE.md#automatic-redeployment-github-webhooks)).
- **HTTPS uses a local certificate authority**, trusted only where you import it. Browsers warn
  otherwise; `http://` always works.
- **One machine does everything.** The builds share CPU, memory and disk with the dashboard and the
  sites. Builds are limited (2 CPUs, 2 GB, 15 minutes by default) and run one at a time
  (`PWEB_WORKER_CONCURRENCY=1`).
- **Docker Desktop** runs containers in a virtual machine: on Windows, published ports go through
  its proxy, every local visitor appears with the same address, and file access on volumes is
  slower than on Linux.
- **Builds have internet access while installing**, and can reach `host.docker.internal` (your
  computer) on Docker Desktop.
- **Windows cannot create symbolic links** without Developer Mode, so 25 hosting tests run in the
  Linux test image instead of on the host. The platform itself runs in Linux containers and is
  unaffected.
- **No email**: password resets happen from the command line.
