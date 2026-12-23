"""Signed-in browsers. A session cookie is a signed token that names a user_sessions row; the
token counts only while that row is open, so ending a session takes effect on the server."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, or_, select, update
from sqlalchemy.orm import Session, joinedload

from app.core.config import Settings
from app.core.errors import not_found
from app.core.security import SessionClaims, create_session_token
from app.models import User, UserSession
from app.services.audit import Actor, record

# last_seen_at is written at most this often, so reading pages does not write on every request.
SEEN_EVERY = timedelta(minutes=5)
# Ended sessions are listed for a while, then deleted.
KEEP_ENDED = timedelta(days=7)


def open_session(
    db: Session, user: User, settings: Settings, ip: str | None, user_agent: str | None
) -> str:
    """Start a session for this browser and return its cookie value. Commits."""
    now = datetime.now(UTC)
    row = UserSession(
        user_id=user.id,
        expires_at=now + timedelta(hours=settings.session_hours),
        last_seen_at=now,
        ip_address=ip,
        user_agent=(user_agent or "")[:300] or None,
    )
    db.add(row)
    db.flush()
    db.execute(
        delete(UserSession).where(
            UserSession.user_id == user.id,
            or_(
                UserSession.expires_at < now - KEEP_ENDED,
                UserSession.revoked_at < now - KEEP_ENDED,
            ),
        )
    )
    db.commit()
    return create_session_token(user.id, user.token_version, row.id, settings, row.expires_at)


def resolve(db: Session, claims: SessionClaims) -> User | None:
    """The user a valid token belongs to, or None when its session has ended."""
    row = db.scalar(
        select(UserSession)
        .options(joinedload(UserSession.user))
        .where(UserSession.id == claims.session_id, UserSession.user_id == claims.user_id)
    )
    now = datetime.now(UTC)
    if row is None or row.revoked_at is not None or row.expires_at <= now:
        return None
    user = row.user
    if not user.is_active or user.token_version != claims.token_version:
        return None
    if now - row.last_seen_at >= SEEN_EVERY:
        db.execute(update(UserSession).where(UserSession.id == row.id).values(last_seen_at=now))
        db.commit()
    return user


def end(db: Session, session_id: uuid.UUID) -> None:
    """End one session, whoever asks: used by logout, which needs no valid session."""
    db.execute(
        update(UserSession)
        .where(UserSession.id == session_id, UserSession.revoked_at.is_(None))
        .values(revoked_at=datetime.now(UTC))
    )
    db.commit()


def end_all(db: Session, user_id: uuid.UUID, *, keep: uuid.UUID | None = None) -> int:
    """End every open session of a user, except `keep`. Does not commit."""
    query = update(UserSession).where(
        UserSession.user_id == user_id, UserSession.revoked_at.is_(None)
    )
    if keep is not None:
        query = query.where(UserSession.id != keep)
    return db.execute(query.values(revoked_at=datetime.now(UTC))).rowcount or 0


def list_open(db: Session, user_id: uuid.UUID) -> Sequence[UserSession]:
    now = datetime.now(UTC)
    return db.scalars(
        select(UserSession)
        .where(
            UserSession.user_id == user_id,
            UserSession.revoked_at.is_(None),
            UserSession.expires_at > now,
        )
        .order_by(UserSession.last_seen_at.desc())
    ).all()


def revoke(db: Session, actor: Actor, session_id: uuid.UUID) -> None:
    row = db.get(UserSession, session_id)
    if row is None or row.user_id != actor.user.id or row.revoked_at is not None:
        raise not_found("Session")
    row.revoked_at = datetime.now(UTC)
    record(db, "account.session_ended", "Signed out a session", actor=actor)
    db.commit()


def purge(db: Session) -> int:
    """Delete sessions that ended over a week ago. Run by the worker's housekeeping."""
    cutoff = datetime.now(UTC) - KEEP_ENDED
    result = db.execute(
        delete(UserSession).where(
            or_(UserSession.expires_at < cutoff, UserSession.revoked_at < cutoff)
        )
    )
    db.commit()
    return result.rowcount or 0
