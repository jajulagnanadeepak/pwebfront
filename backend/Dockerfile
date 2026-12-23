FROM python:3.13-slim AS build
RUN --mount=type=cache,target=/root/.cache/pip pip install --root-user-action=ignore uv==0.14.0
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-dev

# What both the API and the worker run on.
FROM python:3.13-slim AS base
# Volumes take the owner of these folders the first time they are mounted, so the services
# that write them (worker: artifacts; hosting: sites, routes, ca) never need root.
RUN useradd --system --uid 10001 --no-create-home pweb \
 && install -d -o pweb -g pweb -m 0750 /var/lib/pweb/artifacts /var/lib/pweb/ca \
 && install -d -o pweb -g pweb -m 0755 /srv/sites /var/lib/pweb/routes
WORKDIR /app
ENV PATH=/app/.venv/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    PWEB_ARTIFACTS_DIR=/var/lib/pweb/artifacts
COPY --from=build /app/.venv .venv
COPY alembic.ini ./
COPY migrations migrations
COPY app app

# The build worker: the same code, plus the Docker CLI and its BuildKit client (buildx).
# It is the only image that can start containers, and it serves no port.
FROM docker:28-cli AS docker-cli
FROM base AS worker
COPY --from=docker-cli /usr/local/bin/docker /usr/local/bin/docker
COPY --from=docker-cli /usr/local/libexec/docker/cli-plugins/docker-buildx \
     /usr/local/libexec/docker/cli-plugins/docker-buildx
COPY builder builder
ENV HOME=/tmp DOCKER_CONFIG=/tmp/docker PWEB_BUILDER_CONTEXT=/app/builder
USER pweb
# The same check as `python -m app.worker health`, without importing the app: it is fast even
# while a build keeps the container busy.
HEALTHCHECK --interval=15s --timeout=5s --start-period=60s --retries=4 \
  CMD ["python", "-c", "import os, sys, tempfile, time; f = os.path.join(tempfile.gettempdir(), 'pweb-worker.alive'); sys.exit(0 if os.path.exists(f) and time.time() - os.path.getmtime(f) < 60 else 1)"]
CMD ["python", "-m", "app.worker"]

# The hosting agent: unpacks releases into the site store, switches hostnames atomically,
# writes Traefik's site routes and local certificates. No Docker socket, no published port.
FROM base AS hosting
ENV PWEB_SITES_DIR=/srv/sites PWEB_ROUTES_DIR=/var/lib/pweb/routes PWEB_CA_DIR=/var/lib/pweb/ca
USER pweb
HEALTHCHECK --interval=10s --timeout=5s --start-period=30s --retries=5 \
  CMD ["python", "-c", "import os, sys, tempfile, time; f = os.path.join(tempfile.gettempdir(), 'pweb-hosting.alive'); sys.exit(0 if os.path.exists(f) and time.time() - os.path.getmtime(f) < 60 else 1)"]
CMD ["python", "-m", "app.hosting"]

# The test suite on Linux, for what Windows cannot do without extra rights (symbolic links).
#   docker build --target test -t pweb-backend-test backend
FROM build AS test-deps
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked
FROM base AS test
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/*
COPY --from=test-deps /app/.venv .venv
COPY pyproject.toml ./
COPY tests tests
COPY builder builder
USER pweb
ENV HOME=/tmp
CMD ["pytest", "-m", "not docker"]

# The API. Last, so it is what `docker build` makes by default.
FROM base AS api
USER pweb
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=5s --start-period=20s --retries=5 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health/ready', timeout=4)"]
# Requests arrive through the dashboard's proxy or the gateway, which add X-Forwarded-For.
# Uvicorn believes that header only from FORWARDED_ALLOW_IPS (Compose sets the private ranges
# Docker networks use), so rate limits and audit events see the visitor's address. The
# request log is the API's own (no query strings), so Uvicorn's access log is off.
ENV FORWARDED_ALLOW_IPS=127.0.0.1
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-server-header", \
     "--proxy-headers", "--no-access-log"]
