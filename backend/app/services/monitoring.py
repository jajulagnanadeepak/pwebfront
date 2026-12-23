"""Platform health, build metrics and resource figures, for /api/health, the monitoring page
and /api/metrics. Everything is read from the database (the same answer from any API process)
except request counters, which belong to the process that answers."""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from pathlib import Path

import httpx2 as httpx
from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, joinedload

from app.core import metrics
from app.core.config import Settings
from app.models import (
    BuildWorker,
    Deployment,
    DeploymentArtifact,
    HostingAgent,
    UserSession,
)
from app.models.enums import (
    ACTIVE_STATUSES,
    DeploymentStatus,
    ReleaseStatus,
)
from app.schemas.api import (
    BuildMetrics,
    BuildPeriod,
    ContainerOut,
    FailureOut,
    HealthCheck,
    HealthOut,
    HostingAgentOut,
    HostOut,
    MonitoringOut,
    ProjectRef,
    RouteStats,
    StepFailures,
    StorageOut,
    WorkerOut,
)

# A worker or agent that has not reported for this long counts as gone.
STALE = timedelta(seconds=60)
# A host report older than this is shown as stale.
REPORT_STALE = timedelta(minutes=3)
# Queued builds older than this, with a worker running, mean the queue is stuck or full.
BACKLOG = timedelta(minutes=10)
HTTP_TIMEOUT = 2.0

_FINISHED = (DeploymentStatus.READY, DeploymentStatus.FAILED, DeploymentStatus.CANCELLED)
_BUILD_SECONDS = func.extract("epoch", Deployment.finished_at - Deployment.started_at)
_WAIT_SECONDS = func.extract("epoch", Deployment.started_at - Deployment.created_at)


@lru_cache
def head_revision() -> str | None:
    """The newest migration this code knows about, read from the migrations folder."""
    try:
        from alembic.config import Config
        from alembic.script import ScriptDirectory

        root = Path(__file__).resolve().parents[2]
        config = Config(str(root / "alembic.ini"))
        config.set_main_option("script_location", str(root / "migrations"))
        return ScriptDirectory.from_config(config).get_current_head()
    except Exception:  # A missing migrations folder only skips this check.
        return None


def _timed(check: Callable[[], HealthCheck]) -> HealthCheck:
    started = time.perf_counter()
    result = check()
    if result.latency_ms is None:
        result.latency_ms = round((time.perf_counter() - started) * 1000, 1)
    return result


def _ago(moment: datetime, now: datetime) -> str:
    seconds = int((now - moment).total_seconds())
    if seconds < 90:
        return f"{seconds} seconds ago"
    if seconds < 5400:
        return f"{seconds // 60} minutes ago"
    return f"{seconds // 3600} hours ago"


def check_database(db: Session) -> HealthCheck:
    try:
        db.execute(text("SELECT 1"))
    except SQLAlchemyError:
        return HealthCheck(name="database", status="error", detail="PostgreSQL does not answer.")
    return HealthCheck(name="database", status="ok", detail="PostgreSQL answers.")


def check_migrations(db: Session) -> HealthCheck:
    try:
        current = db.scalar(text("SELECT version_num FROM alembic_version"))
    except SQLAlchemyError:
        db.rollback()
        return HealthCheck(name="migrations", status="error", detail="The schema is not set up.")
    head = head_revision()
    if head is not None and current != head:
        return HealthCheck(
            name="migrations",
            status="error",
            detail=f"The database is at revision {current}; this version needs {head}.",
        )
    return HealthCheck(name="migrations", status="ok", detail=f"Revision {current}.")


def check_workers(db: Session, now: datetime) -> HealthCheck:
    newest = db.scalar(select(func.max(BuildWorker.last_seen_at)))
    if newest is None or now - newest > STALE:
        seen = f" The last one reported {_ago(newest, now)}." if newest else ""
        return HealthCheck(
            name="build_worker",
            status="error",
            detail=f"No build worker is running, so deployments wait in the queue.{seen}",
        )
    alive = db.scalar(
        select(func.count()).select_from(BuildWorker).where(BuildWorker.last_seen_at >= now - STALE)
    )
    return HealthCheck(
        name="build_worker",
        status="ok",
        detail=f"{alive} running, last report {_ago(newest, now)}.",
    )


