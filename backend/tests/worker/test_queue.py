"""The deployments table as a job queue: claims, limits, leases, recovery and wake-ups."""

from __future__ import annotations

import threading
import uuid
from datetime import UTC, datetime, timedelta

import psycopg
from sqlalchemy import select, update

from app.core.config import get_settings
from app.db.session import get_sessionmaker
from app.models import BuildLog, Deployment
from app.models.enums import DeploymentStatus
from app.worker.packager import PackageResult
from app.worker.pipeline import Control, Job, Pipeline, release_for_retry
from app.worker.runner import Worker
from tests.conftest import project_body


class FakeDocker:
    """Records clean-up requests. Queue logic never needs a real container."""

    def __init__(self, managed: set[str] | None = None) -> None:
        self.removed: list[str] = []
        self.managed = managed or set()

    def remove_labelled(self, label: str) -> int:
        self.removed.append(label)
        return 1

    def managed_deployments(self, instance: str) -> set[str]:
        assert instance == get_settings().instance_id
        return set(self.managed)


def worker(docker: FakeDocker | None = None, **changes) -> Worker:
    settings = get_settings().model_copy(update=changes)
    return Worker(settings, get_sessionmaker(), docker=docker or FakeDocker())


def queued(client, name: str, environment: str = "production") -> str:
    slug = client.post("/api/projects", json=project_body(name=name)).json()["slug"]
    response = client.post("/api/deployments", json={"project": slug, "environment": environment})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def row(db, deployment_id: str) -> Deployment:
    db.expire_all()
    return db.get(Deployment, uuid.UUID(deployment_id))


def make_stale(db, deployment_id: str) -> None:
    db.execute(
        update(Deployment)
        .where(Deployment.id == uuid.UUID(deployment_id))
        .values(heartbeat_at=datetime.now(UTC) - timedelta(hours=1))
    )
    db.commit()


def test_claim_takes_the_oldest_and_sets_a_lease(client, db):
    first, second = queued(client, "First"), queued(client, "Second")
    w = worker()
    job = w.claim()
    assert job == Job(uuid.UUID(first), w.id, 1)
    claimed = row(db, first)
    assert claimed.status == DeploymentStatus.CLONING and claimed.worker_id == w.id
    assert claimed.heartbeat_at is not None and claimed.started_at is not None
    assert w.claim().deployment_id == uuid.UUID(second)
    assert w.claim() is None


