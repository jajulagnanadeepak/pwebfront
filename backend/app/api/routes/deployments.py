from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections.abc import AsyncIterator
from typing import Annotated, Literal

from fastapi import APIRouter, Header, Query, Request
from fastapi.responses import FileResponse, PlainTextResponse, StreamingResponse
from starlette.concurrency import run_in_threadpool

from app.api.deps import AppSettings, Box, CurrentActor, Db, GitHub, authenticate, user_limit
from app.core.errors import ApiError, not_found
from app.db.session import get_sessionmaker
from app.models.enums import ArtifactKind, DeploymentStatus, Environment
from app.schemas.api import (
    ActivityOut,
    AnalyticsOut,
    DashboardOut,
    DeploymentDetail,
    DeploymentOut,
    DeploymentPage,
    DeploymentRequest,
    LogLine,
    LogPage,
)
from app.services import artifacts, deployments, hosting, insights, projects, ratelimit

router = APIRouter()

# Live log stream timing. A stream ends by itself once the deployment has finished.
STREAM_POLL_ACTIVE = 0.5
STREAM_POLL_IDLE = 2.0
STREAM_HEARTBEAT = 15.0
STREAM_MAX_SECONDS = 3 * 3600


def detail(db: Db, deployment, settings) -> DeploymentDetail:
    base = hosting.deployment_out(deployment, settings)
    return DeploymentDetail(
        **base.model_dump(),
        artifacts=deployment.artifacts,
        log_line_count=deployments.count_logs(db, deployment),
        build_plan=deployment.build_plan,
    )


@router.post(
    "/deployments",
    status_code=201,
    tags=["Deployments"],
    dependencies=[user_limit(ratelimit.DEPLOY)],
)
def create_deployment(
    data: DeploymentRequest,
    db: Db,
    actor: CurrentActor,
    github: GitHub,
    box: Box,
    settings: AppSettings,
) -> DeploymentOut:
    """Queue a build of a project. A build worker picks it up within seconds."""
    project = projects.get_project(db, actor, data.project)
    deployment = deployments.queue_deployment(db, actor, project, data, github, box)
    return hosting.deployment_out(deployment, settings)


@router.get("/deployments", tags=["Deployments"])
def list_deployments(
    db: Db,
    actor: CurrentActor,
    settings: AppSettings,
    project: str | None = None,
    status: DeploymentStatus | None = None,
    environment: Environment | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
) -> DeploymentPage:
    items, total = deployments.list_deployments(
        db,
        actor,
        project_slug=project,
        status=status,
        environment=environment,
        limit=limit,
        offset=offset,
    )
    return DeploymentPage(items=[hosting.deployment_out(d, settings) for d in items], total=total)


@router.get("/deployments/{deployment_id}", tags=["Deployments"])
def read_deployment(
    deployment_id: uuid.UUID, db: Db, actor: CurrentActor, settings: AppSettings
) -> DeploymentDetail:
    return detail(db, deployments.get_deployment(db, actor, deployment_id), settings)


@router.post(
    "/deployments/{deployment_id}/cancel",
    tags=["Deployments"],
    dependencies=[user_limit(ratelimit.WRITE)],
)
def cancel_deployment(
    deployment_id: uuid.UUID, db: Db, actor: CurrentActor, settings: AppSettings
) -> DeploymentOut:
    """Cancel a queued deployment, or stop a running build. A running build stops within
    seconds; until then the response shows `cancel_requested`."""
    deployment = deployments.get_deployment(db, actor, deployment_id)
    cancelled = deployments.cancel_deployment(db, actor, deployment)
    return hosting.deployment_out(cancelled, settings)


@router.get("/deployments/{deployment_id}/artifact", tags=["Deployments"])
def download_artifact(
    deployment_id: uuid.UUID, db: Db, actor: CurrentActor, settings: AppSettings
) -> FileResponse:
    """The built files as a .tar.gz, checked against the recorded SHA-256 first."""
    deployment = deployments.get_deployment(db, actor, deployment_id)
    bundle = next((a for a in deployment.artifacts if a.kind == ArtifactKind.STATIC_BUNDLE), None)
    if bundle is None:
        raise not_found("Artifact")
    try:
        artifacts.open_verified(settings, bundle).close()
    except artifacts.ArtifactMissing as exc:
        message = "The artifact's files are no longer stored."
        raise ApiError(410, "artifact_missing", message) from exc
    except artifacts.ArtifactCorrupt as exc:
        raise ApiError(
            500, "artifact_corrupt", "The stored artifact does not match its checksum."
        ) from exc
    filename = f"{deployment.project.slug}-{deployment.number}.tar.gz"
    return FileResponse(
        artifacts.resolve(settings, bundle.storage_path),
        media_type="application/gzip",
        filename=filename,
        headers={"X-Checksum-SHA256": bundle.sha256},
    )


