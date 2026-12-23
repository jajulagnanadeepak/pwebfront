"""The hosting agent: makes what is served match what the database says.

Each pass, in this order:
1. Unpack pending releases (ready builds) from their checksum-verified artifacts. A release
   that unpacks is published at its own address; a production one also goes live when its
   project publishes automatically and nothing newer is live. One that fails to unpack never
   goes live, so a bad build cannot replace a working site.
2. Repair: a published release whose files are gone is unpacked again from its artifact.
3. Retention: per project, keep the newest PWEB_HOSTING_KEEP_RELEASES releases unpacked and
   the newest PWEB_ARTIFACT_KEEP artifacts stored. The live deployment is never touched.
4. Point every hostname at its release (atomic link switches), and remove hostnames that
   should no longer be served.
5. Issue missing certificates and write Traefik's routes, if they changed.
6. Remove releases that nothing points at and nothing needs.

The agent runs a pass when NOTIFY pweb_hosting arrives and every PWEB_HOSTING_POLL_SECONDS.
Passes are idempotent, so several agents, or a crash in the middle of one, are harmless.
Nginx and Traefik serve from the files alone: if the agent or the database stops, every site
keeps serving what it served last.
"""

from __future__ import annotations

import contextlib
import logging
import os
import secrets
import signal
import socket
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

import psycopg
from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.hosting.certs import CertificateStore, LocalCA
from app.hosting.gateway import GatewayWriter, render
from app.hosting.store import SiteStore, UnpackError
from app.models import Deployment, DeploymentArtifact, HostingAgent, Project, WebhookDelivery
from app.models.enums import ArtifactKind, Environment, ReleaseStatus
from app.services import artifacts, hosting
from app.services.audit import record

logger = logging.getLogger("pweb.hosting")

HEALTH_FILE = Path(tempfile.gettempdir()) / "pweb-hosting.alive"
WEBHOOK_RETENTION = timedelta(days=30)


@dataclass
class Report:
    unpacked: list[uuid.UUID] = field(default_factory=list)
    failed: list[uuid.UUID] = field(default_factory=list)
    activated: list[uuid.UUID] = field(default_factory=list)
    repaired: list[uuid.UUID] = field(default_factory=list)
    retired: int = 0
    links_changed: list[str] = field(default_factory=list)
    links_removed: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    certificates_issued: int = 0
    routes_written: bool = False
    releases_removed: int = 0
    routes: int = 0
    releases: int = 0
    errors: list[str] = field(default_factory=list)


def new_agent_id() -> str:
    return f"{socket.gethostname()[:60]}-{os.getpid()}-{secrets.token_hex(3)}"


