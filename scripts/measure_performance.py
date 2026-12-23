"""Performance measurements against the running stack (docs/TESTING.md#performance).

Creates its own account and a project built from a small public repository (two real builds),
measures API latency through the dashboard's proxy and through the gateway, site serving, and
how long switching production takes to reach visitors, then deletes the account.

    cd backend
    uv run python ../scripts/measure_performance.py

The gateway port below is this machine's (PWEB_GATEWAY_PORT); change it to match your .env.
"""

from __future__ import annotations

import asyncio
import json
import statistics
import time
import uuid

import httpx2 as httpx

# 127.0.0.1, not localhost: on Windows "localhost" resolves to ::1 first, Docker publishes on
# 127.0.0.1 only, and a refused ::1 connection costs about 2 s per new connection in Python
# (browsers try both addresses at once and never wait for it).
DASHBOARD = "http://127.0.0.1:3000"
GATEWAY = "http://127.0.0.1:8180"
ORIGINS = {DASHBOARD: "http://localhost:3000", GATEWAY: "http://localhost:8180"}
REPOSITORY = "https://github.com/mdn/beginner-html-site-styled"


def require(condition: bool, message: object = "") -> None:
    if not condition:
        raise RuntimeError(message)


def pct(values: list[float], q: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(q * (len(ordered) - 1)))]


def timed(client: httpx.Client, path: str, runs: int = 40) -> dict:
    samples = []
    response = None
    for _ in range(runs):
        start = time.perf_counter()
        response = client.get(path)
        samples.append((time.perf_counter() - start) * 1000)
        require(response.status_code == 200, (path, response.status_code, response.text[:200]))
    return {
        "p50_ms": round(statistics.median(samples), 1),
        "p95_ms": round(pct(samples, 0.95), 1),
        "max_ms": round(max(samples), 1),
        "bytes": len(response.content),
    }


async def hammer(url: str, total: int, concurrency: int, host: str) -> dict:
    latencies: list[float] = []
    errors = 0
    remaining = total

    async def one(client: httpx.AsyncClient) -> None:
        nonlocal errors, remaining
        while remaining > 0:
            remaining -= 1
            start = time.perf_counter()
            try:
                response = await client.get(url)
                if response.status_code != 200:
                    errors += 1
            except httpx.HTTPError:
                errors += 1
            latencies.append((time.perf_counter() - start) * 1000)

    async with httpx.AsyncClient(timeout=30, headers={"Host": host}) as client:
        started = time.perf_counter()
        await asyncio.gather(*(one(client) for _ in range(concurrency)))
        elapsed = time.perf_counter() - started
    return {
        "requests": len(latencies),
        "concurrency": concurrency,
        "errors": errors,
        "per_second": round(len(latencies) / elapsed),
        "p50_ms": round(statistics.median(latencies), 1),
        "p95_ms": round(pct(latencies, 0.95), 1),
    }


def wait(check, seconds: float, what: str):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = check()
        if value:
            return value
        time.sleep(0.5)
    raise TimeoutError(what)


def live_id(client: httpx.Client, slug: str) -> str | None:
    live = client.get(f"/api/projects/{slug}/hosting").json()["live"]
    return live["id"] if live else None


