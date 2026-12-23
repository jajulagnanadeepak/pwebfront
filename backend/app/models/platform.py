from __future__ import annotations

from datetime import datetime

from sqlalchemy import Index, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class RateLimitWindow(Base):
    """Requests counted per key (an action and who did it) in fixed windows.

    Kept in PostgreSQL so every API process shares one count and a restart does not reset it.
    The table is UNLOGGED: losing the counts in a database crash only lifts the limits early.
    """

    __tablename__ = "rate_limits"
    __table_args__ = (
        Index("ix_rate_limits_window_end", "window_end"),
        {"prefixes": ["UNLOGGED"]},
    )

    key: Mapped[str] = mapped_column(String(200), primary_key=True)
    window_start: Mapped[datetime] = mapped_column(primary_key=True)
    window_end: Mapped[datetime]
    count: Mapped[int] = mapped_column(server_default="0", default=0)
