from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.crypto import SecretBox
from app.core.errors import ApiError
from app.core.security import SESSION_COOKIE, read_session_token
from app.db.session import get_db
from app.models import Project, User
from app.models.enums import UserRole
from app.services import projects, ratelimit, sessions
from app.services.audit import Actor
from app.services.github import GitHubClient

Db = Annotated[Session, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]


def client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


ClientIp = Annotated[str | None, Depends(client_ip)]


def read_session(request: Request, db: Session, settings: Settings) -> tuple[User, uuid.UUID]:
    """The signed-in user and their session, or a 401. The token must be validly signed and
    unexpired, and its session row open (not logged out, not signed out from elsewhere)."""
    token = request.cookies.get(SESSION_COOKIE)
    claims = read_session_token(token, settings) if token else None
    user = sessions.resolve(db, claims) if claims else None
    if claims is None or user is None:
        raise ApiError(401, "not_authenticated", "Log in to continue.")
    return user, claims.session_id


def authenticate(request: Request, db: Session, settings: Settings) -> User:
    """The signed-in user, or a 401. Usable outside dependency injection (the log stream)."""
    return read_session(request, db, settings)[0]


def get_actor(request: Request, db: Db, settings: AppSettings, ip: ClientIp) -> Actor:
    user, session_id = read_session(request, db, settings)
    return Actor(user, ip, session_id)


CurrentActor = Annotated[Actor, Depends(get_actor)]


def get_admin(actor: CurrentActor) -> Actor:
    if actor.user.role != UserRole.ADMIN:
        raise ApiError(403, "forbidden", "Only administrators can do this.")
    return actor


AdminActor = Annotated[Actor, Depends(get_admin)]


def get_owned_project(slug: str, db: Db, actor: CurrentActor) -> Project:
    return projects.get_project(db, actor, slug)


OwnedProject = Annotated[Project, Depends(get_owned_project)]


def get_secret_box(settings: AppSettings) -> SecretBox:
    return SecretBox.from_settings(settings)


Box = Annotated[SecretBox, Depends(get_secret_box)]


def get_github(settings: AppSettings) -> Iterator[GitHubClient]:
    """One GitHub client per request. Tests replace this with a fake transport."""
    client = GitHubClient(settings)
    try:
        yield client
    finally:
        client.close()


GitHub = Annotated[GitHubClient, Depends(get_github)]


def ip_limit(limit: ratelimit.Limit) -> object:
    """A dependency that counts the request against `limit` for the client's address."""

    def check(request: Request, settings: AppSettings) -> None:
        ratelimit.hit(settings, limit, client_ip(request))

    return Depends(check)


def user_limit(limit: ratelimit.Limit) -> object:
    """A dependency that counts the request against `limit` for the signed-in user."""

    def check(actor: CurrentActor, settings: AppSettings) -> None:
        ratelimit.hit(settings, limit, str(actor.user.id))

    return Depends(check)
