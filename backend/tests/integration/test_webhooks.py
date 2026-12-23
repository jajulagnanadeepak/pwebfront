"""GitHub push webhooks, delivered the way GitHub delivers them: a JSON body signed with
HMAC-SHA256 in X-Hub-Signature-256, with X-GitHub-Event and X-GitHub-Delivery headers."""

from __future__ import annotations

import json
import threading
import time
import uuid

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import func, select

from app.core.config import get_settings
from app.db.session import get_sessionmaker
from app.main import app
from app.models import Deployment, Project, WebhookDelivery
from app.services.webhooks import sign
from tests.conftest import project_body
from tests.hosting_helpers import finish_build, site

HEAD = "c" * 40


@pytest.fixture
def repo(github):
    """The project's repository, known to the fake GitHub with `main` at HEAD."""
    return github.add_repo("acme", "storefront", branches={"main": HEAD, "dev": "d" * 40})


@pytest.fixture
def hooked(client, repo) -> dict:
    """A project with a repository webhook secret (which turns automatic deploys on)."""
    project = client.post("/api/projects", json=project_body()).json()
    response = client.post("/api/projects/storefront/webhook/secret")
    assert response.status_code == 201, response.text
    return {**project, "secret": response.json()["secret"], "url": response.json()["url"]}


def push(
    ref: str = "refs/heads/main",
    after: str = HEAD,
    *,
    repo_id=1000,
    full_name="acme/storefront",
    pushed_at=None,
    **extra,
) -> dict:
    return {
        "ref": ref,
        "before": "b" * 40,
        "after": after,
        "deleted": False,
        "repository": {
            "id": repo_id,
            "full_name": full_name,
            "html_url": f"https://github.com/{full_name}",
            "pushed_at": int(time.time()) if pushed_at is None else pushed_at,
        },
        "head_commit": {"id": after, "message": "Update the shop", "author": {"name": "Ada"}},
        **extra,
    }


def deliver(
    caller,
    url: str,
    secret: str,
    payload: dict | bytes,
    *,
    event="push",
    delivery=None,
    signature=None,
):
    body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    headers = {
        "Content-Type": "application/json",
        "X-GitHub-Event": event,
        "X-GitHub-Delivery": delivery or str(uuid.uuid4()),
        "X-Hub-Signature-256": signature if signature is not None else sign(secret, body),
    }
    return caller.post(url, content=body, headers=headers)


def path(project: dict) -> str:
    return f"/api/webhooks/github/{project['id']}"


def deployments() -> list[Deployment]:
    with get_sessionmaker()() as db:
        return list(db.scalars(select(Deployment).order_by(Deployment.number)))


# The secret


def test_the_secret_is_shown_once_and_stored_sealed(client, hooked, db):
    assert hooked["url"].endswith(f"/api/webhooks/github/{hooked['id']}")
    view = client.get("/api/projects/storefront/hosting").json()
    assert view["webhook"] == {
        "enabled": True,
        "has_secret": True,
        "url": hooked["url"],
        "branch": "main",
        "app_webhooks": False,
    }
    for response in (view, client.get("/api/projects/storefront").json()):
        assert hooked["secret"] not in json.dumps(response)
    stored = db.scalar(select(Project.webhook_secret_encrypted))
    assert stored and hooked["secret"].encode() not in stored

    replaced = client.post("/api/projects/storefront/webhook/secret").json()["secret"]
    assert replaced != hooked["secret"]
    # The old secret stops working at once.
    response = deliver(TestClient(app), path(hooked), hooked["secret"], push())
    assert response.status_code == 401
    assert client.delete("/api/projects/storefront/webhook/secret").status_code == 204
    assert client.get("/api/projects/storefront/hosting").json()["webhook"]["has_secret"] is False


# Authentication


def test_signature_is_required(anonymous, hooked):
    url = path(hooked)
    assert deliver(anonymous, url, "wrong-secret", push()).status_code == 401
    assert deliver(anonymous, url, hooked["secret"], push(), signature="").status_code == 401
    unknown = f"/api/webhooks/github/{uuid.uuid4()}"
    assert deliver(anonymous, unknown, hooked["secret"], push()).status_code == 401
    missing_headers = anonymous.post(url, content=b"{}")
    assert missing_headers.status_code == 400
    assert deployments() == []


