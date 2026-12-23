"""What is served where: publishing, going live, rolling back, taking a site offline.

The database says what should be served; the hosting agent (app.hosting) makes the files and
routes match within a second of each change. Every change here is one transaction that ends
with NOTIFY pweb_hosting, so the agent hears about it after it commits and never before.

    ready deployment --agent unpacks--> release available --> published at its own address
                                                          \\-> live at the project's addresses

Rules the database enforces (see app.models.deployment):
- at most one live deployment per project (unique index), and only a ready, unpacked,
  published production deployment can be live;
- only an unpacked release can be published.
Rules enforced here: the live deployment cannot be unpublished, nor its artifact deleted.
"""

from __future__ import annotations

import contextlib
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, exists, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.core.config import Settings
from app.core.errors import ApiError, conflict
from app.models import (
    AuditEvent,
    Deployment,
    DeploymentArtifact,
    Domain,
    HostingAgent,
    Project,
)
from app.models.enums import (
    ArtifactKind,
    DeploymentStatus,
    DeploymentTrigger,
    DomainStatus,
    Environment,
    ReleaseStatus,
)
from app.schemas.api import (
    ActivityOut,
    DeploymentOut,
    HostingOut,
    HostingUpdate,
    RouteOut,
    WebhookInfo,
)
from app.services import artifacts
from app.services.audit import Actor, record

HOSTING_CHANNEL = "pweb_hosting"
# Deployment addresses are <subdomain>--<number>; subdomains never contain "--".
DEPLOYMENT_SEPARATOR = "--"
AGENT_STALE_SECONDS = 60
HISTORY_LIMIT = 20


# Addresses


def production_hostname(project: Project, settings: Settings) -> str:
    return f"{project.subdomain}.{settings.sites_domain}"


def deployment_hostname(subdomain: str, number: int, settings: Settings) -> str:
    return f"{subdomain}{DEPLOYMENT_SEPARATOR}{number}.{settings.sites_domain}"


def is_local(settings: Settings) -> bool:
    domain = settings.sites_domain
    return domain == "localhost" or domain.endswith(".localhost")


def deployment_out(deployment: Deployment, settings: Settings) -> DeploymentOut:
    """A deployment for the API, with its own address while it is published."""
    out = DeploymentOut.model_validate(deployment)
    if deployment.is_published:
        host = deployment_hostname(deployment.project.subdomain, deployment.number, settings)
        out.url = settings.site_url(host)
    return out


def notify(db: Session) -> None:
    """Wake the hosting agents once the caller's transaction commits."""
    db.execute(text("SELECT pg_notify(:channel, '')"), {"channel": HOSTING_CHANNEL})


def agent_available(db: Session) -> bool:
    since = datetime.now(UTC) - timedelta(seconds=AGENT_STALE_SECONDS)
    return bool(db.scalar(select(exists().where(HostingAgent.last_seen_at >= since))))


# Reading


def live_deployment(db: Session, project_id: uuid.UUID) -> Deployment | None:
    return db.scalar(
        select(Deployment)
        .options(joinedload(Deployment.project))
        .where(Deployment.project_id == project_id, Deployment.is_live.is_(True))
    )


def history(db: Session, project: Project) -> Sequence[AuditEvent]:
    return db.scalars(
        select(AuditEvent)
        .where(AuditEvent.project_id == project.id, AuditEvent.action.like("hosting.%"))
        .order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc())
        .limit(HISTORY_LIMIT)
    ).all()


@dataclass(frozen=True)
class Route:
    """One hostname the gateway should send to one release."""

    hostname: str
    deployment_id: uuid.UUID
    deployment_number: int
    project_id: uuid.UUID
    kind: str  # production, domain, deployment
    spa_fallback: bool