@router.get("/deployments/{deployment_id}/logs", tags=["Build logs"])
def read_logs(
    deployment_id: uuid.UUID,
    db: Db,
    actor: CurrentActor,
    after: Annotated[int, Query(ge=-1, le=2_147_483_647)] = -1,
    limit: Annotated[int, Query(ge=1, le=1000)] = 500,
) -> LogPage:
    deployment = deployments.get_deployment(db, actor, deployment_id)
    lines, more = deployments.read_logs(db, deployment.id, after, limit)
    return LogPage(
        lines=[LogLine.model_validate(line) for line in lines],
        next_after=lines[-1].sequence if more else None,
        status=deployment.status,
    )


@router.get("/deployments/{deployment_id}/logs.txt", tags=["Build logs"])
def download_logs(deployment_id: uuid.UUID, db: Db, actor: CurrentActor) -> PlainTextResponse:
    deployment = deployments.get_deployment(db, actor, deployment_id)
    filename = f"{deployment.project.slug}-{deployment.number}.log"
    return PlainTextResponse(
        "".join(deployments.iter_log_text(db, deployment)),
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _event(name: str, data: object, event_id: int | None = None) -> str:
    head = f"id: {event_id}\n" if event_id is not None else ""
    return f"{head}event: {name}\ndata: {json.dumps(data, default=str)}\n\n"


def _snapshot(owner_id: uuid.UUID, deployment_id: uuid.UUID, after: int):
    # A short session per poll: a long stream never holds a database connection idle.
    with get_sessionmaker()() as db:
        return deployments.stream_snapshot(db, owner_id, deployment_id, after)


async def _events(owner_id: uuid.UUID, deployment_id: uuid.UUID, after: int) -> AsyncIterator[str]:
    yield "retry: 3000\n\n"
    last_status: tuple | None = None
    last_beat = started = time.monotonic()
    while time.monotonic() - started < STREAM_MAX_SECONDS:
        snapshot = await run_in_threadpool(_snapshot, owner_id, deployment_id, after)
        if snapshot is None:
            yield _event("end", {"reason": "gone"})
            return
        for line in snapshot.lines:
            after = line.sequence
            yield _event("log", LogLine.model_validate(line).model_dump(mode="json"), after)
        state = (snapshot.status, snapshot.cancel_requested, snapshot.error_message)
        if state != last_status:
            last_status = state
            yield _event(
                "status",
                {
                    "status": snapshot.status.value,
                    "cancel_requested": snapshot.cancel_requested,
                    "error_message": snapshot.error_message,
                    "duration_seconds": snapshot.duration_seconds,
                },
            )
        if snapshot.more:
            continue  # Send the backlog without waiting.
        if snapshot.finished:
            yield _event("end", {"reason": "finished", "status": snapshot.status.value})
            return
        now = time.monotonic()
        if now - last_beat >= STREAM_HEARTBEAT:
            last_beat = now
            yield ": keep-alive\n\n"
        queued = snapshot.status == DeploymentStatus.QUEUED
        await asyncio.sleep(STREAM_POLL_IDLE if queued else STREAM_POLL_ACTIVE)


@router.get("/deployments/{deployment_id}/logs/stream", tags=["Build logs"])
async def stream_logs(
    deployment_id: uuid.UUID,
    request: Request,
    settings: AppSettings,
    after: Annotated[int, Query(ge=-1, le=2_147_483_647)] = -1,
    last_event_id: Annotated[str | None, Header()] = None,
) -> StreamingResponse:
    """Server-Sent Events: `log` for each line (its id is the sequence), `status` when the
    status changes, and `end` when the deployment has finished and every line was sent.
    Reconnecting browsers resume after Last-Event-ID."""
    # No database session is injected here: a stream can last minutes, and each poll opens
    # and closes its own.

    def check() -> uuid.UUID:
        with get_sessionmaker()() as db:
            user = authenticate(request, db, settings)
            if deployments.stream_snapshot(db, user.id, deployment_id, -1, 0) is None:
                raise not_found("Deployment")
            return user.id

    owner_id = await run_in_threadpool(check)
    if last_event_id and last_event_id.isdigit():
        after = max(after, int(last_event_id))
    return StreamingResponse(
        _events(owner_id, deployment_id, after),
        media_type="text/event-stream",
        # no-transform stops proxies from compressing the stream, which would buffer it
        # until the build ends (Next.js does this otherwise). X-Accel-Buffering is for Nginx.
        headers={"Cache-Control": "no-store, no-transform", "X-Accel-Buffering": "no"},
    )


@router.get("/dashboard", tags=["Insights"])
def read_dashboard(db: Db, actor: CurrentActor, settings: AppSettings) -> DashboardOut:
    recent, _ = deployments.list_deployments(db, actor, limit=8)
    return DashboardOut(
        stats=insights.dashboard_stats(db, actor),
        recent_deployments=[hosting.deployment_out(d, settings) for d in recent],
        activity=[ActivityOut.model_validate(e) for e in insights.recent_activity(db, actor)],
    )


@router.get("/analytics", tags=["Insights"])
def read_analytics(
    db: Db, actor: CurrentActor, days: Literal["7", "30", "90"] = "30"
) -> AnalyticsOut:
    return insights.analytics(db, actor, int(days))