def check_hosting(db: Session, now: datetime) -> HealthCheck:
    agent = db.scalar(select(HostingAgent).order_by(HostingAgent.last_seen_at.desc()).limit(1))
    if agent is None or now - agent.last_seen_at > STALE:
        return HealthCheck(
            name="hosting_agent",
            status="error",
            detail="No hosting agent is running. Sites keep serving, but new builds do not go "
            "live and rollbacks wait.",
        )
    if agent.last_error:
        return HealthCheck(name="hosting_agent", status="warning", detail=agent.last_error[:300])
    return HealthCheck(
        name="hosting_agent",
        status="ok",
        detail=f"{agent.routes} addresses, {agent.releases} releases served.",
    )


def check_queue(db: Session, now: datetime) -> HealthCheck:
    oldest = db.scalar(
        select(func.min(Deployment.created_at)).where(Deployment.status == DeploymentStatus.QUEUED)
    )
    waiting = db.scalar(
        select(func.count(Deployment.id)).where(Deployment.status == DeploymentStatus.QUEUED)
    )
    if oldest is not None and now - oldest > BACKLOG:
        return HealthCheck(
            name="build_queue",
            status="warning",
            detail=f"{waiting} waiting; the oldest was requested {_ago(oldest, now)}.",
        )
    return HealthCheck(name="build_queue", status="ok", detail=f"{waiting or 0} waiting.")


def check_http(name: str, url: str, what: str) -> HealthCheck:
    try:
        response = httpx.get(url, timeout=HTTP_TIMEOUT, follow_redirects=False)
    except httpx.HTTPError:
        return HealthCheck(name=name, status="error", detail=f"{what} does not answer.")
    if response.status_code != 200:
        return HealthCheck(
            name=name, status="error", detail=f"{what} answered {response.status_code}."
        )
    return HealthCheck(name=name, status="ok", detail=f"{what} answers.")


def check_docker(db: Session, now: datetime) -> HealthCheck | None:
    worker = db.scalar(
        select(BuildWorker)
        .where(BuildWorker.host_report.is_not(None))
        .order_by(BuildWorker.host_report_at.desc())
        .limit(1)
    )
    if worker is None or worker.host_report_at is None:
        return None
    if now - worker.host_report_at > REPORT_STALE:
        return HealthCheck(
            name="containers",
            status="warning",
            detail=f"The last container report is from {_ago(worker.host_report_at, now)}.",
        )
    containers = (worker.host_report or {}).get("containers", [])
    bad = [
        item.get("service") or item.get("name")
        for item in containers
        if item.get("health") == "unhealthy"
        or (item.get("state") not in ("running", None) and item.get("service") != "migrate")
    ]
    if bad:
        return HealthCheck(
            name="containers",
            status="warning",
            detail=f"Not running or unhealthy: {', '.join(bad)}.",
        )
    return HealthCheck(
        name="containers",
        status="ok",
        detail=f"{len(containers)} platform containers reported."
        if containers
        else "Docker answers.",
    )


def health(db: Session, settings: Settings) -> HealthOut:
    now = datetime.now(UTC)
    database = _timed(lambda: check_database(db))
    checks = [database]
    if database.status == "ok":
        checks += [
            _timed(lambda: check_migrations(db)),
            _timed(lambda: check_workers(db, now)),
            _timed(lambda: check_hosting(db, now)),
            _timed(lambda: check_queue(db, now)),
        ]
        docker = check_docker(db, now)
        if docker is not None:
            checks.append(docker)
    if settings.gateway_health_url:
        checks.append(
            _timed(lambda: check_http("gateway", settings.gateway_health_url, "The gateway"))
        )
    if settings.sites_health_url:
        checks.append(
            _timed(lambda: check_http("sites", settings.sites_health_url, "The site server"))
        )
    critical = {"database", "migrations"}
    if any(c.status == "error" and c.name in critical for c in checks):
        overall = "down"
    elif any(c.status != "ok" for c in checks):
        overall = "degraded"
    else:
        overall = "ok"
    return HealthOut(status=overall, version=settings.version, checked_at=now, checks=checks)


