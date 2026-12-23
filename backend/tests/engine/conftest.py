"""Real builds: Docker, the builder image, real package installs and real framework builds.

Each test turns a sample app into a real git repository, queues a deployment through the API,
and lets a Worker claim and build it in this process. Only the way the source arrives differs
from production: a git bundle of the local repository instead of an HTTPS clone (one test
clones from GitHub for real). Nothing is faked: if a build passes here, it really built.

These tests need Docker and the internet (npm registry). They skip when Docker is not running.
"""

from __future__ import annotations

import shutil
import subprocess
import threading
import time
import uuid
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.config import Settings, get_settings
from app.db.session import get_sessionmaker
from app.models import Deployment
from app.services.github import GitHubClient
from app.worker.runner import Worker
from app.worker.sandbox import DEPLOYMENT_LABEL, INSTANCE_LABEL, Docker
from app.worker.sources import LocalRepositorySource
from tests.conftest import project_body
from tests.github_fake import FakeGitHub

SAMPLES = Path(__file__).resolve().parent.parent / "samples"


@pytest.fixture(scope="session")
def docker() -> Docker:
    docker = Docker()
    if not docker.available():
        pytest.skip("Docker is not running")
    # A test run that was killed mid-build leaves its containers behind, and the stack's worker
    # only cleans up its own platform's. This suite's builds all carry its instance label.
    docker.remove_labelled(f"{INSTANCE_LABEL}={get_settings().instance_id}")
    return docker


def build_settings(**changes: object) -> Settings:
    return get_settings().model_copy(update={"worker_heartbeat_seconds": 1.0, **changes})


@pytest.fixture
def make_worker(docker: Docker, github: FakeGitHub) -> Callable[..., Worker]:
    def make(**changes: object) -> Worker:
        settings = build_settings(**changes)
        return Worker(
            settings,
            get_sessionmaker(),
            docker=docker,
            github_factory=lambda: GitHubClient(settings, transport=github.transport),
        )

    return make


def git_repository(source: Path, target: Path, files: dict[str, str] | None = None) -> Path:
    """Copy a sample (or start empty), add or replace files, and commit it all."""
    if source.exists():
        shutil.copytree(source, target)
    else:
        target.mkdir(parents=True)
    for name, content in (files or {}).items():
        path = target / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8", newline="\n")
    git = ["git", "-C", str(target), "-c", "user.name=Sample", "-c", "user.email=s@example.com"]
    subprocess.run([*git, "init", "-q", "-b", "main"], check=True)
    subprocess.run([*git, "config", "core.autocrlf", "false"], check=True)
    subprocess.run([*git, "add", "-A"], check=True)
    subprocess.run([*git, "commit", "-q", "-m", f"Sample {target.name}"], check=True)
    return target


@pytest.fixture
def repository(tmp_path: Path) -> Callable[..., Path]:
    def make(sample: str, files: dict[str, str] | None = None) -> Path:
        return git_repository(SAMPLES / sample, tmp_path / sample, files)

    return make


@pytest.fixture
def queue(client: TestClient) -> Callable[..., str]:
    """Create a project and queue a deployment of it through the API. Returns its id."""

    def make(name: str, **settings: object) -> str:
        body = project_body(
            name=name,
            framework="auto",
            install_command=None,
            build_command=None,
            output_directory=None,
            node_version=None,
            repository={"url": f"https://github.com/samples/{name.lower()}"},
        )
        body.update(settings)
        project = client.post("/api/projects", json=body)
        assert project.status_code == 201, project.text
        deployment = client.post("/api/deployments", json={"project": project.json()["slug"]})
        assert deployment.status_code == 201, deployment.text
        return deployment.json()["id"]

    return make


class StatusRecorder:
    """Watches a deployment's status from another thread, the way the dashboard would."""

    def __init__(self, deployment_id: str) -> None:
        self.deployment_id = uuid.UUID(deployment_id)
        self.seen: list[str] = []
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._watch, daemon=True)

    def _watch(self) -> None:
        while not self._stop.is_set():
            with get_sessionmaker()() as db:
                status = db.scalar(
                    select(Deployment.status).where(Deployment.id == self.deployment_id)
                )
            if status and (not self.seen or self.seen[-1] != status.value):
                self.seen.append(status.value)
            time.sleep(0.05)

    def __enter__(self) -> StatusRecorder:
        self._thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        time.sleep(0.2)
        self._stop.set()
        self._thread.join()


@pytest.fixture
def build(make_worker: Callable[..., Worker]) -> Callable[..., tuple[str, list[str]]]:
    """Build a queued deployment from a local repository. Returns (status, statuses seen)."""

    def run(deployment_id: str, path: Path, **settings: object) -> tuple[str, list[str]]:
        worker = make_worker(**settings)
        with StatusRecorder(deployment_id) as recorder:
            outcome = worker.run_once(uuid.UUID(deployment_id), LocalRepositorySource(path))
        assert outcome is not None, "the worker did not claim the deployment"
        return str(outcome[1]), recorder.seen

    return run


def leftovers(docker: Docker, deployment_id: str) -> list[str]:
    """Containers and volumes still on the Docker host for a deployment."""
    label = f"label={DEPLOYMENT_LABEL}={deployment_id}"
    containers = docker.run("ps", "-aq", "--filter", label).stdout.split()
    volumes = docker.run("volume", "ls", "-q", "--filter", label).stdout.split()
    return containers + volumes


@pytest.fixture
def logs(client: TestClient) -> Callable[[str], list[dict]]:
    def read(deployment_id: str) -> list[dict]:
        lines, after = [], -1
        while after is not None:
            page = client.get(
                f"/api/deployments/{deployment_id}/logs", params={"after": after, "limit": 1000}
            ).json()
            lines += page["lines"]
            after = page["next_after"]
        return lines

    return read
