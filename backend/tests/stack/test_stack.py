"""Docker Compose integration: the running stack, driven from outside like a person would.

These tests restart services and the whole stack, so they never run by accident. Start the
stack, then:

    PWEB_STACK_URL=http://localhost:3000 pytest tests/stack -p no:cacheprovider

They create an account and a project (a real build of a small public repository) and delete
them at the end. They need Docker, the internet, and the stack's ports from .env.
"""

from __future__ import annotations

import json
import os
import subprocess
import threading
import time
import uuid
from collections.abc import Iterator
from pathlib import Path

import httpx2 as httpx
import pytest

STACK = os.environ.get("PWEB_STACK_URL", "").rstrip("/")
ROOT = Path(__file__).resolve().parents[3]
SERVICES = ("postgres", "backend", "worker", "hosting", "frontend", "sites", "gateway")
REPOSITORY = "https://github.com/mdn/beginner-html-site-styled"
PASSWORD = "stack test password"
ACCOUNT: dict[str, str] = {}

pytestmark = [
    pytest.mark.stack,
    pytest.mark.skipif(not STACK, reason="set PWEB_STACK_URL to drive a running stack"),
]


def env_value(name: str, default: str) -> str:
    for line in (ROOT / ".env").read_text().splitlines():
        if line.startswith(f"{name}="):
            return line.split("=", 1)[1].strip() or default
    return default


# tests/conftest.py puts test values in PWEB_* variables of this process, and Docker Compose
# prefers the shell's variables to .env. Docker must never see them, or `up` would recreate
# the stack with the test suite's secrets and settings.
CLEAN_ENVIRONMENT = {
    name: value
    for name, value in os.environ.items()
    if not name.startswith("PWEB_") and name != "FORWARDED_ALLOW_IPS"
}