# Builds


def _percentile(fraction: float, column):
    return func.percentile_cont(fraction).within_group(column)


def build_metrics(db: Session, hours: int) -> BuildMetrics:
    now = datetime.now(UTC)
    since = now - timedelta(hours=hours)
    finished = (Deployment.finished_at >= since, Deployment.status.in_(_FINISHED))
    counts = dict(
        db.execute(
            select(Deployment.status, func.count()).where(*finished).group_by(Deployment.status)
        ).all()
    )
    succeeded = counts.get(DeploymentStatus.READY, 0)
    failed = counts.get(DeploymentStatus.FAILED, 0)
    cancelled = counts.get(DeploymentStatus.CANCELLED, 0)
    built = (
        Deployment.finished_at >= since,
        Deployment.status.in_((DeploymentStatus.READY, DeploymentStatus.FAILED)),
        Deployment.started_at.is_not(None),
    )
    p50, p95, longest = db.execute(
        select(
            _percentile(0.5, _BUILD_SECONDS),
            _percentile(0.95, _BUILD_SECONDS),
            func.max(_BUILD_SECONDS),
        ).where(*built)
    ).one()
    wait50, wait95 = db.execute(
        select(_percentile(0.5, _WAIT_SECONDS), _percentile(0.95, _WAIT_SECONDS)).where(
            Deployment.started_at >= since
        )
    ).one()
    queued = db.scalar(
        select(func.count(Deployment.id)).where(Deployment.status == DeploymentStatus.QUEUED)
    )
    active = db.scalar(
        select(func.count(Deployment.id)).where(Deployment.status.in_(ACTIVE_STATUSES))
    )
    by_step = db.execute(
        select(Deployment.failed_step, func.count())
        .where(*finished, Deployment.status == DeploymentStatus.FAILED)
        .group_by(Deployment.failed_step)
        .order_by(func.count().desc())
    ).all()
    by_trigger = dict(
        db.execute(
            select(Deployment.trigger, func.count())
            .where(Deployment.created_at >= since)
            .group_by(Deployment.trigger)
        ).all()
    )

    # One bar per hour for a day, else one per day.
    hourly = hours <= 48
    unit = "hour" if hourly else "day"
    bucket = func.date_trunc(unit, func.timezone("UTC", Deployment.finished_at))
    rows = db.execute(
        select(bucket, Deployment.status, func.count())
        .where(*finished)
        .group_by(bucket, Deployment.status)
    ).all()
    step = timedelta(hours=1) if hourly else timedelta(days=1)
    first = since.replace(minute=0, second=0, microsecond=0)
    if not hourly:
        first = first.replace(hour=0)
    periods: dict[datetime, BuildPeriod] = {}
    cursor = first
    while cursor <= now:
        periods[cursor] = BuildPeriod(start=cursor, succeeded=0, failed=0, cancelled=0)
        cursor += step
    for start, status, count in rows:
        key = start.replace(tzinfo=UTC)
        period = periods.get(key)
        if period is None:
            continue
        if status == DeploymentStatus.READY:
            period.succeeded += count
        elif status == DeploymentStatus.FAILED:
            period.failed += count
        else:
            period.cancelled += count

    failures = db.scalars(
        select(Deployment)
        .options(joinedload(Deployment.project))
        .where(*finished, Deployment.status == DeploymentStatus.FAILED)
        .order_by(Deployment.finished_at.desc())
        .limit(10)
    ).all()
    total = succeeded + failed
    return BuildMetrics(
        window_hours=hours,
        finished=succeeded + failed + cancelled,
        succeeded=succeeded,
        failed=failed,
        cancelled=cancelled,
        success_rate=succeeded / total if total else None,
        queued=queued or 0,
        active=active or 0,
        duration_p50=p50,
        duration_p95=p95,
        duration_max=longest,
        queue_wait_p50=wait50,
        queue_wait_p95=wait95,
        failures_by_step=[StepFailures(step=step, count=count) for step, count in by_step],
        by_trigger={str(trigger.value): count for trigger, count in by_trigger.items()},
        series=list(periods.values()),
        recent_failures=[
            FailureOut(
                id=item.id,
                number=item.number,
                project=ProjectRef.model_validate(item.project),
                error_message=item.error_message,
                failed_step=item.failed_step,
                finished_at=item.finished_at,
            )
            for item in failures
        ],
    )