def run(admin: httpx.Client, email: str, password: str) -> dict:
    results: dict = {}
    project = admin.post(
        "/api/projects",
        json={"name": "Perf site", "framework": "auto", "repository": {"url": REPOSITORY}},
    ).json()
    slug = project["slug"]

    # Two real builds: a deployment, then a redeploy of the same commit.
    first = admin.post("/api/deployments", json={"project": slug}).json()
    wait(lambda: live_id(admin, slug) == first["id"], 300, "first build live")
    second = admin.post(f"/api/projects/{slug}/redeploy", json={}).json()
    wait(lambda: live_id(admin, slug) == second["id"], 300, "second build live")
    results["builds"] = []
    for deployment in (first, second):
        detail = admin.get(f"/api/deployments/{deployment['id']}").json()
        results["builds"].append(
            {
                "number": detail["number"],
                "status": detail["status"],
                "build_seconds": round(detail["duration_seconds"], 1),
                "queue_wait_seconds": round(
                    (_ts(detail["started_at"]) - _ts(detail["created_at"])),
                    1,
                ),
                "live_after_finish_seconds": round(
                    _ts(detail["activated_at"]) - _ts(detail["finished_at"]), 1
                ),
            }
        )

    # API latency, through the dashboard's proxy and through the gateway.
    for name, base in (
        ("via dashboard (Next.js proxy)", DASHBOARD),
        ("via gateway (Traefik)", GATEWAY),
    ):
        client = httpx.Client(base_url=base, headers={"Origin": ORIGINS[base]}, timeout=30)
        login = client.post("/api/auth/login", json={"email": email, "password": password})
        require(login.status_code == 200, login.text)
        paths = {
            "GET /api/health/live": "/api/health/live",
            "GET /api/platform/info": "/api/platform/info",
            "GET /api/projects": "/api/projects",
            "GET /api/dashboard": "/api/dashboard",
            "GET /api/deployments?limit=25": "/api/deployments?limit=25",
            "GET /api/deployments/{id}": f"/api/deployments/{second['id']}",
            "GET /api/deployments/{id}/logs?limit=1000": (
                f"/api/deployments/{second['id']}/logs?limit=1000"
            ),
            "GET /api/projects/{slug}/hosting": f"/api/projects/{slug}/hosting",
            "GET /api/health (all checks)": "/api/health",
        }
        section = {label: timed(client, path) for label, path in paths.items()}
        start = time.perf_counter()
        first_event = None
        lines = 0
        with client.stream("GET", f"/api/deployments/{second['id']}/logs/stream") as stream:
            for line in stream.iter_lines():
                if line.startswith("event: log"):
                    lines += 1
                    first_event = first_event or (time.perf_counter() - start) * 1000
                if line.startswith("event: end"):
                    break
        section["log stream of a finished build"] = {
            "first_event_ms": round(first_event or 0, 1),
            "whole_backlog_ms": round((time.perf_counter() - start) * 1000, 1),
            "lines": lines,
        }
        results[name] = section
        client.post("/api/auth/logout")
        client.close()

    # Serving the site: gateway (Traefik) to Nginx.
    host = admin.get(f"/api/projects/{slug}").json()["default_hostname"]
    site = "http://127.0.0.1/"
    asyncio.run(hammer(site, 50, 5, host))
    results["site serving"] = {
        "host": host,
        "10 at a time": asyncio.run(hammer(site, 1000, 10, host)),
        "50 at a time": asyncio.run(hammer(site, 2000, 50, host)),
    }

    # Switching production: from the API call until a visitor gets the other release.
    visitor = httpx.Client(timeout=10, headers={"Host": host})

    def etag() -> str:
        return visitor.get(site).headers.get("etag", "")

    switches = []
    for target in (first["id"], second["id"]):
        before = etag()
        start = time.perf_counter()
        response = admin.post(f"/api/deployments/{target}/activate")
        require(response.status_code == 200, response.text)
        api_ms = (time.perf_counter() - start) * 1000
        wait(lambda before=before: etag() != before, 30, "the switch")
        switches.append(
            {
                "api_ms": round(api_ms, 1),
                "served_after_ms": round((time.perf_counter() - start) * 1000),
            }
        )
    results["switch production (roll back, then forward)"] = switches
    return results


def _ts(value: str) -> float:
    from datetime import datetime

    return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()


def main() -> None:
    email = f"perf-{uuid.uuid4().hex[:8]}@example.com"
    password = "performance test password"  # noqa: S105 - a throwaway account
    admin = httpx.Client(base_url=DASHBOARD, headers={"Origin": ORIGINS[DASHBOARD]}, timeout=60)
    body = {"full_name": "Perf", "email": email, "password": password}
    signup = admin.post("/api/auth/signup", json=body)
    require(signup.status_code == 201, signup.text)
    try:
        print(json.dumps(run(admin, email, password), indent=2))
    finally:
        admin.post("/api/auth/login", json={"email": email, "password": password})
        admin.post("/api/users/me/delete", json={"password": password})


if __name__ == "__main__":
    main()