def desired_routes(
    db: Session, settings: Settings, project_id: uuid.UUID | None = None
) -> list[Route]:
    """Every hostname that should be served now, from the database alone."""
    filters = [Project.is_fixture.is_(False)]
    if project_id is not None:
        filters.append(Project.id == project_id)
    routes: list[Route] = []
    live = db.execute(
        select(
            Deployment.id, Deployment.number, Project.id, Project.subdomain, Project.spa_fallback
        )
        .join(Project, Project.id == Deployment.project_id)
        .where(Deployment.is_live.is_(True), *filters)
    ).all()
    live_by_project = {row[2]: row for row in live}
    for deployment_id, number, pid, subdomain, spa in live:
        host = f"{subdomain}.{settings.sites_domain}"
        routes.append(Route(host, deployment_id, number, pid, "production", spa))
    if live_by_project:
        domains = db.execute(
            select(Domain.hostname, Domain.project_id).where(
                Domain.status == DomainStatus.VERIFIED,
                Domain.project_id.in_(live_by_project),
            )
        ).all()
        for hostname, pid in domains:
            deployment_id, number, _, _, spa = live_by_project[pid]
            routes.append(Route(hostname, deployment_id, number, pid, "domain", spa))
    published = db.execute(
        select(
            Deployment.id, Deployment.number, Project.id, Project.subdomain, Project.spa_fallback
        )
        .join(Project, Project.id == Deployment.project_id)
        .where(Deployment.is_published.is_(True), *filters)
        .order_by(Project.subdomain, Deployment.number.desc())
    ).all()
    for deployment_id, number, pid, subdomain, spa in published:
        host = deployment_hostname(subdomain, number, settings)
        routes.append(Route(host, deployment_id, number, pid, "deployment", spa))
    return routes


def present(db: Session, project: Project, settings: Settings) -> HostingOut:
    live = live_deployment(db, project.id)
    host = production_hostname(project, settings)
    repository = project.repository
    return HostingOut(
        subdomain=project.subdomain,
        production_hostname=host,
        production_url=settings.site_url(host),
        production_http_url=settings.site_url(host, https=False),
        live=deployment_out(live, settings) if live else None,
        auto_publish=project.auto_publish,
        spa_fallback=project.spa_fallback,
        webhook=WebhookInfo(
            enabled=project.auto_deploy,
            has_secret=project.webhook_secret_encrypted is not None,
            url=f"{settings.public_url}/api/webhooks/github/{project.id}",
            branch=repository.default_branch if repository else None,
            app_webhooks=bool(settings.github_webhook_secret.get_secret_value()),
        ),
        routes=[
            RouteOut(
                hostname=route.hostname,
                url=settings.site_url(route.hostname),
                http_url=settings.site_url(route.hostname, https=False),
                kind=route.kind,  # type: ignore[arg-type]
                deployment_id=route.deployment_id,
                deployment_number=route.deployment_number,
            )
            for route in desired_routes(db, settings, project.id)
        ],
        history=[ActivityOut.model_validate(event) for event in history(db, project)],
        agent_available=agent_available(db),
        https=settings.sites_https,
        local=is_local(settings),
    )


# Changing


def _lock(db: Session, project_id: uuid.UUID) -> None:
    """Serialise every hosting change of one project: activations, retention, deletions."""
    db.execute(select(Project.id).where(Project.id == project_id).with_for_update())


def _releasable(deployment: Deployment) -> None:
    if deployment.project.is_fixture:
        raise conflict("fixture_project", "Sample deployments have no files to serve.")
    if deployment.status != DeploymentStatus.READY:
        raise conflict("not_ready", "Only a deployment whose build succeeded can be served.")


def _release_problem(deployment: Deployment) -> ApiError:
    messages = {
        ReleaseStatus.PENDING: "Its files are still being unpacked. Try again in a moment.",
        ReleaseStatus.FAILED: f"Its files could not be unpacked: {deployment.release_error}",
        ReleaseStatus.REMOVED: "Its files were cleaned up. Publish it again first.",
    }
    message = messages.get(deployment.release_status, "It has no stored files to serve.")  # type: ignore[arg-type]
    return conflict("release_not_available", message)


