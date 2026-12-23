from __future__ import annotations

import uuid

from fastapi import APIRouter, Response
from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError

from app.api.deps import AdminActor, AppSettings, Box, Db
from app.models import BuildWorker, Deployment, HostingAgent
from app.models.enums import ACTIVE_STATUSES, DeploymentStatus
from app.schemas.api import (
    AdminUserOut,
    AdminUserUpdate,
    BuildLimits,
    HostingAgentOut,
    PlatformInfo,
    PlatformStatus,
    UserOut,
    WorkerOut,
)
from app.services import accounts, hosting, variables
from app.services.deployments import engine_available
from app.services.frameworks import FRAMEWORK_PRESETS

router = APIRouter()


@router.get("/health/live", tags=["Health"])
def live() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/health/ready", tags=["Health"])
def ready(db: Db, response: Response) -> dict[str, str]:
    """Ready means the database answers and its migrations have run."""
    try:
        db.execute(text("SELECT version_num FROM alembic_version")).one()
    except SQLAlchemyError:
        response.status_code = 503
        return {"status": "unavailable", "database": "unreachable or not migrated"}
    return {"status": "ok", "database": "ok"}


@router.get("/platform/info", tags=["Platform"])
def read_info(db: Db, settings: AppSettings) -> PlatformInfo:
    """Public facts that the website needs before anyone logs in."""
    return PlatformInfo(
        version=settings.version,
        registration_open=settings.allow_registration,
        needs_first_account=not accounts.has_users(db),
        build_engine_available=engine_available(db),
        github_configured=settings.github_configured,
        sites_domain=settings.sites_domain,
        hosting_available=hosting.agent_available(db),
        frameworks=FRAMEWORK_PRESETS,
    )


@router.get("/admin/status", tags=["Administration"])
def read_status(db: Db, _: AdminActor, settings: AppSettings, box: Box) -> PlatformStatus:
    def count(*where) -> int:
        return db.scalar(select(func.count(Deployment.id)).where(*where)) or 0

    workers = db.scalars(select(BuildWorker).order_by(BuildWorker.last_seen_at.desc()).limit(20))
    agents = db.scalars(select(HostingAgent).order_by(HostingAgent.last_seen_at.desc()).limit(20))
    return PlatformStatus(
        environment=settings.environment,
        database_version=db.scalar(text("SHOW server_version")) or "unknown",
        schema_revision=db.scalar(text("SELECT version_num FROM alembic_version")),
        session_hours=settings.session_hours,
        cookie_secure=settings.cookie_secure,
        registration_open=settings.allow_registration,
        allowed_origins=settings.allowed_origins,
        sites_domain=settings.sites_domain,
        encryption_key_id=box.primary_id,
        variables_on_old_keys=variables.count_on_old_keys(db, box),
        github_configured=settings.github_configured,
        workers=[WorkerOut.model_validate(w) for w in workers],
        hosting_agents=[HostingAgentOut.model_validate(a) for a in agents],
        live_sites=count(Deployment.is_live.is_(True)),
        queued_deployments=count(Deployment.status == DeploymentStatus.QUEUED),
        active_builds=count(Deployment.status.in_(ACTIVE_STATUSES)),
        build_limits=BuildLimits(
            memory_mb=settings.build_memory_mb,
            cpus=settings.build_cpus,
            pids=settings.build_pids,
            disk_mb=settings.build_disk_mb,
            timeout_seconds=settings.build_timeout_seconds,
            network_during_build=settings.build_network_during_build,
            max_output_mb=settings.build_max_output_mb,
        ),
    )


@router.get("/admin/users", tags=["Administration"])
def list_users(db: Db, _: AdminActor) -> list[AdminUserOut]:
    return [
        AdminUserOut(**UserOut.model_validate(user).model_dump(), project_count=count)
        for user, count in accounts.list_users(db)
    ]


@router.patch("/admin/users/{user_id}", tags=["Administration"])
def update_user(user_id: uuid.UUID, data: AdminUserUpdate, db: Db, actor: AdminActor) -> UserOut:
    return UserOut.model_validate(accounts.set_user_active(db, actor, user_id, data.is_active))
