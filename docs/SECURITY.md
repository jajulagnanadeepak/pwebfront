# Security

PWeb Deployment builds and serves code that other people wrote. This page describes the threat
model, every control and where it lives, the Phase 4 audit (what was checked, what was found and
fixed, and how it was verified), and what remains before the platform faces the internet.

## Threat model

| Who | Wants to | Main controls |
| --- | --- | --- |
| A repository's code (build scripts, dependencies) | Escape its build, read platform secrets, attack the host or other builds | Per-step containers: no capabilities, read-only root, user 1000, no Docker socket, memory/CPU/process/disk/time limits, no network while building; secrets on stdin only; redacted logs |
| A deployed site's visitors and its JavaScript | Read or change the dashboard, other sites, or the platform | Each site is its own origin (`<project>.localhost`), served read-only by Nginx; no CORS on the API; SameSite cookies; Origin check; strict headers on the dashboard |
| Another account on the platform | See or change projects they do not own | Every project route checks ownership and answers 404, the same as a missing one |
| Someone on the network | Guess passwords, replay sessions, forge webhooks, flood the API | Argon2id, lockout and rate limits, server-side sessions, HMAC webhooks with replay protection, body limits |
| Someone with a copy of the database | Read secrets | Variables, GitHub tokens and webhook secrets sealed with AES-256-GCM, bound to their row; passwords hashed |

## Controls

### Accounts and sessions

- **Passwords** are hashed with Argon2id (`argon2-cffi` defaults: 64 MiB, 3 passes). Unknown
  emails are checked against a dummy hash, so both cases take the same time. 10 to 128 characters.
- **Sessions** are rows in `user_sessions`. The cookie (`pweb_session`, HttpOnly, SameSite=Lax,
  Secure when `PWEB_COOKIE_SECURE=true`, which production requires) holds an HS256 token with
  audience, expiry and the session id. A request counts only if the token is valid **and** its row
  is open and unexpired **and** the account is active **and** the account's token version matches.
  Logging out ends the row, so a copied cookie stops working at once. People can list their
  sessions (browser, address, last use) and end any of them. Changing the password ends all of
  them; an administrator disabling an account ends all of theirs.
- **Lockout**: 10 failed logins for one email in 15 minutes block that email until the window
  passes (recorded in the audit trail as hashed emails). On top, sign-in and sign-up share a limit
  per address (60 in 5 minutes), because Argon2 is deliberately expensive.
- **The first account** becomes the administrator. `python -m app.cli set-role` recovers
  administration from the server; it refuses to demote the last administrator and is audited.

### Requests

- **Cross-site requests**: unsafe methods with an `Origin` outside `PWEB_ALLOWED_ORIGINS` get 403,
  and the session cookie is SameSite=Lax. Deployed sites are different sites from the dashboard
  (`shop.localhost` vs `localhost`), so their scripts get neither the cookie nor a readable answer.
