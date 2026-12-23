"""Read-only numbers for the dashboard and analytics pages. Days are UTC days."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

from sqlalchemy import Date, cast, func, select
from sqlalchemy.orm import Session

from app.models import AuditEvent, Deployment, Project
from app.models.enums import DeploymentStatus
from app.schemas.api import AnalyticsOut, DailyBuilds, DashboardStats, ProjectBuilds, ProjectRef
from app.services.audit import Actor

_SUCCEEDED = func.count().filter(Deployment.status == DeploymentStatus.READY)
_FAILED = func.count().filter(Deployment.status == DeploymentStatus.FAILED)
_SECONDS = func.extract("epoch", Deployment.finished_at - Deployment.started_at)
_MEDIAN = func.percentile_cont(0.5).within_group(_SECONDS)


def dashboard_stats(db: Session, actor: Actor) -> DashboardStats:
    owned = Project.owner_id == actor.user.id
    projects, fixtures = db.execute(
        select(func.count(), func.count().filter(Project.is_fixture)).where(owned)
    ).one()
    succeeded, failed, live = db.execute(
        select(_SUCCEEDED, _FAILED, func.count().filter(Deployment.is_live))
        .select_from(Deployment)
        .join(Deployment.project)
        .where(owned)
    ).one()
    return DashboardStats(
        total_projects=projects,
        fixture_projects=fixtures,
        successful_deployments=succeeded,
        failed_deployments=failed,
        running_websites=live,
    )


def recent_activity(db: Session, actor: Actor, limit: int = 8) -> Sequence[AuditEvent]:
    return db.scalars(
        select(AuditEvent)
        .where(AuditEvent.user_id == actor.user.id, ~AuditEvent.action.startswith("login."))
        .order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc())
        .limit(limit)
    ).all()


def analytics(db: Session, actor: Actor, days: int) -> AnalyticsOut:
    today = datetime.now(UTC).date()
    first_day = today - timedelta(days=days - 1)
    since = datetime.combine(first_day, datetime.min.time(), tzinfo=UTC)
    filters = (
        Project.owner_id == actor.user.id,
        Deployment.finished_at >= since,
        Deployment.status.in_([DeploymentStatus.READY, DeploymentStatus.FAILED]),
    )

    succeeded, failed, median = db.execute(
        select(_SUCCEEDED, _FAILED, _MEDIAN)
        .select_from(Deployment)
        .join(Deployment.project)
        .where(*filters)
    ).one()

    day = cast(func.timezone("UTC", Deployment.finished_at), Date)
    by_day = {
        row[0]: (row[1], row[2])
        for row in db.execute(
            select(day, _SUCCEEDED, _FAILED).join(Deployment.project).where(*filters).group_by(day)
        )
    }
    daily = []
    for index in range(days):
        current = first_day + timedelta(days=index)
        good, bad = by_day.get(current, (0, 0))
        daily.append(DailyBuilds(day=current, succeeded=good, failed=bad))

    rows = db.execute(
        select(Project, _SUCCEEDED, _FAILED, _MEDIAN)
        .join(Deployment, Deployment.project_id == Project.id)
        .where(*filters)
        .group_by(Project.id)
        .order_by(func.count().desc(), Project.name)
    )
    finished = succeeded + failed
    return AnalyticsOut(
        days=days,
        succeeded=succeeded,
        failed=failed,
        success_rate=succeeded / finished if finished else None,
        median_seconds=median,
        daily=daily,
        projects=[
            ProjectBuilds(
                project=ProjectRef.model_validate(project),
                succeeded=good,
                failed=bad,
                median_seconds=seconds,
            )
            for project, good, bad, seconds in rows
        ],
    )
