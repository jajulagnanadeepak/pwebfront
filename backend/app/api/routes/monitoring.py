from __future__ import annotations

import hmac
import threading
import time
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request, Response
from fastapi.responses import PlainTextResponse
from sqlalchemy import String, cast, func, or_, select
from sqlalchemy.orm import joinedload

from app.api.deps import AdminActor, AppSettings, Db, read_session
from app.core.errors import ApiError
from app.models import AuditEvent, User
from app.models.enums import UserRole
from app.schemas.api import AuditOut, AuditPage, HealthCheck, HealthOut, MonitoringOut
from app.services import monitoring

router = APIRouter()

# Every open dashboard polls /api/health; one answer serves them all for a few seconds.
HEALTH_CACHE_SECONDS = 10.0
_health_cache: dict[str, tuple[float, HealthOut]] = {}
_health_lock = threading.Lock()


def cached_health(db, settings) -> HealthOut:
    now = time.monotonic()
    with _health_lock:
        hit = _health_cache.get("health")
        if hit is not None and now - hit[0] < HEALTH_CACHE_SECONDS:
            return hit[1]
    result = monitoring.health(db, settings)
    with _health_lock:
        _health_cache["health"] = (time.monotonic(), result)
    return result


WINDOWS = {"24h": 24, "7d": 24 * 7, "30d": 24 * 30}


@router.get("/health", tags=["Health"])
def platform_health(db: Db, settings: AppSettings, response: Response) -> HealthOut:
    """The whole platform: database, migrations, build worker, hosting agent, queue,
    containers, gateway and site server. Answers 503 only when the API cannot work at all
    (database or schema); a missing worker or agent is `degraded`. Anyone may ask, so the
    answer names each check and its status, without details. Answers are reused for up to 10
    seconds; the administrators' monitoring page always checks afresh."""
    result = cached_health(db, settings)
    if result.status == "down":
        response.status_code = 503
    return result.model_copy(
        update={
            "checks": [
                HealthCheck(name=c.name, status=c.status, latency_ms=c.latency_ms)
                for c in result.checks
            ]
        }
    )


@router.get(
    "/metrics",
    tags=["Health"],
    response_class=PlainTextResponse,
    responses={200: {"content": {"text/plain": {}}}},
)
def prometheus_metrics(request: Request, db: Db, settings: AppSettings) -> PlainTextResponse:
    """Prometheus text format. Send `Authorization: Bearer <PWEB_METRICS_TOKEN>`, or call it
    signed in as an administrator."""
    token = settings.metrics_token.get_secret_value()
    header = request.headers.get("authorization", "")
    allowed = bool(token) and hmac.compare_digest(header.encode(), f"Bearer {token}".encode())
    if not allowed:
        user, _ = read_session(request, db, settings)
        if user.role != UserRole.ADMIN:
            raise ApiError(403, "forbidden", "Only administrators can read metrics.")
    return PlainTextResponse(
        monitoring.prometheus(db, settings), media_type="text/plain; version=0.0.4"
    )


@router.get("/admin/monitoring", tags=["Administration"])
def read_monitoring(
    db: Db, _: AdminActor, settings: AppSettings, window: Literal["24h", "7d", "30d"] = "24h"
) -> MonitoringOut:
    """Health with details, build metrics for the window, storage, the Docker host's
    containers and their resource use, and the busiest API routes."""
    return monitoring.monitoring(db, settings, WINDOWS[window])


@router.get("/admin/audit", tags=["Administration"])
def list_audit_events(
    db: Db,
    _: AdminActor,
    action: Annotated[
        str | None,
        Query(
            max_length=64,
            description="An action or its prefix, such as `login.` or `hosting.activated`.",
        ),
    ] = None,
    search: Annotated[
        str | None,
        Query(
            max_length=100, description="Text in the summary, the person's email or the address."
        ),
    ] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
) -> AuditPage:
    """Every audit event on the platform, newest first."""
    filters = []
    if action:
        filters.append(AuditEvent.action.startswith(action.strip(), autoescape=True))
    if search and search.strip():
        needle = f"%{search.strip().lower()}%"
        filters.append(
            or_(
                func.lower(AuditEvent.summary).like(needle),
                func.lower(User.email).like(needle),
                cast(AuditEvent.ip_address, String).like(needle),
            )
        )
    base = select(AuditEvent).outerjoin(AuditEvent.user).where(*filters)
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    events = db.scalars(
        base.options(joinedload(AuditEvent.user), joinedload(AuditEvent.project))
        .order_by(AuditEvent.id.desc())
        .limit(limit)
        .offset(offset)
    ).unique()
    return AuditPage(
        items=[
            AuditOut(
                id=event.id,
                action=event.action,
                summary=event.summary,
                created_at=event.created_at,
                user_email=event.user.email if event.user else None,
                project_name=event.project.name if event.project else None,
                ip_address=event.ip_address,
            )
            for event in events
        ],
        total=total,
    )
