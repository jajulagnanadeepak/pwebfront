"""The build worker process: claims queued deployments and runs them.

Queue rules, all enforced in PostgreSQL:
- Claiming takes a transaction-wide advisory lock, so claims are serial across every worker
  and the concurrency limits below are exact. The row itself is also locked with SKIP LOCKED.
- At most PWEB_WORKER_MAX_ACTIVE builds run at once across all workers, at most
  PWEB_WORKER_MAX_PER_OWNER per account, and at most PWEB_WORKER_CONCURRENCY in this process.
- A claimed row carries worker_id and heartbeat_at. The worker refreshes heartbeat_at every
  few seconds; every write it makes checks that it still owns the row.
- A row whose heartbeat is older than PWEB_WORKER_LEASE_SECONDS belongs to a worker that died.
  The sweeper removes its containers and queues it again, or fails it after
  PWEB_WORKER_MAX_ATTEMPTS attempts. A cancellation asked for meanwhile wins.
"""

from __future__ import annotations

import logging
import os
import secrets
import shutil
import signal
import socket
import tempfile
import threading
import time
import uuid
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

import psycopg
from sqlalchemy import delete, func, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, aliased, sessionmaker

from app.core.config import Settings
from app.models import BuildLog, BuildWorker, Deployment, DeploymentArtifact, Project
from app.models.enums import ACTIVE_STATUSES, DeploymentStatus, LogStream
from app.services import ratelimit
from app.services import sessions as sessions_service
from app.services.deployments import QUEUE_CHANNEL
from app.services.detection import DEFAULT_NODE
from app.services.github import GitHubClient
from app.worker import hostreport
from app.worker.pipeline import Control, Job, Pipeline
from app.worker.sandbox import DEPLOYMENT_LABEL, Docker, DockerError, ensure_builder_image
from app.worker.sources import Source

logger = logging.getLogger("pweb.worker")

CLAIM_LOCK = 0x70776562  # "pweb"
# Touched whenever the worker reports to the database. The container health check reads its
# age, so checking health needs no imports and no database connection of its own.
HEALTH_FILE = Path(tempfile.gettempdir()) / "pweb-worker.alive"
SWEEP_SECONDS = 15
ORPHAN_SECONDS = 300
# The Docker host report for the monitoring page, and platform housekeeping.
REPORT_SECONDS = 30
HOUSEKEEPING_SECONDS = 600


def new_worker_id() -> str:
    return f"{socket.gethostname()[:60]}-{os.getpid()}-{secrets.token_hex(3)}"