class Agent:
    def __init__(
        self, settings: Settings, sessions: sessionmaker[Session], agent_id: str | None = None
    ) -> None:
        self.settings = settings
        self.sessions = sessions
        self.id = agent_id or new_agent_id()
        self.store = SiteStore(
            settings.sites_dir,
            max_bytes=settings.build_max_output_mb * 1024 * 1024,
            max_files=settings.build_max_output_files,
        )
        self.gateway = GatewayWriter(settings.routes_dir, settings.gateway_routes_dir)
        self.certificates = CertificateStore(settings.routes_dir, LocalCA(settings.ca_dir))
        self.wake = threading.Event()
        self.stopping = threading.Event()
        self._pass = threading.Lock()

    # One pass

    def reconcile(self) -> Report:
        with self._pass:
            report = Report()
            self.store.ensure()
            self._unpack_pending(report)
            self._repair(report)
            self._retain(report)
            self._route(report)
            self._collect(report)
            report.routes, report.releases = self.store.stats()
            return report

    def _artifact(self, db: Session, deployment_id: uuid.UUID) -> DeploymentArtifact | None:
        return db.scalar(
            select(DeploymentArtifact).where(
                DeploymentArtifact.deployment_id == deployment_id,
                DeploymentArtifact.kind == ArtifactKind.STATIC_BUNDLE,
            )
        )

    def _unpack(self, deployment_id: uuid.UUID) -> str | None:
        """Unpack one release from its stored artifact. Returns an error message, or None."""
        with self.sessions() as db:
            artifact = self._artifact(db, deployment_id)
        if artifact is None:
            return "The build stored no artifact."
        try:
            with artifacts.open_verified(self.settings, artifact) as stream:
                self.store.unpack(deployment_id, stream)
        except artifacts.ArtifactMissing:
            return "The stored artifact is missing."
        except artifacts.ArtifactCorrupt:
            return "The stored artifact no longer matches its checksum."
        except UnpackError as exc:
            return str(exc)
        except OSError as exc:
            logger.exception("Could not unpack %s", deployment_id)
            return f"The files could not be written: {exc.strerror or exc}"
        return None

    def _unpack_pending(self, report: Report) -> None:
        with self.sessions() as db:
            pending = db.execute(
                select(Deployment.id)
                .where(Deployment.release_status == ReleaseStatus.PENDING)
                .order_by(Deployment.number)
            ).all()
        for (deployment_id,) in pending:
            error = self._unpack(deployment_id)
            with self.sessions() as db:
                if error is None:
                    if self._release_ready(db, deployment_id):
                        report.activated.append(deployment_id)
                    report.unpacked.append(deployment_id)
                else:
                    db.execute(
                        update(Deployment)
                        .where(
                            Deployment.id == deployment_id,
                            Deployment.release_status == ReleaseStatus.PENDING,
                        )
                        .values(release_status=ReleaseStatus.FAILED, release_error=error[:500])
                    )
                    report.failed.append(deployment_id)
                    logger.warning("Release %s failed to unpack: %s", deployment_id, error)
                db.commit()

    def _release_ready(self, db: Session, deployment_id: uuid.UUID) -> bool:
        """Publish an unpacked release, and make it live if its project publishes
        automatically and nothing newer is live. Returns whether it went live."""
        row = db.execute(
            select(Deployment.project_id).where(Deployment.id == deployment_id)
        ).first()
        if row is None:
            return False
        db.execute(select(Project.id).where(Project.id == row.project_id).with_for_update())
        now = datetime.now(UTC)
        published = db.scalar(
            update(Deployment)
            .where(
                Deployment.id == deployment_id,
                Deployment.release_status == ReleaseStatus.PENDING,
            )
            .values(
                release_status=ReleaseStatus.AVAILABLE,
                release_error=None,
                is_published=True,
                published_at=func.coalesce(Deployment.published_at, now),
            )
            .returning(Deployment.id)
        )
        if published is None:
            return False  # Changed meanwhile (its files were deleted, say).
        deployment = db.get(Deployment, deployment_id)
        if deployment is None:
            return False
        db.refresh(deployment)
        project = deployment.project
        if (
            deployment.environment != Environment.PRODUCTION
            or not project.auto_publish
            or project.is_fixture
        ):
            hosting.notify(db)
            return False
        current = hosting.live_deployment(db, project.id)
        if current is not None and current.number >= deployment.number:
            hosting.notify(db)
            return False  # A newer build finished first, or an older one is pinned.
        if current is not None:
            db.execute(update(Deployment).where(Deployment.id == current.id).values(is_live=False))
        deployment.is_live = True
        deployment.activated_at = now
        previous = f" (replacing {current.number})" if current else ""
        record(
            db,
            "hosting.activated",
            f"Deployment {deployment.number} of {project.name} went live{previous}",
            project=project,
            deployment=deployment.number,
            previous=current.number if current else None,
            reason="auto",
        )
        hosting.notify(db)
        logger.info("Deployment %s of %s is live", deployment.number, project.slug)
        return True

    def _repair(self, report: Report) -> None:
        """Unpack again any release that should be on disk but is not (a wiped volume)."""
        with self.sessions() as db:
            rows = db.execute(
                select(Deployment.id, Deployment.is_live).where(
                    Deployment.release_status == ReleaseStatus.AVAILABLE
                )
            ).all()
        for deployment_id, is_live in rows:
            if self.store.has_release(deployment_id):
                continue
            error = self._unpack(deployment_id)
            if error is None:
                report.repaired.append(deployment_id)
                logger.info("Restored the files of %s", deployment_id)
                continue
            message = f"{deployment_id}: {error}"
            report.errors.append(message)
            if is_live:
                # Live rows must stay available; its address keeps its last link, if any.
                logger.error("The live release %s is missing: %s", deployment_id, error)
                continue
            with self.sessions() as db:
                db.execute(
                    update(Deployment)
                    .where(Deployment.id == deployment_id, Deployment.is_live.is_(False))
                    .values(
                        release_status=ReleaseStatus.FAILED,
                        release_error=error[:500],
                        is_published=False,
                    )
                )
                db.commit()

    def _retain(self, report: Report) -> None:
        """Bound disk use. Per project, unpublish and remove releases past the newest
        PWEB_HOSTING_KEEP_RELEASES, and delete artifacts past the newest PWEB_ARTIFACT_KEEP.
        The live deployment is never counted out. The worker deletes the artifact files."""
        settings = self.settings
        with self.sessions() as db:
            projects = db.scalars(
                select(Deployment.project_id)
                .where(Deployment.release_status.is_not(None))
                .group_by(Deployment.project_id)
                .having(
                    func.count()
                    > min(settings.hosting_keep_releases, settings.artifact_keep or 10**9)
                )
            ).all()
        for project_id in projects:
            with self.sessions() as db:
                db.execute(select(Project.id).where(Project.id == project_id).with_for_update())
                rows = db.execute(
                    select(Deployment.id, Deployment.release_status, Deployment.is_live)
                    .where(
                        Deployment.project_id == project_id,
                        Deployment.release_status.is_not(None),
                    )
                    .order_by(Deployment.number.desc())
                ).all()
                kept = 0
                retire: list[uuid.UUID] = []
                for deployment_id, status, is_live in rows:
                    if is_live:
                        continue
                    if status in {ReleaseStatus.AVAILABLE, ReleaseStatus.PENDING}:
                        kept += 1
                        if kept > settings.hosting_keep_releases:
                            retire.append(deployment_id)
                if retire:
                    db.execute(
                        update(Deployment)
                        .where(Deployment.id.in_(retire), Deployment.is_live.is_(False))
                        .values(is_published=False, release_status=ReleaseStatus.REMOVED)
                    )
                expire: list[uuid.UUID] = []
                if settings.artifact_keep:
                    with_artifacts = [
                        row[0]
                        for row in db.execute(
                            select(Deployment.id)
                            .join(DeploymentArtifact)
                            .where(
                                Deployment.project_id == project_id,
                                Deployment.is_live.is_(False),
                            )
                            .order_by(Deployment.number.desc())
                        ).all()
                    ]
                    expire = with_artifacts[settings.artifact_keep :]
                    if expire:
                        db.execute(
                            delete(DeploymentArtifact).where(
                                DeploymentArtifact.deployment_id.in_(expire)
                            )
                        )
                        db.execute(
                            update(Deployment)
                            .where(Deployment.id.in_(expire), Deployment.is_live.is_(False))
                            .values(is_published=False, release_status=ReleaseStatus.REMOVED)
                        )
                if retire or expire:
                    project = db.get(Project, project_id)
                    summary = (
                        f"Cleaned up {project.name if project else 'a project'}: "
                        f"{len(retire)} releases unpublished, {len(expire)} artifacts deleted"
                    )
                    record(db, "hosting.cleanup", summary, project=project)
                    report.retired += len(retire) + len(expire)
                db.commit()

    def _route(self, report: Report) -> None:
        with self.sessions() as db:
            routes = hosting.desired_routes(db, self.settings)
        wanted = {route.hostname: route.deployment_id for route in routes}
        applied = self.store.apply(wanted)
        report.links_changed = applied.changed
        report.links_removed = applied.removed
        report.missing = applied.missing
        # Route every hostname that has a link now. That includes one whose new release is
        # missing but whose old link still serves: the previous site beats an error page.
        linked = set(self.store.linked())
        served = [route for route in routes if route.hostname in linked]
        try:
            with_certs, issued = self.certificates.ensure({route.hostname for route in served})
        except (OSError, ValueError) as exc:
            logger.exception("Could not prepare certificates")
            report.errors.append(f"certificates: {exc}")
            with_certs, issued = set(), 0
        report.certificates_issued = issued
        paths = {}
        for hostname in with_certs:
            cert, key = self.certificates.paths(hostname)
            paths[hostname] = (self.gateway.gateway_path(cert), self.gateway.gateway_path(key))
        config = render(served, paths, self.settings.sites_service)
        report.routes_written = self.gateway.write(config)
        if applied.changed or applied.removed or report.routes_written:
            logger.info(
                "Routes: %s switched, %s removed, %s served",
                len(applied.changed),
                len(applied.removed),
                len(served),
            )

    def _collect(self, report: Report) -> None:
        with self.sessions() as db:
            keep = set(
                db.scalars(
                    select(Deployment.id).where(
                        Deployment.release_status.in_(
                            [ReleaseStatus.AVAILABLE, ReleaseStatus.PENDING]
                        )
                    )
                )
            )
            cutoff = datetime.now(UTC) - WEBHOOK_RETENTION
            db.execute(delete(WebhookDelivery).where(WebhookDelivery.created_at < cutoff))
            db.commit()
        removed = self.store.collect(keep)
        report.releases_removed = len(removed)
        if removed:
            logger.info("Removed %s releases nothing serves", len(removed))

    # Reporting

    def register(self, report: Report | None, error: str | None = None) -> None:
        now = datetime.now(UTC)
        values = {
            "id": self.id,
            "hostname": socket.gethostname()[:255],
            "version": self.settings.version,
            "last_seen_at": now,
            "routes": report.routes if report else 0,
            "releases": report.releases if report else 0,
            "last_error": None,
        }
        problems = [error] if error else (report.errors if report else [])
        if problems:
            values["last_error"] = "; ".join(problems)[:500]
        statement = pg_insert(HostingAgent).values(**values)
        statement = statement.on_conflict_do_update(
            index_elements=[HostingAgent.id],
            set_={key: statement.excluded[key] for key in values if key != "id"},
        )
        with self.sessions() as db:
            db.execute(statement)
            db.execute(
                delete(HostingAgent).where(HostingAgent.last_seen_at < now - timedelta(days=1))
            )
            db.commit()
        HEALTH_FILE.touch()

    def unregister(self) -> None:
        with self.sessions() as db:
            db.execute(delete(HostingAgent).where(HostingAgent.id == self.id))
            db.commit()

    # Serving

    def _listen(self) -> None:
        url = self.settings.database_url.set(drivername="postgresql")
        conninfo = url.render_as_string(hide_password=False)
        while not self.stopping.is_set():
            try:
                with psycopg.connect(conninfo, autocommit=True, connect_timeout=5) as connection:
                    connection.execute(f"LISTEN {hosting.HOSTING_CHANNEL}")
                    while not self.stopping.is_set():
                        for _ in connection.notifies(timeout=5.0):
                            self.wake.set()
            except psycopg.Error:
                logger.warning("Lost the notification connection; polling until it returns")
                self.stopping.wait(5)

    def serve(self) -> None:
        for name in ("SIGTERM", "SIGINT"):
            if hasattr(signal, name):
                signal.signal(getattr(signal, name), lambda *_: self.stop())
        logger.info(
            "Hosting agent %s serving %s from %s",
            self.id,
            self.settings.sites_domain,
            self.settings.sites_dir,
        )
        threading.Thread(target=self._listen, daemon=True).start()
        while not self.stopping.is_set():
            # Changes often come in bursts (a switch, then its audit); take them together.
            self.wake.clear()
            started = time.monotonic()
            try:
                report = self.reconcile()
                self.register(report)
            except (SQLAlchemyError, psycopg.Error) as exc:
                logger.warning("The database is unavailable; sites keep serving: %s", exc)
            except Exception as exc:
                logger.exception("Hosting pass failed")
                with contextlib.suppress(SQLAlchemyError):
                    self.register(None, f"pass failed: {exc}")
            elapsed = time.monotonic() - started
            self.wake.wait(max(self.settings.hosting_poll_seconds - elapsed, 0.05))
        with contextlib.suppress(SQLAlchemyError):
            self.unregister()
        logger.info("Hosting agent %s stopped", self.id)

    def stop(self) -> None:
        self.stopping.set()
        self.wake.set()
