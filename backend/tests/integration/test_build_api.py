"""The deployment API around the build engine: requests, cancellation, live logs, artifacts."""

from __future__ import annotations

import hashlib
import json
import threading
import time
import uuid
from datetime import UTC, datetime

from sqlalchemy import select, update

from app.db.session import get_sessionmaker
from app.models import BuildLog, Deployment, DeploymentArtifact, User
from app.models.enums import ArtifactKind, BuildStep, DeploymentStatus, LogStream
from app.services import fixtures
from tests.conftest import project_body


def set_status(db, deployment_id: str, status: DeploymentStatus, **values) -> None:
    db.execute(
        update(Deployment)
        .where(Deployment.id == uuid.UUID(deployment_id))
        .values(status=status, **values)
    )
    db.commit()


def add_lines(deployment_id: str, start: int, count: int, step=BuildStep.BUILD) -> None:
    with get_sessionmaker()() as db:
        for sequence in range(start, start + count):
            db.add(
                BuildLog(
                    deployment_id=uuid.UUID(deployment_id),
                    sequence=sequence,
                    stream=LogStream.STDOUT,
                    step=step,
                    message=f"line {sequence}",
                )
            )
        db.commit()


def read_events(client, url: str, headers: dict | None = None) -> list[tuple[str, dict, str]]:
    """(event, data, id) for each Server-Sent Event, until the server ends the stream."""
    events, name, data, event_id = [], None, None, None
    with client.stream("GET", url, headers=headers or {}) as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        # Without no-transform, the Next.js proxy gzips the stream and holds it until the end.
        assert response.headers["cache-control"] == "no-store, no-transform"
        for line in response.iter_lines():
            if line.startswith("event: "):
                name = line[7:]
            elif line.startswith("data: "):
                data = json.loads(line[6:])
            elif line.startswith("id: "):
                event_id = line[4:]
            elif line == "" and name:
                events.append((name, data, event_id))
                name, data, event_id = None, None, None
    return events


def test_post_deployments_takes_the_project_in_the_body(client, other, project):
    response = client.post("/api/deployments", json={"project": "storefront", "branch": "main"})
    assert response.status_code == 201
    body = response.json()
    assert (body["status"], body["attempt"], body["cancel_requested"]) == ("queued", 0, False)
    assert other.post("/api/deployments", json={"project": "storefront"}).status_code == 404
    assert client.post("/api/deployments", json={"project": "nope"}).status_code == 404
    bad = client.post("/api/deployments", json={"project": "storefront", "branch": "../x"})
    assert bad.status_code == 422 and "branch" in bad.json()["error"]["fields"]


def test_sample_projects_cannot_be_built(client, db):
    fixtures.seed(db, db.scalar(select(User)))
    slug = client.get("/api/projects").json()[0]["slug"]
    response = client.post("/api/deployments", json={"project": slug})
    assert response.json()["error"]["code"] == "fixture_project"


def test_cancelling_a_running_build_asks_the_worker(client, db, project):
    deployment = client.post("/api/deployments", json={"project": "storefront"}).json()["id"]
    set_status(
        db, deployment, DeploymentStatus.BUILDING, worker_id="w", started_at=datetime.now(UTC)
    )
    first = client.post(f"/api/deployments/{deployment}/cancel").json()
    assert (first["status"], first["cancel_requested"]) == ("building", True)
    assert client.post(f"/api/deployments/{deployment}/cancel").json()["cancel_requested"] is True
    set_status(db, deployment, DeploymentStatus.CANCELLED, finished_at=datetime.now(UTC))
    assert client.post(f"/api/deployments/{deployment}/cancel").json()["error"]["code"] == (
        "not_cancellable"
    )


def test_new_statuses_filter_and_old_ones_are_gone(client, db, project):
    deployment = client.post("/api/deployments", json={"project": "storefront"}).json()["id"]
    set_status(db, deployment, DeploymentStatus.INSTALLING)
    assert client.get("/api/deployments", params={"status": "installing"}).json()["total"] == 1
    assert client.get("/api/deployments", params={"status": "succeeded"}).status_code == 422


def test_stream_sends_the_backlog_and_ends_when_finished(client, db, project):
    deployment = client.post("/api/deployments", json={"project": "storefront"}).json()["id"]
    add_lines(deployment, 0, 1200)
    set_status(db, deployment, DeploymentStatus.FAILED, error_message="Boom")
    events = read_events(client, f"/api/deployments/{deployment}/logs/stream")
    logs = [e for e in events if e[0] == "log"]
    assert [data["sequence"] for _, data, _ in logs] == list(range(1200))
    assert logs[5][1]["step"] == "build" and logs[5][2] == "5"
    status = next(data for name, data, _ in events if name == "status")
    assert (status["status"], status["error_message"]) == ("failed", "Boom")
    assert events[-1][0] == "end" and events[-1][1]["status"] == "failed"