class Worker:
    def __init__(
        self,
        settings: Settings,
        sessions: sessionmaker[Session],
        *,
        docker: Docker | None = None,
        github_factory: Callable[[], GitHubClient] | None = None,
        source_factory: Callable[[uuid.UUID], Source | None] | None = None,
        worker_id: str | None = None,
    ) -> None:
        self.settings = settings
        self.sessions = sessions
        self.docker = docker or Docker(settings.docker_binary)
        self.github_factory = github_factory
        self.source_factory = source_factory
        self.id = worker_id or new_worker_id()
        self.running: dict[uuid.UUID, Control] = {}
        self._lock = threading.Lock()
        self.wake = threading.Event()
        self.stopping = threading.Event()

    # Registration

    def register(self) -> None:
        now = datetime.now(UTC)
        values = {
            "id": self.id,
            "hostname": socket.gethostname()[:255],
            "version": self.settings.version,
            "concurrency": self.settings.worker_concurrency,
            "running": len(self.running),
            "last_seen_at": now,
        }
        statement = pg_insert(BuildWorker).values(**values)
        statement = statement.on_conflict_do_update(
            index_elements=[BuildWorker.id],
            set_={"running": statement.excluded.running, "last_seen_at": now},
        )
        with self.sessions() as db:
            db.execute(statement)
            # Rows of workers gone for a day are only noise.
            gone = now - timedelta(days=1)
            db.execute(delete(BuildWorker).where(BuildWorker.last_seen_at < gone))
            db.commit()
        HEALTH_FILE.touch()

    def unregister(self) -> None:
        with self.sessions() as db:
            db.execute(delete(BuildWorker).where(BuildWorker.id == self.id))
            db.commit()

    # Claiming

    def claim(self, deployment_id: uuid.UUID | None = None) -> Job | None:
        """Take the oldest queued deployment the limits allow, or a given one."""
        settings = self.settings
        active = Deployment.status.in_(ACTIVE_STATUSES)
        other, other_project = aliased(Deployment), aliased(Project)
        owner_active = (
            select(func.count(other.id))
            .join(other_project, other_project.id == other.project_id)
            .where(other_project.owner_id == Project.owner_id, other.status.in_(ACTIVE_STATUSES))
            .scalar_subquery()
        )
        with self.sessions() as db:
            db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": CLAIM_LOCK})
            running = db.scalar(select(func.count(Deployment.id)).where(active)) or 0
            if running >= settings.worker_max_active:
                return None
            query = (
                select(Deployment.id)
                .join(Project, Project.id == Deployment.project_id)
                .where(
                    Deployment.status == DeploymentStatus.QUEUED,
                    owner_active < settings.worker_max_per_owner,
                )
                .order_by(Deployment.created_at, Deployment.id)
                .limit(1)
                .with_for_update(of=Deployment, skip_locked=True)
            )
            if deployment_id is not None:
                query = query.where(Deployment.id == deployment_id)
            chosen = db.scalar(query)
            if chosen is None:
                return None
            now = datetime.now(UTC)
            attempt = db.scalar(
                update(Deployment)
                .where(Deployment.id == chosen, Deployment.status == DeploymentStatus.QUEUED)
                .values(
                    status=DeploymentStatus.CLONING,
                    worker_id=self.id,
                    heartbeat_at=now,
                    started_at=now,
                    finished_at=None,
                    error_message=None,
                    attempt=Deployment.attempt + 1,
                )
                .returning(Deployment.attempt)
            )
            db.commit()
        if attempt is None:
            return None
        logger.info("Claimed deployment %s (attempt %s)", chosen, attempt)
        return Job(chosen, self.id, attempt)

    # Running

    def heartbeat(self) -> None:
        """Refresh the lease of every running build, and pass on cancellations."""
        with self._lock:
            running = dict(self.running)
        if not running:
            return
        with self.sessions() as db:
            rows = db.execute(
                update(Deployment)
                .where(
                    Deployment.id.in_(running),
                    Deployment.worker_id == self.id,
                    Deployment.status.in_(ACTIVE_STATUSES),
                )
                .values(heartbeat_at=datetime.now(UTC))
                .returning(Deployment.id, Deployment.cancel_requested_at)
            ).all()
            db.commit()
        held = {row.id: row.cancel_requested_at for row in rows}
        for deployment_id, control in running.items():
            if deployment_id not in held:
                control.request("lost")
            elif held[deployment_id] is not None:
                control.request("cancelled")

    def run_job(self, job: Job, source: Source | None = None) -> DeploymentStatus | None:
        control = Control()
        with self._lock:
            self.running[job.deployment_id] = control
        try:
            if source is None and self.source_factory is not None:
                source = self.source_factory(job.deployment_id)
            pipeline = Pipeline(
                job,
                self.settings,
                self.sessions,
                self.docker,
                control,
                github_factory=self.github_factory,
                source=source,
            )
            status = pipeline.run()
            logger.info("Deployment %s finished: %s", job.deployment_id, status)
            return status
        except Exception:
            logger.exception("Deployment %s crashed the pipeline", job.deployment_id)
            return None
        finally:
            with self._lock:
                self.running.pop(job.deployment_id, None)
            self.wake.set()

    def run_once(
        self, deployment_id: uuid.UUID | None = None, source: Source | None = None
    ) -> tuple[Job, DeploymentStatus | None] | None:
        """Claim one deployment and build it in this thread, with heartbeats. For tests and
        the `once` and `build-local` commands."""
        job = self.claim(deployment_id)
        if job is None:
            return None
        done = threading.Event()

        def beat() -> None:
            while not done.wait(self.settings.worker_heartbeat_seconds):
                try:
                    self.heartbeat()
                except SQLAlchemyError:
                    logger.warning("Heartbeat failed", exc_info=True)

        thread = threading.Thread(target=beat, daemon=True)
        thread.start()
        try:
            return job, self.run_job(job, source)
        finally:
            done.set()
            thread.join(timeout=10)

    # Recovery

    def sweep(self) -> int:
        """Recover deployments whose worker stopped sending heartbeats."""
        cutoff = datetime.now(UTC) - timedelta(seconds=self.settings.worker_lease_seconds)
        recovered = 0
        with self.sessions() as db:
            stale = db.execute(
                select(
                    Deployment.id,
                    Deployment.attempt,
                    Deployment.cancel_requested_at,
                    Deployment.worker_id,
                )
                .where(
                    Deployment.status.in_(ACTIVE_STATUSES),
                    or_(Deployment.heartbeat_at.is_(None), Deployment.heartbeat_at < cutoff),
                )
                .with_for_update(skip_locked=True)
            ).all()
            for row in stale:
                recovered += 1
                try:
                    self.docker.remove_labelled(f"{DEPLOYMENT_LABEL}={row.id}")
                except DockerError:
                    logger.warning("Could not remove containers of %s yet", row.id)
                status, message = self._recover(db, row)
                self._log(db, row.id, message)
                logger.warning("Recovered deployment %s from %s: %s", row.id, row.worker_id, status)
            db.commit()
        if recovered:
            self.wake.set()
        return recovered

    def _recover(self, db: Session, row) -> tuple[DeploymentStatus, str]:
        now = datetime.now(UTC)
        ended = {"worker_id": None, "heartbeat_at": None, "finished_at": now}
        if row.cancel_requested_at is not None:
            db.execute(
                update(Deployment)
                .where(Deployment.id == row.id)
                .values(status=DeploymentStatus.CANCELLED, error_message="Cancelled.", **ended)
            )
            return DeploymentStatus.CANCELLED, "The build's worker stopped; it was cancelled."
        max_attempts = self.settings.worker_max_attempts
        if row.attempt < max_attempts:
            try:
                with db.begin_nested():
                    db.execute(
                        update(Deployment)
                        .where(Deployment.id == row.id)
                        .values(
                            status=DeploymentStatus.QUEUED,
                            worker_id=None,
                            heartbeat_at=None,
                            started_at=None,
                            finished_at=None,
                        )
                    )
                db.execute(
                    text("SELECT pg_notify(:channel, :id)"),
                    {"channel": QUEUE_CHANNEL, "id": str(row.id)},
                )
                return (
                    DeploymentStatus.QUEUED,
                    f"The worker building this stopped responding. Queued again "
                    f"(attempt {row.attempt + 1} of {max_attempts}).",
                )
            except IntegrityError:
                message = "The worker stopped, and a newer deployment was already waiting."
        else:
            message = f"The worker stopped responding {row.attempt} times. Giving up."
        db.execute(
            update(Deployment)
            .where(Deployment.id == row.id)
            .values(status=DeploymentStatus.FAILED, error_message=message, **ended)
        )
        return DeploymentStatus.FAILED, message

    def _log(self, db: Session, deployment_id: uuid.UUID, message: str) -> None:
        last = db.scalar(
            select(func.max(BuildLog.sequence)).where(BuildLog.deployment_id == deployment_id)
        )
        db.add(
            BuildLog(
                deployment_id=deployment_id,
                sequence=(last if last is not None else -1) + 1,
                stream=LogStream.SYSTEM,
                message=message,
            )
        )

    def cleanup_orphans(self) -> int:
        """Remove containers and volumes of deployments that are no longer building."""
        try:
            labelled = self.docker.managed_deployments(self.settings.instance_id)
        except DockerError:
            return 0
        ids = set()
        for value in labelled:
            try:
                ids.add(uuid.UUID(value))
            except ValueError:
                continue
        if not ids:
            return 0
        cutoff = datetime.now(UTC) - timedelta(seconds=self.settings.worker_lease_seconds)
        with self.sessions() as db:
            alive = set(
                db.scalars(
                    select(Deployment.id).where(
                        Deployment.id.in_(ids),
                        Deployment.status.in_(ACTIVE_STATUSES),
                        Deployment.heartbeat_at >= cutoff,
                    )
                )
            )
        removed = 0
        for orphan in ids - alive:
            removed += self.docker.remove_labelled(f"{DEPLOYMENT_LABEL}={orphan}")
        if removed:
            logger.info("Removed %s leftover build containers and volumes", removed)
        return removed

    def cleanup_artifacts(self) -> int:
        """Remove stored artifacts of projects that no longer exist.

        The API deletes them itself when it can, but in Docker Compose it mounts the artifact
        volume read-only, so the worker, which owns the volume, makes sure they go.
        """
        root = self.settings.artifacts_dir
        if not root.is_dir():
            return 0
        folders: dict[uuid.UUID, Path] = {}
        for entry in root.iterdir():
            try:
                folders[uuid.UUID(entry.name)] = entry
            except ValueError:
                continue
        if not folders:
            return 0
        with self.sessions() as db:
            alive = set(db.scalars(select(Project.id).where(Project.id.in_(folders))))
            stored = set(db.scalars(select(DeploymentArtifact.storage_path)))
        removed = 0
        for project_id, folder in folders.items():
            if project_id not in alive and folder.is_dir():
                shutil.rmtree(folder, ignore_errors=True)
                removed += 1
        if removed:
            logger.info("Removed the artifacts of %s deleted projects", removed)
        removed_files = self._remove_unreferenced(
            {pid: folder for pid, folder in folders.items() if pid in alive}, stored
        )
        return removed + removed_files

    def _remove_unreferenced(self, folders: dict[uuid.UUID, Path], stored: set[str]) -> int:
        """Remove archives no artifact row points to: deleted on request or by retention.

        A build writes its archive just before the row, so only files older than the longest
        possible build are considered, and never those of a deployment still building.
        """
        cutoff = time.time() - self.settings.build_timeout_seconds - 600
        candidates: dict[Path, uuid.UUID] = {}
        for project_id, folder in folders.items():
            for path in folder.glob("*.tar.gz"):
                relative = f"{project_id}/{path.name}"
                try:
                    old = path.stat().st_mtime < cutoff
                    deployment_id = uuid.UUID(path.name.removesuffix(".tar.gz"))
                except (OSError, ValueError):
                    continue
                if relative not in stored and old:
                    candidates[path] = deployment_id
        if not candidates:
            return 0
        with self.sessions() as db:
            building = set(
                db.scalars(
                    select(Deployment.id).where(
                        Deployment.id.in_(set(candidates.values())),
                        Deployment.status.in_(ACTIVE_STATUSES),
                    )
                )
            )
        removed = 0
        for path, deployment_id in candidates.items():
            if deployment_id in building:
                continue
            path.unlink(missing_ok=True)
            Path(str(path).removesuffix(".tar.gz") + ".manifest.json").unlink(missing_ok=True)
            removed += 1
        if removed:
            logger.info("Removed %s artifacts that were deleted or expired", removed)
        return removed

    # Serving

    def _listen(self) -> None:
        url = self.settings.database_url.set(drivername="postgresql")
        conninfo = url.render_as_string(hide_password=False)
        while not self.stopping.is_set():
            try:
                with psycopg.connect(conninfo, autocommit=True, connect_timeout=5) as connection:
                    connection.execute(f"LISTEN {QUEUE_CHANNEL}")
                    while not self.stopping.is_set():
                        for _ in connection.notifies(timeout=5.0):
                            self.wake.set()
            except psycopg.Error:
                logger.warning("Lost the notification connection; polling until it returns")
                self.stopping.wait(5)

    def _maintain(self) -> None:
        last_sweep = last_orphans = last_housekeeping = 0.0
        while not self.stopping.wait(self.settings.worker_heartbeat_seconds):
            try:
                self.heartbeat()
                self.register()
                now = time.monotonic()
                if now - last_sweep >= SWEEP_SECONDS:
                    last_sweep = now
                    self.sweep()
                if now - last_orphans >= ORPHAN_SECONDS:
                    last_orphans = now
                    self.cleanup_orphans()
                    self.cleanup_artifacts()
                if now - last_housekeeping >= HOUSEKEEPING_SECONDS:
                    last_housekeeping = now
                    self.housekeeping()
            except (SQLAlchemyError, DockerError):
                logger.warning("Worker maintenance failed; retrying", exc_info=True)

    def housekeeping(self) -> None:
        """Delete ended sessions and old rate-limit counts. Any worker may do it; it is
        idempotent."""
        with self.sessions() as db:
            ended = sessions_service.purge(db)
            windows = ratelimit.purge(db)
        if ended or windows:
            logger.info("Housekeeping: %s ended sessions, %s rate-limit windows", ended, windows)

    def report_host(self, project: str | None) -> None:
        """Store what this worker sees of its Docker host (see app.worker.hostreport)."""
        report = hostreport.collect(self.docker, self.settings, project)
        with self.sessions() as db:
            db.execute(
                update(BuildWorker)
                .where(BuildWorker.id == self.id)
                .values(host_report=report, host_report_at=datetime.now(UTC))
            )
            db.commit()

    def _report(self) -> None:
        project = hostreport.compose_project(self.docker)
        while not self.stopping.is_set():
            try:
                self.report_host(project)
            except (SQLAlchemyError, DockerError, ValueError):
                logger.warning("Could not report the Docker host", exc_info=True)
            self.stopping.wait(REPORT_SECONDS)

    def _wait_for_docker(self) -> None:
        warned = False
        while not self.stopping.is_set() and not self.docker.available():
            if not warned:
                logger.error("Docker is not reachable. No build can run until it is.")
                warned = True
            self.stopping.wait(10)

    def serve(self, grace_seconds: float = 30) -> None:
        settings = self.settings
        logger.info(
            "Worker %s starting: %s at a time, %s MB / %s CPUs / %s MB disk per build",
            self.id,
            settings.worker_concurrency,
            settings.build_memory_mb,
            settings.build_cpus,
            settings.build_disk_mb,
        )
        for name in ("SIGTERM", "SIGINT"):
            if hasattr(signal, name):
                signal.signal(getattr(signal, name), lambda *_: self.stop())
        self._wait_for_docker()
        if self.stopping.is_set():
            return
        self.docker.ensure_network(settings.build_network)
        self.cleanup_orphans()
        self.cleanup_artifacts()
        self.sweep()
        self.register()
        for target in (self._listen, self._maintain, self._prepare_image, self._report):
            threading.Thread(target=target, daemon=True).start()

        futures: set[Future] = set()
        with ThreadPoolExecutor(settings.worker_concurrency, "pweb-build") as pool:
            while not self.stopping.is_set():
                futures = {f for f in futures if not f.done()}
                while len(futures) < settings.worker_concurrency and not self.stopping.is_set():
                    try:
                        job = self.claim()
                    except SQLAlchemyError:
                        logger.warning("Could not claim a deployment", exc_info=True)
                        job = None
                    if job is None:
                        break
                    futures.add(pool.submit(self.run_job, job))
                self.wake.wait(settings.worker_poll_seconds)
                self.wake.clear()

            logger.info("Stopping: waiting up to %ss for %s builds", grace_seconds, len(futures))
            deadline = time.monotonic() + grace_seconds
            while any(not f.done() for f in futures) and time.monotonic() < deadline:
                time.sleep(0.5)
            with self._lock:
                for control in self.running.values():
                    control.request("shutdown")
        self.unregister()
        logger.info("Worker %s stopped", self.id)

    def _prepare_image(self) -> None:
        try:
            ensure_builder_image(self.docker, self.settings, DEFAULT_NODE, logger.info)
        except DockerError:
            logger.warning("Could not prepare the default build image yet", exc_info=True)

    def stop(self) -> None:
        self.stopping.set()
        self.wake.set()
