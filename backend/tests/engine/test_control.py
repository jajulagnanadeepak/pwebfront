"""Stopping builds, and building straight from GitHub."""

from __future__ import annotations

import threading
import time
import uuid

import pytest

from app.api.deps import get_github
from app.core.config import get_settings
from app.db.session import get_sessionmaker
from app.main import app
from app.services.github import GitHubClient
from app.worker.runner import Worker
from tests.engine.conftest import leftovers
from tests.engine.test_frameworks import _project, artifact_files, tail

pytestmark = pytest.mark.docker


def wait_for(client, deployment: str, status: str, seconds: float = 120) -> dict:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        detail = client.get(f"/api/deployments/{deployment}").json()
        if detail["status"] == status:
            return detail
        time.sleep(0.25)
    raise AssertionError(f"{deployment} never reached {status}: {detail['status']}")


def test_cancelling_a_running_build(client, docker, repository, queue, build):
    deployment = queue("Cancel-Me")
    repo = repository("cancel", _project("echo started && sleep 600"))
    outcome: dict = {}
    thread = threading.Thread(target=lambda: outcome.update(result=build(deployment, repo)))
    thread.start()

    wait_for(client, deployment, "building")
    asked = time.monotonic()
    response = client.post(f"/api/deployments/{deployment}/cancel").json()
    assert response["status"] == "building" and response["cancel_requested"] is True
    # Asking again changes nothing and is not an error.
    assert client.post(f"/api/deployments/{deployment}/cancel").status_code == 200
    thread.join(timeout=120)

    status, _ = outcome["result"]
    assert status == "cancelled"
    assert time.monotonic() - asked < 30
    detail = client.get(f"/api/deployments/{deployment}").json()
    assert detail["status"] == "cancelled" and detail["finished_at"] is not None
    assert client.post(f"/api/deployments/{deployment}/cancel").status_code == 409
    assert leftovers(docker, deployment) == []


@pytest.mark.network
def test_public_github_repository_end_to_end(client, docker, logs):
    """Real GitHub: look the repository up, list branches, preview detection, clone over
    HTTPS in the sandbox, build and package. Needs internet access to github.com."""
    app.dependency_overrides.pop(get_github, None)  # the real api.github.com from here on
    url = "https://github.com/mdn/beginner-html-site-styled"

    branches = client.get("/api/github/repositories/mdn/beginner-html-site-styled/branches")
    if branches.status_code == 503:
        pytest.skip("GitHub is unreachable or rate limited from here")
    assert "main" in {b["name"] for b in branches.json()}
    preview = client.post("/api/github/detect", json={"url": url})
    assert preview.status_code == 200, preview.text
    assert preview.json()["framework"] == "static"
    assert len(preview.json()["commit"]["sha"]) == 40

    body = {
        "name": "MDN sample",
        "repository": {"url": url, "default_branch": "main"},
    }
    project = client.post("/api/projects", json=body).json()
    assert project["repository"]["full_name"] == "mdn/beginner-html-site-styled"
    assert project["repository"]["is_private"] is False
    queued = client.post("/api/deployments", json={"project": project["slug"]}).json()
    assert len(queued["commit_sha"]) == 40 and queued["commit_author"]

    settings = get_settings().model_copy(update={"worker_heartbeat_seconds": 1.0})
    worker = Worker(
        settings, get_sessionmaker(), docker=docker, github_factory=lambda: GitHubClient(settings)
    )
    outcome = worker.run_once(uuid.UUID(queued["id"]))
    assert outcome is not None and str(outcome[1]) == "ready", tail(logs(queued["id"]))

    files, detail = artifact_files(client, queued["id"])
    assert detail["commit_sha"] == queued["commit_sha"]  # exactly the commit that was asked for
    assert "index.html" in files and any(name.startswith("styles/") for name in files)
    assert not any(name == ".git" or name.startswith(".git/") for name in files)
    text = "\n".join(line["message"] for line in logs(queued["id"]))
    assert f"Cloning {url} at main" in text
    assert leftovers(docker, queued["id"]) == []