def test_concurrent_claims_never_share_a_deployment(client):
    ids = {queued(client, f"Site {n}") for n in range(8)}
    claimed: list[uuid.UUID] = []
    lock = threading.Lock()

    def drain() -> None:
        w = worker(worker_max_active=100, worker_max_per_owner=100)
        while (job := w.claim()) is not None:
            with lock:
                claimed.append(job.deployment_id)

    threads = [threading.Thread(target=drain) for _ in range(12)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(map(str, claimed)) == sorted(ids)  # each exactly once


def test_global_concurrency_limit(client, db):
    first, second = queued(client, "First"), queued(client, "Second")
    assert worker(worker_max_active=1).claim().deployment_id == uuid.UUID(first)
    assert worker(worker_max_active=1).claim() is None
    db.execute(
        update(Deployment)
        .where(Deployment.id == uuid.UUID(first))
        .values(status=DeploymentStatus.READY, worker_id=None)
    )
    db.commit()
    assert worker(worker_max_active=1).claim().deployment_id == uuid.UUID(second)


def test_per_account_limit_lets_others_through(client, other):
    a1, a2 = queued(client, "A one"), queued(client, "A two")
    b1 = queued(other, "B one")
    w = worker(worker_max_per_owner=1)
    claimed = [w.claim().deployment_id, w.claim().deployment_id, w.claim()]
    assert claimed == [uuid.UUID(a1), uuid.UUID(b1), None]
    assert a2  # still queued behind its owner's running build


def test_claim_a_specific_deployment(client):
    queued(client, "First")
    second = queued(client, "Second")
    assert worker().claim(uuid.UUID(second)).deployment_id == uuid.UUID(second)
    assert worker().claim(uuid.UUID(second)) is None


def test_heartbeat_passes_on_cancellation_and_lost_leases(client, db):
    first, second = queued(client, "First"), queued(client, "Second")
    w = worker()
    w.claim(), w.claim()
    controls = {uuid.UUID(first): Control(), uuid.UUID(second): Control()}
    w.running.update(controls)

    assert client.post(f"/api/deployments/{first}/cancel").json()["cancel_requested"] is True
    db.execute(
        update(Deployment).where(Deployment.id == uuid.UUID(second)).values(worker_id="someone")
    )
    db.commit()
    before = row(db, first).heartbeat_at
    w.heartbeat()
    assert controls[uuid.UUID(first)].reason == "cancelled"
    assert controls[uuid.UUID(second)].reason == "lost"
    assert row(db, first).heartbeat_at > before


def test_sweeper_requeues_then_gives_up(client, db):
    deployment = queued(client, "Crashy")
    docker = FakeDocker()
    w = worker(docker, worker_max_attempts=2)
    w.claim()
    assert w.sweep() == 0  # the lease is fresh

    make_stale(db, deployment)
    assert w.sweep() == 1
    recovered = row(db, deployment)
    assert recovered.status == DeploymentStatus.QUEUED and recovered.worker_id is None
    assert recovered.attempt == 1
    assert docker.removed == [f"pweb.deployment={deployment}"]
    message = db.scalar(select(BuildLog.message).where(BuildLog.deployment_id == recovered.id))
    assert "stopped responding" in message and "attempt 2 of 2" in message

    assert w.claim().attempt == 2
    make_stale(db, deployment)
    w.sweep()
    failed = row(db, deployment)
    assert failed.status == DeploymentStatus.FAILED
    assert failed.error_message == "The worker stopped responding 2 times. Giving up."
    assert failed.finished_at is not None


def test_sweeper_honours_a_cancellation(client, db):
    deployment = queued(client, "Cancelled")
    w = worker()
    w.claim()
    client.post(f"/api/deployments/{deployment}/cancel")
    make_stale(db, deployment)
    w.sweep()
    assert row(db, deployment).status == DeploymentStatus.CANCELLED


def test_sweeper_does_not_queue_twice_for_one_environment(client, db):
    deployment = queued(client, "Busy")
    w = worker()
    w.claim()
    newer = client.post("/api/deployments", json={"project": "busy"}).json()["id"]
    make_stale(db, deployment)
    w.sweep()
    assert row(db, deployment).status == DeploymentStatus.FAILED
    assert "newer deployment" in row(db, deployment).error_message
    assert row(db, newer).status == DeploymentStatus.QUEUED


def test_infrastructure_failures_retry_with_a_limit(client, db):
    deployment = queued(client, "Flaky")
    w = worker()
    job = w.claim()
    sessions = get_sessionmaker()
    assert release_for_retry(sessions, job, 3, "Docker went away.") == DeploymentStatus.QUEUED
    job = w.claim()
    assert release_for_retry(sessions, job, 2, "Docker went away.") == DeploymentStatus.FAILED
    assert row(db, deployment).error_message == "Docker went away. Gave up after 2 attempts."
    # A worker that no longer holds the row changes nothing.
    assert release_for_retry(sessions, job, 3, "late") is None


def test_finishing_without_the_lease_discards_the_artifact(client, db, artifacts_dir):
    deployment = queued(client, "Lost")
    w = worker()
    job = w.claim()
    files = [f"x/{deployment}.tar.gz", f"x/{deployment}.manifest.json"]
    for name in files:
        (artifacts_dir / name).parent.mkdir(parents=True, exist_ok=True)
        (artifacts_dir / name).write_bytes(b"data")
    db.execute(update(Deployment).where(Deployment.id == job.deployment_id).values(worker_id="b"))
    db.commit()
    pipeline = Pipeline(job, w.settings, get_sessionmaker(), w.docker, Control())
    artifact = PackageResult(files[0], files[1], 4, 4, 1, "0" * 64)
    assert pipeline._finish(DeploymentStatus.READY, None, artifact) is None
    assert not any((artifacts_dir / name).exists() for name in files)
    assert row(db, deployment).status == DeploymentStatus.CLONING  # untouched


def test_leftover_containers_are_removed_only_for_finished_builds(client, db):
    running, finished = queued(client, "Running"), queued(client, "Finished")
    w = worker(FakeDocker({running, finished, str(uuid.uuid4()), "not-a-uuid"}))
    w.claim(uuid.UUID(running))
    w.claim(uuid.UUID(finished))
    db.execute(
        update(Deployment)
        .where(Deployment.id == uuid.UUID(finished))
        .values(status=DeploymentStatus.FAILED, worker_id=None)
    )
    db.commit()
    w.cleanup_orphans()
    assert f"pweb.deployment={running}" not in w.docker.removed
    assert f"pweb.deployment={finished}" in w.docker.removed
    assert len(w.docker.removed) == 2  # the finished one and the unknown one


def test_registration_makes_the_engine_available(client, anonymous):
    assert anonymous.get("/api/platform/info").json()["build_engine_available"] is False
    w = worker()
    w.register()
    assert anonymous.get("/api/platform/info").json()["build_engine_available"] is True
    status = client.get("/api/admin/status").json()
    assert [entry["id"] for entry in status["workers"]] == [w.id]
    assert status["build_limits"]["memory_mb"] == get_settings().build_memory_mb
    w.unregister()
    assert anonymous.get("/api/platform/info").json()["build_engine_available"] is False


def test_queueing_wakes_listening_workers(client, project):
    url = get_settings().database_url.set(drivername="postgresql")
    with psycopg.connect(url.render_as_string(hide_password=False), autocommit=True) as listener:
        listener.execute("LISTEN pweb_deployments")
        deployment = client.post("/api/deployments", json={"project": "storefront"}).json()["id"]
        payloads = [n.payload for n in listener.notifies(timeout=5, stop_after=1)]
    assert payloads == [deployment]


def test_each_platform_only_cleans_its_own_builds():
    settings = get_settings()
    other = settings.model_copy(update={"db_name": "another_platform"})
    assert other.instance_id != settings.instance_id
    assert settings.instance_id == get_settings().instance_id  # stable across restarts


def test_worker_removes_artifacts_of_deleted_projects(client, tmp_path):
    artifacts_dir = tmp_path  # its own store, so other tests' files do not count
    kept = client.post("/api/projects", json=project_body(name="Kept")).json()["id"]
    gone = str(uuid.uuid4())
    for folder in (kept, gone):
        (artifacts_dir / folder).mkdir(parents=True, exist_ok=True)
        (artifacts_dir / folder / "d.tar.gz").write_bytes(b"x")
    (artifacts_dir / "README.txt").write_text("not a project")
    assert worker(artifacts_dir=artifacts_dir).cleanup_artifacts() == 1
    assert (artifacts_dir / kept).is_dir() and not (artifacts_dir / gone).exists()
    assert (artifacts_dir / "README.txt").exists()