# Storage and host


def storage(db: Session) -> StorageOut:
    artifacts, artifact_bytes, content_bytes = db.execute(
        select(
            func.count(DeploymentArtifact.id),
            func.coalesce(func.sum(DeploymentArtifact.size_bytes), 0),
            func.coalesce(func.sum(DeploymentArtifact.content_bytes), 0),
        )
    ).one()
    releases, live = db.execute(
        select(
            func.count().filter(Deployment.release_status == ReleaseStatus.AVAILABLE),
            func.count().filter(Deployment.is_live),
        ).select_from(Deployment)
    ).one()
    database_bytes = db.scalar(text("SELECT pg_database_size(current_database())")) or 0
    # The planner's estimate: exact counts of a big log table are slow and not needed here.
    log_lines = db.scalar(
        text("SELECT GREATEST(reltuples, 0)::bigint FROM pg_class WHERE relname = 'build_logs'")
    )
    sessions = db.scalar(
        select(func.count(UserSession.id)).where(
            UserSession.revoked_at.is_(None), UserSession.expires_at > func.now()
        )
    )
    return StorageOut(
        artifacts=artifacts,
        artifact_bytes=artifact_bytes,
        content_bytes=content_bytes,
        releases_available=releases,
        live_sites=live,
        database_bytes=database_bytes,
        log_lines=log_lines or 0,
        open_sessions=sessions or 0,
    )


def host(db: Session) -> HostOut | None:
    worker = db.scalar(
        select(BuildWorker)
        .where(BuildWorker.host_report.is_not(None))
        .order_by(BuildWorker.host_report_at.desc())
        .limit(1)
    )
    if worker is None or worker.host_report is None or worker.host_report_at is None:
        return None
    report = worker.host_report
    return HostOut(
        worker_id=worker.id,
        reported_at=worker.host_report_at,
        compose_project=report.get("compose_project"),
        engine={k: v for k, v in (report.get("engine") or {}).items()},
        build_containers=int(report.get("build_containers") or 0),
        containers=[ContainerOut(**item) for item in report.get("containers", [])],
    )


def route_stats(limit: int = 12) -> list[RouteStats]:
    totals: dict[str, tuple[int, float]] = {}
    for labels, (count, seconds) in metrics.HTTP_DURATION.snapshot().items():
        route = dict(labels).get("route", "unmatched")
        known = totals.get(route, (0, 0.0))
        totals[route] = (known[0] + count, known[1] + seconds)
    ranked = sorted(totals.items(), key=lambda item: item[1][0], reverse=True)[:limit]
    return [
        RouteStats(route=route, requests=count, mean_ms=round(seconds / count * 1000, 1))
        for route, (count, seconds) in ranked
        if count
    ]


def monitoring(db: Session, settings: Settings, hours: int) -> MonitoringOut:
    now = datetime.now(UTC)
    workers = db.scalars(
        select(BuildWorker).order_by(BuildWorker.last_seen_at.desc()).limit(20)
    ).all()
    agents = db.scalars(
        select(HostingAgent).order_by(HostingAgent.last_seen_at.desc()).limit(20)
    ).all()
    return MonitoringOut(
        health=health(db, settings),
        builds=build_metrics(db, hours),
        storage=storage(db),
        host=host(db),
        workers=[WorkerOut.model_validate(w) for w in workers if now - w.last_seen_at < STALE * 5],
        hosting_agents=[
            HostingAgentOut.model_validate(a) for a in agents if now - a.last_seen_at < STALE * 5
        ],
        routes=route_stats(),
    )


# Prometheus


