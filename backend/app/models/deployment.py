from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    false,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, CreatedMixin, IdMixin, TimestampMixin, enum_column
from app.models.enums import (
    ACTIVE_STATUSES,
    ArtifactKind,
    BuildStep,
    DeploymentStatus,
    DeploymentTrigger,
    Environment,
    LogStream,
    ReleaseStatus,
)

if TYPE_CHECKING:
    from app.models.project import Project


class Deployment(IdMixin, TimestampMixin, Base):
    """A build request. The table is also the job queue that build workers read."""

    __tablename__ = "deployments"
    __table_args__ = (
        UniqueConstraint("project_id", "number"),
        # Only a built, unpacked, published production deployment can serve the project.
        CheckConstraint(
            "NOT is_live OR (status = 'ready' AND release_status IS NOT NULL "
            "AND release_status = 'available' AND is_published AND environment = 'production')",
            name="live_requires_release",
        ),
        CheckConstraint(
            "NOT is_published OR (release_status IS NOT NULL AND release_status = 'available')",
            name="published_requires_release",
        ),
        CheckConstraint(
            "release_status IS NULL OR status = 'ready'", name="release_requires_success"
        ),
        CheckConstraint(
            "finished_at IS NULL OR started_at IS NULL OR finished_at >= started_at",
            name="finished_after_started",
        ),
        CheckConstraint("attempt >= 0", name="attempt_not_negative"),
        Index("ix_deployments_project_created", "project_id", text("created_at DESC")),
        Index("ix_deployments_status_created", "status", "created_at"),
        Index(
            "uq_deployments_one_live",
            "project_id",
            unique=True,
            postgresql_where=text("is_live"),
        ),
        Index(
            "uq_deployments_one_queued",
            "project_id",
            "environment",
            unique=True,
            postgresql_where=text("status = 'queued'"),
        ),
    )

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    number: Mapped[int]
    status: Mapped[DeploymentStatus] = mapped_column(enum_column(DeploymentStatus, "status"))
    environment: Mapped[Environment] = mapped_column(enum_column(Environment, "environment"))
    branch: Mapped[str] = mapped_column(String(200))
    commit_sha: Mapped[str | None] = mapped_column(String(64))
    commit_message: Mapped[str | None] = mapped_column(String(500))
    commit_author: Mapped[str | None] = mapped_column(String(200))
    error_message: Mapped[str | None] = mapped_column(String(1000))
    # The step a failed build stopped in, for failure statistics.
    failed_step: Mapped[BuildStep | None] = mapped_column(enum_column(BuildStep, "failed_step"))
    is_live: Mapped[bool] = mapped_column(server_default=false(), default=False)
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]

    # Queue bookkeeping. A worker owns the row while worker_id is set and heartbeat_at is fresh.
    attempt: Mapped[int] = mapped_column(server_default="0", default=0)
    worker_id: Mapped[str | None] = mapped_column(String(120))
    heartbeat_at: Mapped[datetime | None]
    cancel_requested_at: Mapped[datetime | None]
    # What the worker decided to run: framework, commands, folders, and where each came from.
    build_plan: Mapped[dict[str, Any] | None] = mapped_column(JSONB)

    # Hosting. A ready deployment is unpacked into the site store (release_status), served at
    # its own address while is_published, and at the project's addresses while is_live.
    trigger: Mapped[DeploymentTrigger] = mapped_column(
        enum_column(DeploymentTrigger, "trigger"), server_default=DeploymentTrigger.MANUAL.value
    )
    release_status: Mapped[ReleaseStatus | None] = mapped_column(
        enum_column(ReleaseStatus, "release_status")
    )
    release_error: Mapped[str | None] = mapped_column(String(500))
    is_published: Mapped[bool] = mapped_column(server_default=false(), default=False)
    published_at: Mapped[datetime | None]
    activated_at: Mapped[datetime | None]

    project: Mapped[Project] = relationship(back_populates="deployments")
    logs: Mapped[list[BuildLog]] = relationship(
        back_populates="deployment", cascade="all, delete-orphan", passive_deletes=True
    )
    artifacts: Mapped[list[DeploymentArtifact]] = relationship(
        back_populates="deployment", cascade="all, delete-orphan", passive_deletes=True
    )

    @property
    def duration_seconds(self) -> float | None:
        if self.started_at is None or self.finished_at is None:
            return None
        return (self.finished_at - self.started_at).total_seconds()

    @property
    def is_active(self) -> bool:
        return self.status in ACTIVE_STATUSES

    @property
    def cancel_requested(self) -> bool:
        return self.cancel_requested_at is not None


class BuildLog(CreatedMixin, Base):
    __tablename__ = "build_logs"
    # The unique constraint is also the index that log reads use.
    __table_args__ = (UniqueConstraint("deployment_id", "sequence"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    deployment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("deployments.id", ondelete="CASCADE")
    )
    sequence: Mapped[int]
    stream: Mapped[LogStream] = mapped_column(enum_column(LogStream, "stream"))
    step: Mapped[BuildStep | None] = mapped_column(enum_column(BuildStep, "step"))
    message: Mapped[str] = mapped_column(Text)

    deployment: Mapped[Deployment] = relationship(back_populates="logs")


class DeploymentArtifact(IdMixin, CreatedMixin, Base):
    __tablename__ = "deployment_artifacts"
    __table_args__ = (
        CheckConstraint("size_bytes >= 0", name="size_not_negative"),
        CheckConstraint("file_count >= 0", name="file_count_not_negative"),
    )

    deployment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("deployments.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[ArtifactKind] = mapped_column(enum_column(ArtifactKind, "kind"))
    # Relative to PWEB_ARTIFACTS_DIR, so the storage can move without rewriting rows.
    storage_path: Mapped[str] = mapped_column(String(500))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(String(64))
    file_count: Mapped[int] = mapped_column(server_default="0", default=0)
    # Uncompressed size of the files, which is what hosting will serve.
    content_bytes: Mapped[int] = mapped_column(BigInteger, server_default="0", default=0)

    deployment: Mapped[Deployment] = relationship(back_populates="artifacts")
