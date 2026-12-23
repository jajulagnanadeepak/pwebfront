from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from app.models import AuditEvent, Project, User


@dataclass(frozen=True)
class Actor:
    """The signed-in user plus the address the request came from."""

    user: User
    ip_address: str | None = None
    # The session the request came with, when it came from a signed-in browser.
    session_id: uuid.UUID | None = None


def record(
    db: Session,
    action: str,
    summary: str,
    *,
    actor: Actor | None = None,
    project: Project | None = None,
    ip_address: str | None = None,
    **details: Any,
) -> None:
    """Add an audit event to the caller's transaction. Never pass secret values."""
    db.add(
        AuditEvent(
            action=action,
            summary=summary[:300],
            user_id=actor.user.id if actor else None,
            project_id=project.id if project else None,
            ip_address=actor.ip_address if actor else ip_address,
            details=details,
        )
    )
