from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import ApiError, conflict, not_found
from app.core.security import hash_password, verify_password
from app.models import AuditEvent, Project, User
from app.models.enums import UserRole
from app.schemas.api import SignUpRequest
from app.services import sessions
from app.services.audit import Actor, record

LOGIN_WINDOW = timedelta(minutes=15)
MAX_FAILED_LOGINS = 10
# Arbitrary constant that names the "admin membership" advisory lock.
_ADMIN_LOCK = 72_390_114


def _lock_admins(db: Session) -> None:
    """Serialise changes that depend on how many admins or users exist."""
    db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _ADMIN_LOCK})


def _email_hash(email: str) -> str:
    return hashlib.sha256(email.encode()).hexdigest()


def has_users(db: Session) -> bool:
    return db.scalar(select(select(User.id).exists())) or False


def register(db: Session, data: SignUpRequest, settings: Settings, ip: str | None) -> User:
    if not settings.allow_registration:
        raise ApiError(403, "registration_closed", "Sign-up is turned off on this platform.")
    _lock_admins(db)
    user = User(
        email=data.email.lower(),
        full_name=data.full_name,
        password_hash=hash_password(data.password),
        role=UserRole.MEMBER if has_users(db) else UserRole.ADMIN,
        last_login_at=datetime.now(UTC),
    )
    db.add(user)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise conflict(
            "email_taken", "An account with this email already exists.", "email"
        ) from exc
    record(db, "account.created", "Created the account", actor=Actor(user, ip))
    db.commit()
    db.refresh(user)
    return user


def authenticate(db: Session, email: str, password: str, ip: str | None) -> User:
    email = email.lower()
    email_hash = _email_hash(email)
    recent_failures = db.scalar(
        select(func.count())
        .select_from(AuditEvent)
        .where(
            AuditEvent.action == "login.failed",
            AuditEvent.created_at > datetime.now(UTC) - LOGIN_WINDOW,
            AuditEvent.details["email_hash"].astext == email_hash,
        )
    )
    if (recent_failures or 0) >= MAX_FAILED_LOGINS:
        raise ApiError(
            429, "too_many_attempts", "Too many failed attempts. Try again in 15 minutes."
        )

    user = db.scalar(select(User).where(User.email == email))
    if not verify_password(password, user.password_hash if user else None) or user is None:
        actor = Actor(user, ip) if user else None
        record(
            db, "login.failed", "Failed login", actor=actor, ip_address=ip, email_hash=email_hash
        )
        db.commit()
        raise ApiError(401, "invalid_credentials", "The email or password is incorrect.")
    if not user.is_active:
        raise ApiError(403, "account_disabled", "An administrator has disabled this account.")
    user.last_login_at = datetime.now(UTC)
    record(db, "login.succeeded", "Logged in", actor=Actor(user, ip))
    db.commit()
    return user


def update_profile(db: Session, actor: Actor, full_name: str) -> User:
    actor.user.full_name = full_name
    record(db, "account.updated", "Updated the profile", actor=actor)
    db.commit()
    db.refresh(actor.user)
    return actor.user


def _require_password(user: User, password: str, field: str) -> None:
    if not verify_password(password, user.password_hash):
        message = "This password is incorrect."
        raise ApiError(400, "wrong_password", message, {field: message})


def set_password(db: Session, user: User, new_password: str) -> None:
    user.password_hash = hash_password(new_password)
    user.token_version = User.token_version + 1


def change_password(db: Session, actor: Actor, current: str, new: str) -> User:
    _require_password(actor.user, current, "current_password")
    set_password(db, actor.user, new)
    record(db, "account.password_changed", "Changed the password", actor=actor)
    db.commit()
    db.refresh(actor.user)
    return actor.user


def _other_admin_exists(db: Session, user: User) -> bool:
    query = select(User.id).where(
        User.role == UserRole.ADMIN, User.is_active.is_(True), User.id != user.id
    )
    return db.scalar(select(query.exists())) or False


def delete_account(db: Session, actor: Actor, password: str) -> None:
    user = actor.user
    _require_password(user, password, "password")
    _lock_admins(db)
    others = db.scalar(select(select(User.id).where(User.id != user.id).exists()))
    if user.role == UserRole.ADMIN and others and not _other_admin_exists(db, user):
        raise conflict(
            "last_admin", "You are the only administrator, and other people have accounts here."
        )
    # The deleted user's own rows cascade, so the event is kept without a user reference.
    record(db, "account.deleted", "An account was deleted", ip_address=actor.ip_address)
    db.delete(user)
    db.commit()


def list_users(db: Session) -> list[tuple[User, int]]:
    project_count = (
        select(func.count()).where(Project.owner_id == User.id).correlate(User).scalar_subquery()
    )
    rows = db.execute(select(User, project_count).order_by(User.created_at)).all()
    return [(user, count) for user, count in rows]


def set_user_active(db: Session, actor: Actor, user_id: uuid.UUID, is_active: bool) -> User:
    if user_id == actor.user.id:
        raise conflict("own_account", "You cannot disable your own account.")
    user = db.get(User, user_id)
    if user is None:
        raise not_found("User")
    if user.is_active != is_active:
        user.is_active = is_active
        # Sessions issued before the account was disabled stay invalid if it is enabled again.
        user.token_version = User.token_version + 1
        sessions.end_all(db, user.id)
        verb = "Enabled" if is_active else "Disabled"
        record(db, "user.updated", f"{verb} the account {user.email}", actor=actor)
        db.commit()
        db.refresh(user)
    return user
