"""Fixed-window rate limits, counted in PostgreSQL so every API process shares one count.

Each counted request runs one upsert in its own short transaction, committed at once, so a
request that fails afterwards (a wrong password, say) still counts.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, text
from sqlalchemy.orm import Session

from app.core import metrics
from app.core.config import Settings
from app.core.errors import ApiError
from app.db.session import get_engine
from app.models import RateLimitWindow


@dataclass(frozen=True)
class Limit:
    name: str
    count: int
    seconds: int
    message: str = "Too many requests."


# Per client address. Signing in and signing up run Argon2, which is deliberately slow, so they
# are the cheapest way to tie up the server; the per-email lockout in accounts.py stops
# guessing one account's password, this stops guessing many.
AUTH = Limit("auth", 60, 300, "Too many sign-in attempts from this address.")
# Per user.
SENSITIVE = Limit("sensitive", 10, 900, "Too many attempts.")
DEPLOY = Limit("deploy", 30, 600, "Too many deployments requested.")
HOSTING = Limit("hosting", 120, 600, "Too many hosting changes.")
GITHUB = Limit("github", 120, 60, "Too many requests to GitHub.")
WRITE = Limit("write", 300, 600, "Too many changes.")
# Per project (repository webhooks) and per address (the App webhook).
WEBHOOK = Limit("webhook", 60, 60, "Too many webhook deliveries.")

_UPSERT = text(
    "INSERT INTO rate_limits (key, window_start, window_end, count) "
    "VALUES (:key, :start, :end, 1) "
    "ON CONFLICT (key, window_start) DO UPDATE SET count = rate_limits.count + 1 "
    "RETURNING count"
)


def window(limit: Limit, now: datetime) -> tuple[datetime, datetime]:
    epoch = int(now.timestamp())
    start = epoch - epoch % limit.seconds
    return (
        datetime.fromtimestamp(start, UTC),
        datetime.fromtimestamp(start + limit.seconds, UTC),
    )


def hit(settings: Settings, limit: Limit, subject: str | None) -> None:
    """Count one request by `subject` (an address or a user id); 429 once over the limit."""
    if not settings.rate_limit_enabled or not subject:
        return
    now = datetime.now(UTC)
    start, end = window(limit, now)
    key = f"{limit.name}:{subject}"[:200]
    with get_engine().begin() as connection:
        count = connection.execute(_UPSERT, {"key": key, "start": start, "end": end}).scalar_one()
    if count > limit.count:
        metrics.RATE_LIMITED.inc((("limit", limit.name),))
        wait = max(1, int((end - now).total_seconds()) + 1)
        raise ApiError(
            429,
            "rate_limited",
            f"{limit.message} Try again in {_wait_text(wait)}.",
            headers={"Retry-After": str(wait)},
        )


def _wait_text(seconds: int) -> str:
    if seconds < 60:
        return f"{seconds} second{'s' if seconds != 1 else ''}"
    minutes = -(-seconds // 60)
    return f"{minutes} minute{'s' if minutes != 1 else ''}"


def purge(db: Session) -> int:
    """Delete windows that ended over an hour ago. Run by the worker's housekeeping."""
    cutoff = datetime.now(UTC) - timedelta(hours=1)
    result = db.execute(delete(RateLimitWindow).where(RateLimitWindow.window_end < cutoff))
    db.commit()
    return result.rowcount or 0
