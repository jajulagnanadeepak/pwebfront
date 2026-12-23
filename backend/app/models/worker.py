from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, CreatedMixin


class BuildWorker(CreatedMixin, Base):
    """One row per running worker process, refreshed while it runs.

    The API reads it to say honestly whether builds can run right now.
    """

    __tablename__ = "build_workers"

    id: Mapped[str] = mapped_column(String(120), primary_key=True)
    hostname: Mapped[str] = mapped_column(String(255))
    version: Mapped[str] = mapped_column(String(32))
    concurrency: Mapped[int]
    running: Mapped[int] = mapped_column(server_default="0", default=0)
    last_seen_at: Mapped[datetime] = mapped_column(index=True)
    # What the worker sees of its Docker host, refreshed every half minute: the engine, the
    # platform's own containers (state, health, CPU, memory) and running build containers.
    # The worker is the only service with the Docker socket, so it reports for the API.
    host_report: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    host_report_at: Mapped[datetime | None]
