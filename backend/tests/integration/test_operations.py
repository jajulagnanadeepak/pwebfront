"""Phase 4: server-side sessions, rate limits, request limits, health, metrics, monitoring,
the audit log, and duplicate build prevention."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from app.core.security import SESSION_COOKIE
from app.main import app
from app.models import BuildWorker, Deployment, HostingAgent, UserSession
from app.models.enums import BuildStep, DeploymentStatus
from app.services import ratelimit
from tests.conftest import PASSWORD

URL = "/api/projects/storefront/deployments"


def login(client: TestClient, email: str = "owner@example.com", password: str = PASSWORD):
    return client.post("/api/auth/login", json={"email": email, "password": password})


def copy_of(client: TestClient) -> TestClient:
    """Another browser holding a copy of the same session cookie."""
    stolen = TestClient(app)
    stolen.cookies.set(SESSION_COOKIE, client.cookies[SESSION_COOKIE])
    return stolen


# Sessions


def test_logging_out_ends_the_session_on_the_server(client):
    stolen = copy_of(client)
    assert stolen.get("/api/users/me").status_code == 200
    assert client.post("/api/auth/logout").status_code == 204
    assert stolen.get("/api/users/me").status_code == 401
    assert client.get("/api/users/me").status_code == 401


def test_sessions_are_listed_and_can_be_ended_one_by_one(client, anonymous):
    login(anonymous)
    listed = client.get("/api/users/me/sessions").json()
    assert len(listed) == 2
    assert [s["current"] for s in listed].count(True) == 1
    assert all(s["user_agent"] for s in listed) and all("token" not in s for s in listed)
    other = next(s for s in listed if not s["current"])
    assert client.delete(f"/api/users/me/sessions/{other['id']}").status_code == 204
    assert anonymous.get("/api/users/me").status_code == 401
    assert client.get("/api/users/me").status_code == 200
    assert client.delete(f"/api/users/me/sessions/{other['id']}").status_code == 404
    mine = client.get("/api/users/me/sessions").json()[0]
    assert client.delete(f"/api/users/me/sessions/{mine['id']}").status_code == 204
    assert client.get("/api/users/me").status_code == 401


def test_sessions_of_others_cannot_be_seen_or_ended(client, other):
    theirs = other.get("/api/users/me/sessions").json()[0]["id"]
    assert all(s["id"] != theirs for s in client.get("/api/users/me/sessions").json())
    assert client.delete(f"/api/users/me/sessions/{theirs}").status_code == 404
    assert other.get("/api/users/me").status_code == 200


def test_signing_out_other_sessions_keeps_this_one(client, anonymous):
    login(anonymous)
    assert client.post("/api/users/me/revoke-sessions").status_code == 200
    assert anonymous.get("/api/users/me").status_code == 401
    assert client.get("/api/users/me").status_code == 200
    assert len(client.get("/api/users/me/sessions").json()) == 1


def test_disabling_an_account_ends_its_sessions(client, other, db):
    user_id = other.get("/api/users/me").json()["id"]
    assert client.patch(f"/api/admin/users/{user_id}", json={"is_active": False}).status_code == 200
    assert other.get("/api/users/me").status_code == 401
    open_rows = db.scalars(
        select(UserSession).where(
            UserSession.user_id == uuid.UUID(user_id), UserSession.revoked_at.is_(None)
        )
    ).all()
    assert open_rows == []


def test_an_expired_session_row_is_refused(client, db):
    db.execute(update(UserSession).values(expires_at=datetime.now(UTC) - timedelta(seconds=1)))
    db.commit()
    assert client.get("/api/users/me").status_code == 401


# Rate limits


@pytest.fixture
def small_limits():
    """Shrink the limits for a test. Limits are frozen dataclasses shared with the routes."""
    saved = {limit: limit.count for limit in (ratelimit.AUTH, ratelimit.DEPLOY)}
    for limit in saved:
        object.__setattr__(limit, "count", 3)
    yield
    for limit, count in saved.items():
        object.__setattr__(limit, "count", count)


def test_sign_in_attempts_are_limited_per_address(anonymous, small_limits):
    codes = [login(anonymous, password="wrong").status_code for _ in range(3)]
    assert codes == [401, 401, 401]
    refused = login(anonymous)
    assert refused.status_code == 429
    assert refused.json()["error"]["code"] == "rate_limited"
    assert 1 <= int(refused.headers["retry-after"]) <= 300
    # Signing up from the same address shares the limit.
    body = {"full_name": "X", "email": "x@example.com", "password": PASSWORD}
    assert anonymous.post("/api/auth/signup", json=body).status_code == 429


def test_deployment_requests_are_limited_per_user(client, other, project, small_limits):
    for _ in range(3):
        client.post(URL, json={})
    refused = client.post(URL, json={})
    assert refused.status_code == 429
    # Another person is counted separately.
    other.post(
        "/api/projects", json={"name": "Theirs", "repository": {"url": "https://github.com/a/b"}}
    )
    assert other.post("/api/projects/theirs/deployments", json={}).status_code == 201


def test_limits_can_be_turned_off(client, anonymous, small_limits):
    settings = app.dependency_overrides
    from app.core.config import get_settings

    off = get_settings().model_copy(update={"rate_limit_enabled": False})
    settings[get_settings] = lambda: off
    for _ in range(5):
        assert login(anonymous, password="wrong").status_code == 401


# Request limits and headers


def test_oversized_bodies_are_refused(client):
    big = "x" * (1_048_576 + 10)
    response = client.post(
        "/api/projects", content=big, headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "too_large"


def test_oversized_bodies_without_a_length_are_refused(client):
    def chunks():
        for _ in range(20):
            yield b"x" * 65_536

    response = client.post(
        "/api/projects", content=chunks(), headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 413


def test_every_response_has_an_id_and_security_headers(client, anonymous):
    response = anonymous.get("/api/platform/info")
    assert len(response.headers["x-request-id"]) >= 8
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "no-store"
    given = anonymous.get("/api/platform/info", headers={"X-Request-ID": "trace-12345678"})
    assert given.headers["x-request-id"] == "trace-12345678"
    odd = anonymous.get("/api/platform/info", headers={"X-Request-ID": "bad id\nwith newline"})
    assert odd.headers["x-request-id"] != "bad id\nwith newline"


# Health, metrics and monitoring


def report_in(db, *, worker: bool = True, agent: bool = True) -> None:
    now = datetime.now(UTC)
    if worker:
        db.add(
            BuildWorker(
                id="w-1",
                hostname="h",
                version="t",
                concurrency=1,
                last_seen_at=now,
                host_report={
                    "compose_project": "pweb",
                    "engine": {"version": "28.5", "cpus": 8, "memory_bytes": 8 * 2**30},
                    "build_containers": 0,
                    "containers": [
                        {
                            "name": "pweb-backend-1",
                            "service": "backend",
                            "image": "pweb/backend",
                            "state": "running",
                            "health": "healthy",
                            "status": "Up 3 minutes (healthy)",
                            "cpu_percent": 0.5,
                            "memory_bytes": 90_000_000,
                            "memory_limit_bytes": 512 * 2**20,
                            "pids": 9,
                        }
                    ],
                },
                host_report_at=now,
            )
        )
    if agent:
        db.add(HostingAgent(id="a-1", hostname="h", version="t", last_seen_at=now))
    db.commit()


def test_health_is_public_but_says_only_statuses(anonymous, db):
    report_in(db)
    response = anonymous.get("/api/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok", body
    names = {check["name"] for check in body["checks"]}
    assert {"database", "migrations", "build_worker", "hosting_agent", "build_queue"} <= names
    assert {"containers"} <= names
    assert all(check["detail"] is None for check in body["checks"])


def test_health_is_degraded_without_a_worker(anonymous, db):
    report_in(db, worker=False)
    body = anonymous.get("/api/health").json()
    assert body["status"] == "degraded"
    worker = next(c for c in body["checks"] if c["name"] == "build_worker")
    assert worker["status"] == "error"


def test_metrics_need_an_administrator_or_the_token(client, other, anonymous, db):
    assert anonymous.get("/api/metrics").status_code == 401
    assert other.get("/api/metrics").status_code == 403
    response = client.get("/api/metrics")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    text = response.text
    assert "# TYPE pweb_http_requests_total counter" in text
    assert 'pweb_health_check{check="database"} 1' in text
    assert "pweb_queue_depth 0" in text

    from pydantic import SecretStr

    from app.core.config import get_settings

    with_token = get_settings().model_copy(update={"metrics_token": SecretStr("t" * 32)})
    app.dependency_overrides[get_settings] = lambda: with_token
    headers = {"Authorization": "Bearer " + "t" * 32}
    assert anonymous.get("/api/metrics", headers=headers).status_code == 200
    wrong = {"Authorization": "Bearer " + "u" * 32}
    assert anonymous.get("/api/metrics", headers=wrong).status_code == 401


def test_monitoring_reports_builds_failures_and_containers(client, other, db, project):
    report_in(db)
    first = client.post(URL, json={}).json()["id"]
    now = datetime.now(UTC)
    db.execute(
        update(Deployment)
        .where(Deployment.id == uuid.UUID(first))
        .values(
            status=DeploymentStatus.FAILED,
            failed_step=BuildStep.INSTALL,
            error_message="npm ci failed with exit code 1.",
            created_at=now - timedelta(seconds=70),
            started_at=now - timedelta(seconds=60),
            finished_at=now,
        )
    )
    db.commit()
    assert other.get("/api/admin/monitoring").status_code == 403
    body = client.get("/api/admin/monitoring", params={"window": "7d"}).json()
    builds = body["builds"]
    assert (builds["failed"], builds["succeeded"], builds["success_rate"]) == (1, 0, 0.0)
    assert builds["failures_by_step"] == [{"step": "install", "count": 1}]
    assert round(builds["duration_p50"]) == 60 and round(builds["queue_wait_p50"]) == 10
    assert builds["recent_failures"][0]["error_message"] == "npm ci failed with exit code 1."
    assert len(builds["series"]) in (7, 8) and sum(p["failed"] for p in builds["series"]) == 1
    assert body["host"]["containers"][0]["service"] == "backend"
    assert body["storage"]["open_sessions"] >= 2
    assert body["health"]["checks"][0]["detail"]
    assert any(r["route"] == "/api/projects/{slug}/deployments" for r in body["routes"])


# Audit log


def test_audit_log_pages_and_filters(client, other):
    for name in ("Alpha", "Beta", "Gamma"):
        client.post("/api/projects", json={"name": name})
    page = client.get("/api/admin/audit", params={"limit": 2}).json()
    # Two accounts created, three projects.
    assert page["total"] == 5 and len(page["items"]) == 2
    assert page["items"][0]["summary"] == "Created Gamma"
    assert page["items"][0]["project_name"] == "Gamma"
    assert page["items"][0]["ip_address"] == "testclient"
    second = client.get("/api/admin/audit", params={"limit": 2, "offset": 2}).json()
    assert second["items"][0]["id"] < page["items"][-1]["id"]
    created = client.get("/api/admin/audit", params={"action": "project."}).json()
    assert created["total"] == 3
    found = client.get("/api/admin/audit", params={"search": "other@example"}).json()
    assert found["total"] >= 1 and all(
        i["user_email"] == "other@example.com" for i in found["items"]
    )
    assert other.get("/api/admin/audit").status_code == 403


def test_hosting_setting_changes_read_as_words(client, project):
    client.patch("/api/projects/storefront/hosting", json={"auto_deploy": True})
    events = client.get("/api/admin/audit", params={"action": "hosting.settings"}).json()
    assert (
        events["items"][0]["summary"] == "Changed hosting of Storefront: turned on deploy on push"
    )


# Duplicate builds


def test_a_commit_that_is_already_building_is_not_built_twice(client, db, project, github):
    github.add_repo("acme", "storefront", branches={"main": "c" * 40})
    first = client.post(URL, json={}).json()
    assert first["commit_sha"] == "c" * 40
    db.execute(
        update(Deployment)
        .where(Deployment.id == uuid.UUID(first["id"]))
        .values(status=DeploymentStatus.BUILDING, started_at=datetime.now(UTC), worker_id="w")
    )
    db.commit()
    again = client.post(URL, json={})
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "already_building"
    # Another environment, or another commit, is a different build.
    assert client.post(URL, json={"environment": "preview"}).status_code == 201
    github.repos["acme/storefront"].branches["main"] = "d" * 40
    assert client.post(URL, json={}).status_code == 201


# Recovering administration


def test_set_role_from_the_command_line(client, other, capsys):
    from app.cli import main

    assert other.get("/api/admin/status").status_code == 403
    assert main(["set-role", "--email", "other@example.com", "--role", "admin"]) == 0
    assert other.get("/api/admin/status").status_code == 200
    # The last administrator cannot be demoted; with two, one can.
    assert main(["set-role", "--email", "other@example.com", "--role", "member"]) == 0
    assert main(["set-role", "--email", "owner@example.com", "--role", "member"]) == 1
    assert "only administrator" in capsys.readouterr().err
    assert main(["set-role", "--email", "nobody@example.com", "--role", "admin"]) == 1
    events = client.get("/api/admin/audit", params={"action": "user.role_changed"}).json()
    assert events["total"] == 2


def test_githubs_rate_limit_is_named_with_its_reset_time(client, github):
    import time

    github.add_repo("acme", "public-site")
    github.rate_limited_until = int(time.time()) + 600
    response = client.post(
        "/api/github/detect", json={"url": "https://github.com/acme/public-site", "branch": "main"}
    )
    assert response.status_code == 503
    error = response.json()["error"]
    assert error["code"] == "github_rate_limited"
    assert "10 more minutes" in error["message"] and "GitHub App" in error["message"]
    assert 590 <= int(response.headers["retry-after"]) <= 600
    github.rate_limited_until = None
    again = client.post(
        "/api/github/detect", json={"url": "https://github.com/acme/public-site", "branch": "main"}
    )
    assert again.json().get("error", {}).get("code") != "github_rate_limited"


def test_public_health_is_reused_for_a_few_seconds(anonymous, db):
    report_in(db)
    first = anonymous.get("/api/health").json()
    second = anonymous.get("/api/health").json()
    assert first["checked_at"] == second["checked_at"]