def activate(
    db: Session, actor: Actor | None, deployment: Deployment, *, reason: str = "manual"
) -> Deployment:
    """Make a deployment the one the project's addresses serve. An older one than the current
    live deployment is a rollback, which also pauses automatic publishing, so the next push
    does not undo it."""
    project = deployment.project
    _lock(db, project.id)
    db.refresh(deployment)
    db.refresh(project)
    _releasable(deployment)
    if deployment.environment != Environment.PRODUCTION:
        raise conflict(
            "preview_deployment",
            "Preview deployments are built with preview variables. Redeploy the commit to "
            "production instead.",
        )
    if deployment.release_status != ReleaseStatus.AVAILABLE:
        raise _release_problem(deployment)
    current = live_deployment(db, project.id)
    if current is not None and current.id == deployment.id:
        db.rollback()
        return deployment
    now = datetime.now(UTC)
    if current is not None:
        # The unique index allows one live row, checked per statement, so clear it first.
        db.execute(update(Deployment).where(Deployment.id == current.id).values(is_live=False))
    deployment.is_live = True
    deployment.is_published = True
    deployment.published_at = deployment.published_at or now
    deployment.activated_at = now
    rollback = current is not None and deployment.number < current.number
    if rollback and project.auto_publish:
        project.auto_publish = False
    action = "hosting.rolled_back" if rollback else "hosting.activated"
    verb = "Rolled back" if rollback else "Switched"
    summary = f"{verb} {project.name} to deployment {deployment.number}" + (
        f" from {current.number}" if current else ""
    )
    record(
        db,
        action,
        summary,
        actor=actor,
        project=project,
        deployment=deployment.number,
        previous=current.number if current else None,
        reason=reason,
    )
    notify(db)
    db.commit()
    db.refresh(deployment)
    return deployment


def take_offline(db: Session, actor: Actor, project: Project) -> None:
    """Stop serving the project's addresses. Deployments and their own addresses stay."""
    _lock(db, project.id)
    current = live_deployment(db, project.id)
    if current is None:
        db.rollback()
        return
    db.execute(update(Deployment).where(Deployment.id == current.id).values(is_live=False))
    summary = f"Took {project.name} offline (deployment {current.number} was live)"
    record(db, "hosting.offline", summary, actor=actor, project=project, previous=current.number)
    notify(db)
    db.commit()


def publish(db: Session, actor: Actor, deployment: Deployment) -> Deployment:
    """Serve a deployment at its own address. Files that were cleaned up are unpacked again
    from the stored artifact first, and it is published once they are back."""
    project = deployment.project
    _lock(db, project.id)
    db.refresh(deployment)
    _releasable(deployment)
    status = deployment.release_status
    if status == ReleaseStatus.AVAILABLE:
        if deployment.is_published:
            db.rollback()
            return deployment
        deployment.is_published = True
        deployment.published_at = datetime.now(UTC)
    elif status == ReleaseStatus.PENDING:
        db.rollback()
        return deployment
    else:
        has_artifact = db.scalar(
            select(
                exists().where(
                    DeploymentArtifact.deployment_id == deployment.id,
                    DeploymentArtifact.kind == ArtifactKind.STATIC_BUNDLE,
                )
            )
        )
        if not has_artifact:
            raise conflict(
                "artifact_missing", "Its artifact was deleted. Redeploy the commit instead."
            )
        deployment.release_status = ReleaseStatus.PENDING
        deployment.release_error = None
    summary = f"Published deployment {deployment.number} of {project.name}"
    record(
        db, "hosting.published", summary, actor=actor, project=project, deployment=deployment.number
    )
    notify(db)
    db.commit()
    db.refresh(deployment)
    return deployment


def unpublish(db: Session, actor: Actor, deployment: Deployment) -> Deployment:
    project = deployment.project
    _lock(db, project.id)
    db.refresh(deployment)
    if deployment.is_live:
        raise conflict(
            "deployment_live",
            "This deployment is live. Switch production to another deployment, or take the "
            "site offline, first.",
        )
    if not deployment.is_published:
        db.rollback()
        return deployment
    deployment.is_published = False
    summary = f"Unpublished deployment {deployment.number} of {project.name}"
    record(
        db,
        "hosting.unpublished",
        summary,
        actor=actor,
        project=project,
        deployment=deployment.number,
    )
    notify(db)
    db.commit()
    db.refresh(deployment)
    return deployment