def compose(*args: str, timeout: float = 600) -> str:
    result = subprocess.run(
        ["docker", "compose", *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=timeout,
        env=CLEAN_ENVIRONMENT,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout


def states() -> dict[str, dict]:
    out = compose("ps", "--all", "--format", "json").strip()
    rows = json.loads(out) if out.startswith("[") else [json.loads(x) for x in out.splitlines()]
    return {row["Service"]: row for row in rows}


def wait_healthy(timeout: float = 300) -> None:
    deadline = time.monotonic() + timeout
    while True:
        current = states()
        waiting = [
            name
            for name in SERVICES
            if name not in current
            or current[name]["State"] != "running"
            or current[name].get("Health") not in ("", "healthy")
        ]
        if not waiting:
            return
        assert time.monotonic() < deadline, f"not healthy: {waiting}"
        time.sleep(2)


def wait_for(check, timeout: float, what: str):
    deadline = time.monotonic() + timeout
    while True:
        try:
            value = check()
        except httpx.HTTPError:
            value = None
        if value:
            return value
        assert time.monotonic() < deadline, f"timed out waiting for {what}"
        time.sleep(1)


@pytest.fixture(scope="module")
def browser() -> Iterator[httpx.Client]:
    """A signed-in account, made an administrator from the command line for monitoring."""
    email = f"stack-{uuid.uuid4().hex[:8]}@example.com"
    client = httpx.Client(base_url=STACK, headers={"Origin": STACK}, timeout=30)
    body = {"full_name": "Stack Test", "email": email, "password": PASSWORD}
    assert client.post("/api/auth/signup", json=body).status_code == 201
    compose(
        "exec",
        "-T",
        "backend",
        "python",
        "-m",
        "app.cli",
        "set-role",
        "--email",
        email,
        "--role",
        "admin",
    )
    ACCOUNT["email"] = email
    yield client
    login = {"email": email, "password": PASSWORD}
    client.post("/api/auth/login", json=login)
    client.post("/api/users/me/delete", json={"password": PASSWORD})
    client.close()


@pytest.fixture(scope="module")
def live_site(browser: httpx.Client) -> dict:
    """A project built from a real repository and live at its address."""
    name = f"Stack {uuid.uuid4().hex[:6]}"
    project = browser.post(
        "/api/projects", json={"name": name, "framework": "auto", "repository": {"url": REPOSITORY}}
    ).json()
    deployment = browser.post("/api/deployments", json={"project": project["slug"]}).json()

    def live():
        hosting = browser.get(f"/api/projects/{project['slug']}/hosting").json()
        return hosting["live"] and hosting["live"]["id"] == deployment["id"]

    wait_for(live, 300, "the first build to go live")
    port = env_value("PWEB_SITES_HTTP_PORT", "80")
    url = f"http://{project['subdomain']}.localhost" + ("" if port == "80" else f":{port}")
    return {"project": project, "deployment": deployment, "url": url}


def test_every_service_runs_and_is_healthy():
    wait_healthy()
    current = states()
    assert current["migrate"]["State"] == "exited" and current["migrate"]["ExitCode"] == 0


def test_both_entry_points_answer_and_report_health():
    gateway = f"http://localhost:{env_value('PWEB_GATEWAY_PORT', '8080')}"
    for base in (STACK, gateway):
        health = httpx.get(f"{base}/api/health", timeout=30).json()
        assert health["status"] == "ok", (base, health)
        assert httpx.get(f"{base}/login", timeout=30).status_code == 200


def test_migrations_are_at_the_latest_revision(browser):
    status = browser.get("/api/admin/status").json()
    assert status["schema_revision"] == "0004"


def test_the_site_is_served_with_its_files(live_site):
    response = httpx.get(live_site["url"], timeout=30)
    assert response.status_code == 200
    assert "<title>My test page</title>" in response.text
    assert response.headers["cache-control"] == "public, max-age=0, must-revalidate"


def test_sites_keep_serving_while_the_control_plane_restarts(live_site):
    """Restart the API, the worker and the hosting agent while a visitor keeps loading the
    site: every request must succeed."""
    failures: list[str] = []
    stop = threading.Event()

    def visit() -> int:
        count = 0
        while not stop.is_set():
            try:
                code = httpx.get(live_site["url"], timeout=10).status_code
                if code != 200:
                    failures.append(str(code))
            except httpx.HTTPError as exc:
                failures.append(repr(exc))
            count += 1
            time.sleep(0.2)
        return count

    visitor = threading.Thread(target=visit)
    visitor.start()
    try:
        compose("restart", "backend", "worker", "hosting")
        wait_healthy()
    finally:
        stop.set()
        visitor.join()
    assert failures == []


def test_a_build_queued_while_no_worker_runs_is_built_when_it_returns(browser, live_site):
    slug = live_site["project"]["slug"]
    compose("stop", "worker")
    try:
        health = wait_for(
            lambda: (
                (h := httpx.get(f"{STACK}/api/health", timeout=30).json())["status"] == "degraded"
                and h
            ),
            90,
            "health to notice the missing worker",
        )
        worker = next(c for c in health["checks"] if c["name"] == "build_worker")
        assert worker["status"] == "error"
        queued = browser.post("/api/deployments", json={"project": slug}).json()
        time.sleep(3)
        assert browser.get(f"/api/deployments/{queued['id']}").json()["status"] == "queued"
    finally:
        compose("start", "worker")
    wait_for(
        lambda: browser.get(f"/api/deployments/{queued['id']}").json()["status"] == "ready",
        300,
        "the queued build to finish after the worker returned",
    )


def test_data_survives_taking_the_whole_stack_down(browser, live_site):
    """docker compose down and up again: accounts, deployments, archives, releases, routes and
    certificates are in volumes, so the site and its artifact come back unchanged."""
    deployment = live_site["deployment"]["id"]
    before = browser.get(f"/api/deployments/{deployment}/artifact")
    assert before.status_code == 200
    checksum = before.headers["x-checksum-sha256"]

    compose("down", timeout=300)
    compose("up", "--detach", timeout=900)
    wait_healthy(600)
    # The stack came back with .env's settings, not anything from this test process.
    info = httpx.get(f"{STACK}/api/platform/info", timeout=30).json()
    assert info["sites_domain"] == env_value("PWEB_SITES_DOMAIN", "localhost")

    login = {"email": ACCOUNT["email"], "password": PASSWORD}
    # Sessions are rows in the database, so this one survived too.
    assert browser.get("/api/users/me").status_code == 200 or (
        browser.post("/api/auth/login", json=login).status_code == 200
    )
    after = browser.get(f"/api/deployments/{deployment}/artifact")
    assert after.status_code == 200 and after.headers["x-checksum-sha256"] == checksum
    assert wait_for(lambda: httpx.get(live_site["url"], timeout=10).status_code == 200, 120, "site")


def test_monitoring_sees_the_containers(browser):
    data = wait_for(
        lambda: (
            (m := browser.get("/api/admin/monitoring").json())["host"]
            and m["host"]["containers"]
            and m
        ),
        120,
        "the worker's container report",
    )
    services = {c["service"]: c for c in data["host"]["containers"]}
    assert set(SERVICES) <= set(services)
    for name in SERVICES:
        assert services[name]["state"] == "running"
        assert services[name]["memory_bytes"] and services[name]["memory_limit_bytes"]
    metrics = browser.get("/api/metrics").text
    assert 'pweb_container_up{service="gateway"} 1' in metrics
