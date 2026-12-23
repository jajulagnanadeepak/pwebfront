from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import BigInteger, ForeignKey, Index, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, CreatedMixin


class HostingAgent(Base):
    """A hosting agent process, which serves what the database says should be served."""

    __tablename__ = "hosting_agents"

    id: Mapped[str] = mapped_column(String(120), primary_key=True)
    hostname: Mapped[str] = mapped_column(String(255))
    version: Mapped[str] = mapped_column(String(40))
    last_seen_at: Mapped[datetime]
    # What it served after its last reconcile, for the administrator's status page.
    routes: Mapped[int] = mapped_column(server_default="0", default=0)
    releases: Mapped[int] = mapped_column(server_default="0", default=0)
    last_error: Mapped[str | None] = mapped_column(String(500))


class WebhookDelivery(CreatedMixin, Base):
    """One webhook delivery as it applied to one project. Rows make replays and duplicates
    detectable: GitHub signs the body, so the same body twice is the same event."""

    __tablename__ = "webhook_deliveries"
    __table_args__ = (
        UniqueConstraint("delivery_id", "project_id"),
        UniqueConstraint("payload_sha256", "project_id"),
        Index("ix_webhook_deliveries_project_created", "project_id", "created_at"),
        Index("ix_webhook_deliveries_deployment_id", "deployment_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    delivery_id: Mapped[str] = mapped_column(String(80))
    payload_sha256: Mapped[str] = mapped_column(String(64))
    source: Mapped[str] = mapped_column(String(16))  # "app" or "project"
    event: Mapped[str] = mapped_column(String(40))
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE")
    )
    deployment_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("deployments.id", ondelete="SET NULL")
    )
    branch: Mapped[str | None] = mapped_column(String(200))
    commit_sha: Mapped[str | None] = mapped_column(String(64))
    # queued, coalesced, duplicate, ignored
    outcome: Mapped[str] = mapped_column(String(20))
    message: Mapped[str] = mapped_column(String(300))