def delete_artifact(db: Session, actor: Actor, deployment: Deployment, settings: Settings) -> None:
    """Delete a deployment's stored files: its artifact and its unpacked release. Refused for
    the live deployment, whose files serve production traffic."""
    project = deployment.project
    _lock(db, project.id)
    db.refresh(deployment)
    if deployment.is_live:
        raise conflict(
            "deployment_live",
            "This deployment serves production. Switch to another deployment, or take the "
            "site offline, before deleting its files.",
        )
    paths = list(
        db.scalars(
            select(DeploymentArtifact.storage_path).where(
                DeploymentArtifact.deployment_id == deployment.id
            )
        )
    )
    if not paths and deployment.release_status in {None, ReleaseStatus.REMOVED}:
        db.rollback()
        return
    db.execute(delete(DeploymentArtifact).where(DeploymentArtifact.deployment_id == deployment.id))
    deployment.is_published = False
    if deployment.release_status is not None:
        deployment.release_status = ReleaseStatus.REMOVED
    summary = f"Deleted the files of deployment {deployment.number} of {project.name}"
    record(
        db,
        "hosting.artifact_deleted",
        summary,
        actor=actor,
        project=project,
        deployment=deployment.number,
    )
    notify(db)
    db.commit()
    # Where the API cannot write the store (Compose mounts it read-only), the worker removes
    # files that no row points to.
    for path in paths:
        for stored in (path, artifacts.manifest_path(path)):
            with contextlib.suppress(OSError, artifacts.ArtifactMissing):
                artifacts.resolve(settings, stored).unlink(missing_ok=True)


SETTING_NAMES = {
    "auto_publish": "automatic publishing",
    "auto_deploy": "deploy on push",
    "spa_fallback": "single-page app fallback",
}


def describe_setting(name: str, value: object) -> str:
    """Words for an audit summary: "turned on deploy on push", "address set to shop"."""
    if name == "subdomain":
        return f"address set to {value}"
    label = SETTING_NAMES.get(name, name.replace("_", " "))
    if isinstance(value, bool):
        return f"turned {'on' if value else 'off'} {label}"
    return f"{label} set to {value}"


def update_settings(db: Session, actor: Actor, project: Project, data: HostingUpdate) -> Project:
    changes = data.model_dump(exclude_unset=True, exclude_none=True)
    if not changes:
        return project
    if "auto_deploy" in changes and changes["auto_deploy"] and project.repository is None:
        raise conflict("repository_required", "Connect a repository first.", "auto_deploy")
    for name, value in changes.items():
        setattr(project, name, value)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise conflict(
            "subdomain_taken", "Another project already uses that address.", "subdomain"
        ) from exc
    described = "; ".join(describe_setting(name, value) for name, value in sorted(changes.items()))
    record(
        db,
        "hosting.settings",
        f"Changed hosting of {project.name}: {described}",
        actor=actor,
        project=project,
        **changes,
    )
    notify(db)
    db.commit()
    db.refresh(project)
    return project


def mark_pending(db: Session, deployment_id: uuid.UUID) -> None:
    """A build finished with an artifact: ask the agent to unpack it (the worker calls this in
    the transaction that marks the deployment ready)."""
    db.execute(
        update(Deployment)
        .where(Deployment.id == deployment_id)
        .values(release_status=ReleaseStatus.PENDING)
    )
    notify(db)


def trigger_label(trigger: DeploymentTrigger) -> str:
    return {
        DeploymentTrigger.MANUAL: "Started from the dashboard",
        DeploymentTrigger.REDEPLOY: "Redeploy",
        DeploymentTrigger.WEBHOOK: "Push to GitHub",
        DeploymentTrigger.LOCAL: "Local build",
    }[trigger]