def test_ping_and_other_events(anonymous, hooked):
    ping = deliver(anonymous, path(hooked), hooked["secret"], {"zen": "hi"}, event="ping")
    assert ping.status_code == 200 and ping.json()["outcome"] == "pong"
    issue = deliver(anonymous, path(hooked), hooked["secret"], {"action": "opened"}, event="issues")
    assert issue.json()["outcome"] == "ignored"
    assert deployments() == []


# Pushes


def test_a_push_to_the_branch_queues_a_production_build(anonymous, hooked):
    response = deliver(anonymous, path(hooked), hooked["secret"], push(), delivery="d-1")
    assert response.status_code == 200, response.text
    assert response.json()["outcome"] == "queued"
    [deployment] = deployments()
    assert (deployment.trigger, deployment.environment, deployment.branch) == (
        "webhook",
        "production",
        "main",
    )
    assert deployment.commit_sha == HEAD and deployment.status == "queued"
    with get_sessionmaker()() as db:
        row = db.scalar(select(WebhookDelivery))
        assert (row.delivery_id, row.outcome, row.deployment_id) == ("d-1", "queued", deployment.id)


def test_the_branch_head_wins_over_a_late_delivery(anonymous, hooked, repo):
    # GitHub's branch already moved on: the build is of the newest commit, not the pushed one.
    repo.branches["main"] = "e" * 40
    deliver(anonymous, path(hooked), hooked["secret"], push(after=HEAD))
    assert deployments()[0].commit_sha == "e" * 40


def test_the_pushed_commit_builds_when_github_is_unreachable(anonymous, hooked, github):
    github.down = True
    response = deliver(anonymous, path(hooked), hooked["secret"], push(after="f" * 40))
    assert response.json()["outcome"] == "queued"
    assert deployments()[0].commit_sha == "f" * 40


@pytest.mark.parametrize(
    ("payload", "reason"),
    [
        (push(ref="refs/heads/dev"), "Only pushes to main"),
        (push(ref="refs/tags/v1.0"), "is not a branch"),
        (push(repo_id=999, full_name="mallory/storefront"), "is not this project's repository"),
        (push(after="0" * 40, deleted=True), "deleted"),
        (push(pushed_at=int(time.time()) - 3 * 86400), "older than the webhook age limit"),
    ],
)
def test_pushes_that_must_not_deploy(anonymous, hooked, payload, reason):
    response = deliver(anonymous, path(hooked), hooked["secret"], payload)
    assert response.status_code == 200
    assert response.json()["outcome"] == "ignored" and reason in response.json()["message"]
    assert deployments() == []


def test_automatic_deploys_can_be_turned_off(client, anonymous, hooked):
    client.patch("/api/projects/storefront/hosting", json={"auto_deploy": False})
    response = deliver(anonymous, path(hooked), hooked["secret"], push())
    assert response.json()["outcome"] == "ignored" and "turned off" in response.json()["message"]


# Replays and duplicates


def test_duplicate_and_replayed_deliveries_deploy_once(anonymous, hooked):
    payload = json.dumps(push()).encode()
    first = deliver(anonymous, path(hooked), hooked["secret"], payload, delivery="same")
    # GitHub's "Redeliver" button: same delivery id, same body.
    again = deliver(anonymous, path(hooked), hooked["secret"], payload, delivery="same")
    # A captured delivery replayed under a new delivery id: the signed body is the same.
    replay = deliver(anonymous, path(hooked), hooked["secret"], payload, delivery="forged-new-id")
    assert first.json()["outcome"] == "queued"
    assert again.json()["outcome"] == replay.json()["outcome"] == "duplicate"
    assert len(deployments()) == 1


