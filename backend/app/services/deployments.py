"""Deployment requests, history, cancellation and logs.

A request becomes a `queued` row. Build workers (app.worker) claim queued rows and move them
through cloning, installing, building and packaging to ready or failed. Nothing in the API
process runs a build.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import exists, func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, contains_eager, joinedload, selectinload

from app.core.crypto import SecretBox
from app.core.errors import conflict, not_found
from app.models import BuildLog, BuildWorker, Deployment, Project
from app.models.enums import (
    ACTIVE_STATUSES,
    FINISHED_STATUSES,
    DeploymentStatus,
    DeploymentTrigger,
    Environment,
    RepositoryProvider,
)
from app.schemas.api import DeploymentCreate
from app.services import github_accounts
from app.services.audit import Actor, record
from app.services.github import CommitInfo, GitHubClient, parse_repository_url

# The channel workers LISTEN on. The payload is the deployment id.
QUEUE_CHANNEL = "pweb_deployments"
# A worker that has not reported for this long is not counted as available.
WORKER_STALE_SECONDS = 60


def engine_available(db: Session) -> bool:
    """True while at least one build worker has reported in the last minute."""
    since = datetime.now(UTC) - timedelta(seconds=WORKER_STALE_SECONDS)
    return bool(db.scalar(select(exists().where(BuildWorker.last_seen_at >= since))))


def _resolve_commit(
    db: Session, actor: Actor, project: Project, branch: str, github: GitHubClient, box: SecretBox
) -> CommitInfo | None:
    repository = project.repository
    if repository is None or repository.provider != RepositoryProvider.GITHUB:
        return None  # The worker checks the branch when it clones.
    ref = parse_repository_url(repository.url, github.settings.github_web_url)
    if ref is None:
        return None
    return github_accounts.check_branch(
        db, actor.user, github, box, ref, branch, private=repository.is_private
    )


def queue_deployment(
    db: Session,
    actor: Actor,
    project: Project,
    data: DeploymentCreate,
    github: GitHubClient,
    box: SecretBox,
    *,
    trigger: DeploymentTrigger = DeploymentTrigger.MANUAL,
    commit: CommitInfo | None = None,
) -> Deployment:
    """Queue a build. `commit` pins an exact commit (redeploys); otherwise the branch's latest
    commit is asked for now, so the build is of what the branch held when it was requested."""
    if project.is_fixture:
        raise conflict("fixture_project", "Sample projects have no real repository to build.")
    if project.repository is None:
        raise conflict("repository_required", "Connect a repository before you deploy.")
    branch = data.branch or project.repository.default_branch
    # Ask GitHub before taking any lock: the branch must exist and the user must still have
    # access. A public repository is queued even when GitHub cannot be reached.
    if commit is None:
        commit = _resolve_commit(db, actor, project, branch, github, box)

    # Holding the project row makes the next number safe to compute, and the duplicate check
    # below exact: two identical requests are serialised here.
    db.execute(select(Project.id).where(Project.id == project.id).with_for_update())
    if commit is not None:
        building = db.scalar(
            select(Deployment.number).where(
                Deployment.project_id == project.id,
                Deployment.environment == data.environment,
                Deployment.commit_sha == commit.sha,
                Deployment.status.in_(ACTIVE_STATUSES),
            )
        )
        if building is not None:
            db.rollback()
            raise conflict(
                "already_building",
                f"Deployment {building} is already building this commit. Wait for it, or "
                "cancel it to start again.",
            )
    last = db.scalar(select(func.max(Deployment.number)).where(Deployment.project_id == project.id))
    deployment = Deployment(
        project=project,
        created_by_id=actor.user.id,
        number=(last or 0) + 1,
        status=DeploymentStatus.QUEUED,
        environment=data.environment,
        branch=branch,
        commit_sha=commit.sha if commit else None,
        commit_message=commit.message if commit else None,
        commit_author=commit.author if commit else None,
        trigger=trigger,
    )
    db.add(deployment)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise conflict(
            "already_queued",
            f"A {data.environment.value} deployment is already waiting. Cancel it to queue again.",
        ) from exc
    summary = f"Queued deployment {deployment.number} of {project.name}"
    record(
        db,
        "deployment.queued",
        summary,
        actor=actor,
        project=project,
        branch=branch,
        trigger=trigger.value,
    )
    # Delivered to listening workers when this transaction commits, and never if it does not.
    notify = text("SELECT pg_notify(:channel, :id)")
    db.execute(notify, {"channel": QUEUE_CHANNEL, "id": str(deployment.id)})
    db.commit()
    db.refresh(deployment)
    return deployment


def redeploy(
    db: Session,
    actor: Actor,
    project: Project,
    source_id: uuid.UUID | None,
    github: GitHubClient,
    box: SecretBox,
) -> Deployment:
    """Build again: the commit of a given deployment, else of the live one, else the default
    branch's latest commit. Always a production build; it goes live as usual when it succeeds."""
    source: Deployment | None
    if source_id is not None:
        source = db.get(Deployment, source_id)
        if source is None or source.project_id != project.id:
            raise not_found("Deployment")
    else:
        source = db.scalar(
            select(Deployment).where(
                Deployment.project_id == project.id, Deployment.is_live.is_(True)
            )
        )
    if source is not None and source.trigger == DeploymentTrigger.LOCAL:
        raise conflict(
            "local_build", "That deployment was built from a local folder, not the repository."
        )
    pinned = None
    if source is not None and source.commit_sha:
        pinned = CommitInfo(
            sha=source.commit_sha,
            message=source.commit_message or "",
            author=source.commit_author,
            committed_at=None,
            url=None,
        )
    data = DeploymentCreate(
        environment=Environment.PRODUCTION, branch=source.branch if source else None
    )
    return queue_deployment(
        db, actor, project, data, github, box, trigger=DeploymentTrigger.REDEPLOY, commit=pinned
    )