def test_stream_resumes_after_the_last_event(client, db, project):
    deployment = client.post("/api/deployments", json={"project": "storefront"}).json()["id"]
    add_lines(deployment, 0, 10)
    set_status(db, deployment, DeploymentStatus.READY)
    url = f"/api/deployments/{deployment}/logs/stream"
    events = read_events(client, url, {"Last-Event-ID": "6"})
    assert [d["sequence"] for n, d, _ in events if n == "log"] == [7, 8, 9]
    events = read_events(client, f"{url}?after=8")
    assert [d["sequence"] for n, d, _ in events if n == "log"] == [9]


def test_stream_follows_a_running_build(client, db, project):
    deployment = client.post("/api/deployments", json={"project": "storefront"}).json()["id"]
    set_status(db, deployment, DeploymentStatus.CLONING, worker_id="w")

    def build() -> None:
        for batch in range(3):
            time.sleep(0.4)
            add_lines(deployment, batch * 2, 2)
        with get_sessionmaker()() as session:
            set_status(session, deployment, DeploymentStatus.READY)

    thread = threading.Thread(target=build)
    thread.start()
    started = time.monotonic()
    events = read_events(client, f"/api/deployments/{deployment}/logs/stream")
    thread.join()
    assert [d["sequence"] for n, d, _ in events if n == "log"] == list(range(6))
    statuses = [d["status"] for n, d, _ in events if n == "status"]
    assert statuses[0] == "cloning" and statuses[-1] == "ready"
    assert time.monotonic() - started < 10


def test_stream_is_private(client, other, anonymous, project):
    deployment = client.post("/api/deployments", json={"project": "storefront"}).json()["id"]
    url = f"/api/deployments/{deployment}/logs/stream"
    assert other.get(url).status_code == 404
    assert anonymous.get(url).status_code == 401
    assert client.get(f"/api/deployments/{uuid.uuid4()}/logs/stream").status_code == 404


def test_artifact_download_checks_its_checksum(client, db, project, artifacts_dir):
    deployment = client.post("/api/deployments", json={"project": "storefront"}).json()["id"]
    url = f"/api/deployments/{deployment}/artifact"
    assert client.get(url).status_code == 404  # nothing built yet

    content = b"\x1f\x8b fake archive bytes"
    path = f"{uuid.uuid4()}/{deployment}.tar.gz"
    (artifacts_dir / path).parent.mkdir(parents=True)
    (artifacts_dir / path).write_bytes(content)
    db.add(
        DeploymentArtifact(
            deployment_id=uuid.UUID(deployment),
            kind=ArtifactKind.STATIC_BUNDLE,
            storage_path=path,
            size_bytes=len(content),
            sha256=hashlib.sha256(content).hexdigest(),
            file_count=1,
            content_bytes=10,
        )
    )
    db.commit()
    set_status(db, deployment, DeploymentStatus.READY)

    response = client.get(url)
    assert response.status_code == 200 and response.content == content
    assert "storefront-1.tar.gz" in response.headers["content-disposition"]
    detail = client.get(f"/api/deployments/{deployment}").json()
    assert detail["artifacts"][0]["file_count"] == 1

    (artifacts_dir / path).write_bytes(b"tampered")
    assert client.get(url).json()["error"]["code"] == "artifact_corrupt"
    (artifacts_dir / path).unlink()
    assert client.get(url).status_code == 410


def test_deleting_an_account_removes_its_artifacts(sign_up, artifacts_dir):
    client = sign_up("leaving@example.com")
    project = client.post("/api/projects", json=project_body()).json()
    folder = artifacts_dir / project["id"]
    folder.mkdir(parents=True)
    (folder / "x.tar.gz").write_bytes(b"x")
    deleted = client.post("/api/users/me/delete", json={"password": "correct horse battery"})
    assert deleted.status_code == 204
    assert not folder.exists()


def test_deleting_a_project_removes_its_artifacts(client, db, project, artifacts_dir):
    folder = artifacts_dir / project["id"]
    folder.mkdir(parents=True)
    (folder / "x.tar.gz").write_bytes(b"x")
    assert client.delete("/api/projects/storefront").status_code == 204
    assert not folder.exists()


def test_auto_framework_allows_detection_and_named_ones_need_a_folder(client):
    auto = client.post(
        "/api/projects",
        json=project_body(
            name="Auto",
            framework="auto",
            install_command="",
            build_command=None,
            output_directory="",
            node_version=None,
        ),
    )
    assert auto.status_code == 201, auto.text
    assert (auto.json()["output_directory"], auto.json()["node_version"]) == (None, None)
    named = client.post(
        "/api/projects", json=project_body(name="Named", output_directory=None, node_version=None)
    )
    assert named.json()["error"]["fields"] == {
        "output_directory": "Enter the output folder, or choose Detect automatically."
    }
    defaulted = client.post("/api/projects", json=project_body(name="Default", node_version=None))
    assert defaulted.json()["node_version"] == "24"


def test_platform_info_lists_detection_first(anonymous):
    info = anonymous.get("/api/platform/info").json()
    assert info["frameworks"][0] == {
        "id": "auto",
        "name": "Detect automatically",
        "install_command": None,
        "build_command": None,
        "output_directory": None,
    }