- **Rate limits** per address, account or project (see [API reference](API_REFERENCE.md#conventions)),
  counted in PostgreSQL so all API processes share them; 429 with `Retry-After`.
- **Body limits**: 1 MB (5 MB for webhooks), checked on `Content-Length` and again while reading,
  so a chunked upload cannot exhaust memory.
- **Client addresses** for limits and the audit trail: the API believes `X-Forwarded-For` only
  from Docker's private ranges (`PWEB_TRUSTED_PROXIES`). The gateway (Traefik) replaces any
  forwarded headers a client sends; the dashboard's own proxy deletes them (`frontend/src/proxy.ts`).
- **Headers**: the dashboard sends a Content Security Policy (`default-src 'self'`,
  `frame-ancestors 'none'`, `object-src 'none'`, `form-action 'self'`), `X-Frame-Options: DENY`,
  `Permissions-Policy`, `Cross-Origin-Opener-Policy` and `Referrer-Policy`. The API adds
  `nosniff`, `DENY`, `no-referrer`, `Cross-Origin-Resource-Policy: same-origin` and `no-store`.
- **Errors** never echo submitted values (passwords, variable values). Unexpected errors answer
  a request id, never a stack trace.
- **Logs** record method, path, status, duration and request id, never query strings (GitHub's
  OAuth `code` and `state` arrive in one) or bodies.

### Data

- **Encryption at rest**: variables, GitHub tokens and webhook secrets are sealed with AES-256-GCM
  (`PWEB_ENCRYPTION_KEY`), with the row's identity as associated data, so a value copied to another
  row does not decrypt. `python -m app.cli rotate-keys` re-encrypts everything under a new key while
  old keys stay readable from `PWEB_ENCRYPTION_KEYS_PREVIOUS`.
- **No endpoint returns a secret**: variable values are write-only; a webhook secret is shown once.
- **Audit trail**: account, project, variable, domain, deployment, hosting, GitHub, webhook and
  administration changes, with who, from which address and when. It outlives the account and the
  project it names. Administrators search and page it in Platform settings.

### Builds (untrusted code)

Summarised from [Deployment engine](DEPLOYMENT_ENGINE.md#the-build-sandbox):

- Only the **worker** mounts the Docker socket. It runs no user code, serves nothing, has no port
  and is on the data network only. Build containers never see the socket.
- Each build step is its own container: `--user 1000:1000`, `--cap-drop ALL`,
  `no-new-privileges`, read-only root, tmpfs `/tmp`, memory with swap off, CPUs, 1024 processes,
  file-descriptor limits, `--init`. The workspace is a tmpfs volume with a size cap, so disk use is
  enforced by the kernel. The whole build has a timeout.
- **Network**: install and clone use a bridge network with inter-container traffic off; the build
  command runs with no network at all unless `PWEB_BUILD_NETWORK_DURING_BUILD=true`.
- **Secrets** (variables, clone tokens) reach a step on standard input, never in its command line,
  environment listing, image or a file; the platform's own secrets never reach it. Every log line is
  redacted before it is stored: known values (also URL-encoded) and credential shapes.
- **GitHub**: a GitHub App. Clones use an installation token for one repository, `contents:read`,
  revoked after the clone. No password is ever asked for or stored.
- **Output** is re-checked as untrusted: paths that escape the folder fail the build, links and
  devices are dropped, size and file count are limited, and the archive is stored with SHA-256.

### Hosting

- Only the **hosting agent** writes site files and routes. Nginx and Traefik mount them read-only
  (Traefik's mount is writable only because Docker must create a file inside it) and run with
  read-only roots, no capabilities and memory, CPU and process limits.
- Releases are unpacked again with every name checked; they contain no links; Nginx follows only
  the hostname link. Archives are verified against their SHA-256 before unpacking.
- The local certificate authority carries an X.509 name constraint: it can vouch only for
  `localhost` names, even if its key leaked.
- Webhooks: HMAC-SHA256 (constant-time), age limit, delivery-id and body-hash replay detection.

## Phase 4 audit

Each area was reviewed in the code and checked against the running stack. Findings marked
**fixed** were changed in Phase 4 and have tests.

| Area | Finding | Result |
| --- | --- | --- |
| Session handling | Logging out only cleared the cookie; a copied cookie worked until it expired (12 hours) | **Fixed**: server-side sessions, list and end sessions. Tests `test_logging_out_ends_the_session_on_the_server`, e2e `logging out ends the session on the server` |
| Rate limiting | Only the per-email lockout existed; sign-up, deployments, GitHub calls and webhooks were unlimited | **Fixed**: seven limits in PostgreSQL. `test_sign_in_attempts_are_limited_per_address`, `test_deployment_requests_are_limited_per_user` |
| Resource exhaustion | No request body limit; four services without memory/CPU/process limits | **Fixed**: 1 MB / 5 MB body limits (also chunked), limits on backend, frontend, worker and PostgreSQL; frontend root read-only. `test_oversized_bodies_*` |
| Address spoofing | After trusting proxies, a client could choose its address on the dashboard port by sending `X-Forwarded-For` (verified: the audit trail recorded 203.0.113.1 and .2) | **Fixed**: the dashboard proxy deletes forwarding headers; verified again: the address recorded is the proxy's; through the gateway Traefik ignored a spoofed header |
| Secrets in logs | Uvicorn's access log wrote query strings, including GitHub's OAuth `code` and `state` | **Fixed**: own request log without query strings |
| Security headers | The dashboard had a partial CSP; no `X-Frame-Options`, `Permissions-Policy` or COOP | **Fixed**; e2e `pages and the API send security headers` |
| Build timeout and cancel | A cancel or the build's deadline that arrived while Docker was still creating a step's container found nothing to kill; the watchdog gave up, so that step ran on with no time limit (found when the engine test `test_cancelling_a_running_build` hung; reproduced in a unit test) | **Fixed**: the watchdog kills again every second until the container is gone. `test_a_stop_during_container_creation_still_stops_the_step`, `test_a_deadline_during_container_creation_still_stops_the_step` |
| Duplicate jobs | A second request for a commit that was already building queued a second build | **Fixed**: 409 `already_building`. `test_a_commit_that_is_already_building_is_not_built_twice` |
| Recovery | No way to restore an administrator | **Fixed**: `app.cli set-role`, audited |
| Secrets in Git or images | `.gitignore` did not cover keys and certificates (the docs export `pweb-local-ca.crt` into the folder); Docker build contexts did not exclude `.env` | **Fixed**: both ignore `.env*`, `*.pem`, `*.key`, `*.crt` |
| Frontend bundle | Searched the built frontend (4.1 MB) for every secret value in `.env` | None found; the container's environment has no secrets |
| API responses | Variable values, webhook secrets, tokens, password hashes | Never returned: `test_variable_values_are_encrypted_and_never_returned`, `test_the_secret_is_shown_once_and_stored_sealed`, `test_signup_sets_a_protected_cookie_and_never_returns_the_hash`, `test_status_exposes_no_secrets` |
| SQL injection | All queries use SQLAlchemy with bound parameters; the only string-built statements are `LISTEN` on two constant channel names | No issue |
| Command injection | Host-side processes are started with argument lists (no shell); user commands run only inside build containers, after schema validation | No issue |
| Path traversal | Output folders, archive entries, release unpacking, artifact paths | No issue; `test_packager.py`, `test_hosting_store.py`, engine `test_output_folder_symlink_to_root_is_refused`, `test_app_folder_symlink_out_of_the_repository_is_refused`, `test_output_folder_from_config_cannot_leave_the_app`, `test_links_inside_the_output_are_never_published` |
| Authorization | Every project and deployment route checks the owner; admin routes check the role | No issue; `test_*_are_private`, `test_hosting_endpoints_belong_to_the_owner`, e2e member checks |
| Password hashing | Argon2id with timing-safe unknown-email path | No issue |
| GitHub OAuth | State is a signed JWT bound to the user and an HttpOnly nonce cookie, 10 minutes; tokens sealed; installation tokens scoped and revoked | No issue (tested against a GitHub fake; see limits) |
| CSRF | Origin check plus SameSite=Lax; deployed sites are cross-site | No issue; verified in Edge that a deployed site cannot set a cookie for `localhost` or read the API |
| Docker isolation | The engine test `test_sandbox_isolation_and_log_redaction` runs a probe inside a real build: uid 1000, no capabilities, read-only root, no socket, no network while building, no platform secrets | No issue |
| Webhooks | Signature, age, replay, duplicates | No issue; `test_webhooks.py` |
| Encryption of variables | AES-256-GCM, row-bound, rotation | No issue |
| Redaction | Values, URL-encoded values and credential shapes | No issue; `test_redaction.py`, engine secret test |

## What remains (read before going public)

1. **The worker controls Docker.** The socket is root on the host. Builds are well contained, but
   a container escape (a kernel bug) would reach the host. For untrusted public users, run builds on
   a separate VM, use rootless Docker, or add gVisor (`--runtime=runsc`).
2. **Builds reach the network while installing**, like any CI, so a malicious dependency can
   download things or contact the internet. On Docker Desktop they can also reach
   `host.docker.internal`. An egress proxy with an allow-list (npm registry, GitHub) closes this.
3. **The dashboard's CSP allows inline scripts** (`'unsafe-inline'`), which Next.js hydration needs
   without per-request nonces.
4. **Serve sites from a separate registrable domain** in production (dashboard on
   `app.example.com`, sites on `*.example-sites.net`), as large hosts do. Locally `*.localhost` is
   already separate: browsers treat `localhost` as a public suffix.
5. **Per-address limits behind the dashboard's own port** see every visitor as the dashboard's
   proxy, because Next.js does not forward the client address. Put the gateway in front (it routes
   `/api` straight to the API with the real address) or rely on the per-account limits.
6. **The login lockout** can be triggered on purpose to keep a known email out for 15 minutes.
7. **Fixed-window limits** allow up to twice a limit across a window boundary.
8. **Rotating `PWEB_JWT_SECRET`** signs everyone out; there is no key ring for session tokens.
9. **The GitHub App flow** (linking, private repositories, App webhooks) was tested against a
   faithful fake of GitHub's API, not a live App: creating one needs the owner's GitHub account.
10. **No HTTPS for the dashboard locally**, so the session cookie is not `Secure` in development.
    Production refuses to start without `PWEB_COOKIE_SECURE=true`.

## Reporting a problem

This is a local project without a public security contact. Keep findings private until fixed:
do not open public issues with exploit details.