def list_deployments(
    db: Session,
    actor: Actor,
    *,
    project_slug: str | None = None,
    status: DeploymentStatus | None = None,
    environment: Environment | None = None,
    limit: int = 25,
    offset: int = 0,
) -> tuple[Sequence[Deployment], int]:
    filters = [Project.owner_id == actor.user.id]
    if project_slug:
        filters.append(Project.slug == project_slug)
    if status:
        filters.append(Deployment.status == status)
    if environment:
        filters.append(Deployment.environment == environment)
    total = db.scalar(select(func.count(Deployment.id)).join(Deployment.project).where(*filters))
    items = db.scalars(
        select(Deployment)
        .join(Deployment.project)
        .options(contains_eager(Deployment.project))
        .where(*filters)
        .order_by(Deployment.created_at.desc(), Deployment.id)
        .limit(limit)
        .offset(offset)
    ).all()
    return items, total or 0


def get_deployment(db: Session, actor: Actor, deployment_id: uuid.UUID) -> Deployment:
    deployment = db.scalar(
        select(Deployment)
        .join(Deployment.project)
        .options(joinedload(Deployment.project), selectinload(Deployment.artifacts))
        .where(Deployment.id == deployment_id, Project.owner_id == actor.user.id)
    )
    if deployment is None:
        raise not_found("Deployment")
    return deployment


def cancel_deployment(db: Session, actor: Actor, deployment: Deployment) -> Deployment:
    """Cancel a queued deployment now, or ask the worker to stop a running build."""
    now = datetime.now(UTC)
    # Each UPDATE checks the status itself, so a worker claiming or finishing the row in
    # between cannot be overwritten.
    cancelled = db.scalar(
        update(Deployment)
        .where(Deployment.id == deployment.id, Deployment.status == DeploymentStatus.QUEUED)
        .values(status=DeploymentStatus.CANCELLED, finished_at=now)
        .returning(Deployment.id)
    )
    if cancelled is not None:
        summary = f"Cancelled deployment {deployment.number} of {deployment.project.name}"
        record(db, "deployment.cancelled", summary, actor=actor, project=deployment.project)
    else:
        requested = db.scalar(
            update(Deployment)
            .where(
                Deployment.id == deployment.id,
                Deployment.status.in_(ACTIVE_STATUSES),
                Deployment.cancel_requested_at.is_(None),
            )
            .values(cancel_requested_at=now)
            .returning(Deployment.id)
        )
        if requested is None:
            db.rollback()
            db.refresh(deployment)
            if deployment.status in ACTIVE_STATUSES:
                return deployment  # Already asked; asking twice changes nothing.
            raise conflict(
                "not_cancellable", "Only a queued or running deployment can be cancelled."
            )
        summary = f"Asked to stop the build of deployment {deployment.number}"
        record(db, "deployment.cancel_requested", summary, actor=actor, project=deployment.project)
    db.commit()
    db.refresh(deployment)
    return deployment


def count_logs(db: Session, deployment: Deployment) -> int:
    query = select(func.count(BuildLog.id)).where(BuildLog.deployment_id == deployment.id)
    return db.scalar(query) or 0


def read_logs(
    db: Session, deployment_id: uuid.UUID, after: int, limit: int
) -> tuple[Sequence[BuildLog], bool]:
    """Return a page of lines after a sequence number, and whether more exist."""
    rows = db.scalars(
        select(BuildLog)
        .where(BuildLog.deployment_id == deployment_id, BuildLog.sequence > after)
        .order_by(BuildLog.sequence)
        .limit(limit + 1)
    ).all()
    return rows[:limit], len(rows) > limit


def iter_log_text(db: Session, deployment: Deployment) -> Iterator[str]:
    after, more = -1, True
    while more:
        lines, more = read_logs(db, deployment.id, after, 1000)
        for line in lines:
            step = f"[{line.step.value}] " if line.step else ""
            yield f"{line.created_at.isoformat()} [{line.stream.value}] {step}{line.message}\n"
            after = line.sequence


@dataclass(frozen=True)
class StreamSnapshot:
    lines: Sequence[BuildLog]
    more: bool
    status: DeploymentStatus
    error_message: str | None
    duration_seconds: float | None
    cancel_requested: bool

    @property
    def finished(self) -> bool:
        return self.status in FINISHED_STATUSES


def stream_snapshot(
    db: Session, owner_id: uuid.UUID, deployment_id: uuid.UUID, after: int, limit: int = 500
) -> StreamSnapshot | None:
    """New log lines and the current status, for the live stream. None once it is gone."""
    deployment = db.scalar(
        select(Deployment)
        .join(Deployment.project)
        .where(Deployment.id == deployment_id, Project.owner_id == owner_id)
    )
    if deployment is None:
        return None
    lines, more = read_logs(db, deployment_id, after, limit)
    return StreamSnapshot(
        lines=lines,
        more=more,
        status=deployment.status,
        error_message=deployment.error_message,
        duration_seconds=deployment.duration_seconds,
        cancel_requested=deployment.cancel_requested,
    )