def prometheus(db: Session, settings: Settings) -> str:
    now = datetime.now(UTC)
    lines: list[str] = []
    lines += metrics.gauge(
        "pweb_up", "1 while the API answers.", [((("version", settings.version),), 1)]
    )
    score = {"ok": 1.0, "warning": 0.5, "error": 0.0}
    lines += metrics.gauge(
        "pweb_health_check",
        "Health checks: 1 ok, 0.5 warning, 0 error.",
        [((("check", item.name),), score[item.status]) for item in health(db, settings).checks],
    )
    by_status = db.execute(
        select(Deployment.status, func.count()).group_by(Deployment.status)
    ).all()
    lines += metrics.gauge(
        "pweb_deployments",
        "Deployments by status, all time.",
        [((("status", status.value),), count) for status, count in by_status],
    )
    by_step = db.execute(
        select(Deployment.failed_step, func.count())
        .where(Deployment.status == DeploymentStatus.FAILED)
        .group_by(Deployment.failed_step)
    ).all()
    lines += metrics.gauge(
        "pweb_build_failures",
        "Failed builds by the step they stopped in, all time.",
        [((("step", step.value if step else "unknown"),), count) for step, count in by_step],
    )
    day = build_metrics(db, 24)
    quantiles = [
        ((("quantile", "0.5"),), day.duration_p50),
        ((("quantile", "0.95"),), day.duration_p95),
    ]
    lines += metrics.gauge(
        "pweb_build_duration_seconds",
        "Build time of builds that finished in the last 24 hours.",
        [(labels, value) for labels, value in quantiles if value is not None],
    )
    waits = [
        ((("quantile", "0.5"),), day.queue_wait_p50),
        ((("quantile", "0.95"),), day.queue_wait_p95),
    ]
    lines += metrics.gauge(
        "pweb_queue_wait_seconds",
        "Time from request to build start, last 24 hours.",
        [(labels, value) for labels, value in waits if value is not None],
    )
    lines += metrics.gauge("pweb_queue_depth", "Deployments waiting.", [((), day.queued)])
    lines += metrics.gauge("pweb_active_builds", "Builds running now.", [((), day.active)])
    workers = db.scalar(
        select(func.count()).select_from(BuildWorker).where(BuildWorker.last_seen_at >= now - STALE)
    )
    agents = db.scalar(
        select(func.count())
        .select_from(HostingAgent)
        .where(HostingAgent.last_seen_at >= now - STALE)
    )
    lines += metrics.gauge("pweb_build_workers", "Build workers reporting.", [((), workers or 0)])
    lines += metrics.gauge("pweb_hosting_agents", "Hosting agents reporting.", [((), agents or 0)])
    store = storage(db)
    lines += metrics.gauge(
        "pweb_live_sites", "Projects with a live deployment.", [((), store.live_sites)]
    )
    lines += metrics.gauge(
        "pweb_artifact_bytes", "Stored build archives.", [((), store.artifact_bytes)]
    )
    lines += metrics.gauge(
        "pweb_database_bytes", "PostgreSQL database size.", [((), store.database_bytes)]
    )
    report = host(db)
    if report is not None:

        def labelled(item: ContainerOut) -> tuple[tuple[str, str], ...]:
            return (("service", item.service or item.name or "unknown"),)

        lines += metrics.gauge(
            "pweb_container_up",
            "1 while a platform container runs (and is healthy, if it has a health check).",
            [
                (labelled(c), 1 if c.state == "running" and c.health != "unhealthy" else 0)
                for c in report.containers
            ],
        )
        lines += metrics.gauge(
            "pweb_container_cpu_percent",
            "CPU use of platform containers, as docker stats reports it.",
            [(labelled(c), c.cpu_percent) for c in report.containers if c.cpu_percent is not None],
        )
        lines += metrics.gauge(
            "pweb_container_memory_bytes",
            "Memory use of platform containers.",
            [
                (labelled(c), c.memory_bytes)
                for c in report.containers
                if c.memory_bytes is not None
            ],
        )
        lines += metrics.gauge(
            "pweb_build_containers", "Build containers running.", [((), report.build_containers)]
        )
    for registry in (metrics.HTTP_REQUESTS, metrics.HTTP_DURATION, metrics.RATE_LIMITED):
        lines += list(registry.render())
    return "\n".join(line for line in lines if line) + "\n"