def test_concurrent_identical_deliveries_deploy_once(hooked):
    payload = json.dumps(push()).encode()
    outcomes: list[str] = []

    def send() -> None:
        response = deliver(
            TestClient(app), path(hooked), hooked["secret"], payload, delivery="race"
        )
        outcomes.append(response.json()["outcome"])

    threads = [threading.Thread(target=send) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(outcomes) == ["duplicate"] * 5 + ["queued"]
    assert len(deployments()) == 1


def test_a_burst_of_pushes_builds_once_with_the_newest_commit(anonymous, hooked, repo):
    deliver(anonymous, path(hooked), hooked["secret"], push(after=HEAD))
    repo.branches["main"] = "1" * 40
    second = deliver(anonymous, path(hooked), hooked["secret"], push(after="1" * 40))
    assert second.json()["outcome"] == "coalesced"
    [deployment] = deployments()
    assert deployment.commit_sha == "1" * 40 and deployment.status == "queued"


def test_a_commit_that_is_already_live_is_not_rebuilt(anonymous, hooked):
    first = deliver(anonymous, path(hooked), hooked["secret"], push(), delivery="one")
    assert first.json()["outcome"] == "queued"
    second = deliver(anonymous, path(hooked), hooked["secret"], push(before="x"), delivery="two")
    assert (
        second.json()["outcome"] == "duplicate"
        and "already deployment 1" in second.json()["message"]
    )


def test_after_the_build_the_new_commit_goes_live_and_the_old_one_stays(
    anonymous, client, hooked, repo, tmp_path
):
    """Push, build, publish; push again, build fails: the first build stays live."""
    from tests.hosting_helpers import can_symlink

    if not can_symlink():
        pytest.skip("creating symbolic links needs extra rights here")
    from app.hosting.agent import Agent

    settings = get_settings().model_copy(
        update={"sites_dir": tmp_path / "s", "routes_dir": tmp_path / "r", "ca_dir": tmp_path / "c"}
    )
    agent = Agent(settings, get_sessionmaker())
    deliver(anonymous, path(hooked), hooked["secret"], push())
    finish_build(deployments()[0].id, site("first"), settings=settings)
    agent.reconcile()
    repo.branches["main"] = "2" * 40
    deliver(anonymous, path(hooked), hooked["secret"], push(after="2" * 40))
    finish_build(deployments()[1].id, status="failed")
    agent.reconcile()
    host = settings.sites_dir / "hosts" / "storefront.pweb.localhost" / "index.html"
    assert host.read_text() == "<h1>first</h1>"
    repo.branches["main"] = "3" * 40
    deliver(anonymous, path(hooked), hooked["secret"], push(after="3" * 40))
    finish_build(deployments()[2].id, site("third"), settings=settings)
    agent.reconcile()
    assert host.read_text() == "<h1>third</h1>"
    # The first build is still published and can be rolled back to.
    first = client.get(f"/api/deployments/{deployments()[0].id}").json()
    assert first["is_published"] is True and first["release_status"] == "available"


# The GitHub App's webhook


@pytest.fixture
def app_secret():
    secret = "app-webhook-secret"
    app.dependency_overrides[get_settings] = lambda: get_settings().model_copy(
        update={"github_webhook_secret": SecretStr(secret)}
    )
    return secret


def test_app_webhook_deploys_every_project_of_the_repository(client, repo, app_secret, anonymous):
    for name in ("Storefront", "Storefront docs"):
        client.post("/api/projects", json=project_body(name=name))
    client.patch("/api/projects/storefront/hosting", json={"auto_deploy": True})
    client.patch("/api/projects/storefront-docs/hosting", json={"auto_deploy": True})
    client.post(
        "/api/projects",
        json=project_body(name="Unrelated", repository={"url": "https://github.com/acme/other"}),
    )

    assert deliver(anonymous, "/api/webhooks/github", "wrong", push()).status_code == 401
    response = deliver(anonymous, "/api/webhooks/github", app_secret, push())
    assert response.status_code == 200, response.text
    assert response.json()["message"] == "2 of 2 projects queued a build."
    assert sorted(d["project"] for d in response.json()["deliveries"]) == [
        "storefront",
        "storefront-docs",
    ]
    with get_sessionmaker()() as db:
        assert db.scalar(select(func.count()).select_from(Deployment)) == 2
    unknown = deliver(
        anonymous, "/api/webhooks/github", app_secret, push(repo_id=5, full_name="x/y")
    )
    assert unknown.json()["outcome"] == "ignored"


def test_app_webhook_is_off_without_a_secret(anonymous):
    response = deliver(anonymous, "/api/webhooks/github", "", push())
    assert response.status_code == 404
