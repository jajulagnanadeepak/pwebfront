from __future__ import annotations

import uuid

from fastapi import APIRouter, Request, Response
from sqlalchemy import select

from app.api.deps import AppSettings, ClientIp, CurrentActor, Db, ip_limit, user_limit
from app.core.config import Settings
from app.core.security import SESSION_COOKIE, read_session_token
from app.models import Project, User
from app.schemas.api import (
    AccountDelete,
    LoginRequest,
    PasswordChange,
    ProfileUpdate,
    SessionOut,
    SignUpRequest,
    UserOut,
)
from app.services import accounts, artifacts, ratelimit, sessions
from app.services.audit import record

router = APIRouter()


def start_session(
    request: Request, response: Response, db: Db, user: User, settings: Settings, ip: str | None
) -> None:
    token = sessions.open_session(db, user, settings, ip, request.headers.get("user-agent"))
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=settings.session_hours * 3600,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )


def end_session(response: Response) -> None:
    response.delete_cookie(SESSION_COOKIE, path="/", httponly=True, samesite="lax")


@router.post(
    "/auth/signup",
    status_code=201,
    tags=["Authentication"],
    dependencies=[ip_limit(ratelimit.AUTH)],
)
def sign_up(
    data: SignUpRequest,
    request: Request,
    response: Response,
    db: Db,
    settings: AppSettings,
    ip: ClientIp,
) -> UserOut:
    """Create an account and log in. The first account becomes the administrator."""
    user = accounts.register(db, data, settings, ip)
    start_session(request, response, db, user, settings, ip)
    return UserOut.model_validate(user)


@router.post("/auth/login", tags=["Authentication"], dependencies=[ip_limit(ratelimit.AUTH)])
def log_in(
    data: LoginRequest,
    request: Request,
    response: Response,
    db: Db,
    settings: AppSettings,
    ip: ClientIp,
) -> UserOut:
    user = accounts.authenticate(db, data.email, data.password, ip)
    start_session(request, response, db, user, settings, ip)
    return UserOut.model_validate(user)


@router.post("/auth/logout", status_code=204, tags=["Authentication"])
def log_out(request: Request, response: Response, db: Db, settings: AppSettings) -> None:
    """End this session on the server, so a copy of the cookie stops working too."""
    token = request.cookies.get(SESSION_COOKIE)
    claims = read_session_token(token, settings) if token else None
    if claims is not None:
        sessions.end(db, claims.session_id)
    end_session(response)


@router.get("/users/me", tags=["Account"])
def read_me(actor: CurrentActor) -> UserOut:
    return UserOut.model_validate(actor.user)


@router.patch("/users/me", tags=["Account"], dependencies=[user_limit(ratelimit.WRITE)])
def update_me(data: ProfileUpdate, db: Db, actor: CurrentActor) -> UserOut:
    return UserOut.model_validate(accounts.update_profile(db, actor, data.full_name))


@router.post("/users/me/password", tags=["Account"], dependencies=[user_limit(ratelimit.SENSITIVE)])
def change_password(
    data: PasswordChange,
    request: Request,
    response: Response,
    db: Db,
    actor: CurrentActor,
    settings: AppSettings,
) -> UserOut:
    """Change the password and end every other session."""
    user = accounts.change_password(db, actor, data.current_password, data.new_password)
    sessions.end_all(db, user.id)
    db.commit()
    start_session(request, response, db, user, settings, actor.ip_address)
    return UserOut.model_validate(user)


@router.get("/users/me/sessions", tags=["Account"])
def list_sessions(db: Db, actor: CurrentActor) -> list[SessionOut]:
    """Browsers signed in to this account, most recently used first."""
    return [
        SessionOut.model_validate(row).model_copy(update={"current": row.id == actor.session_id})
        for row in sessions.list_open(db, actor.user.id)
    ]


@router.delete(
    "/users/me/sessions/{session_id}",
    status_code=204,
    tags=["Account"],
    dependencies=[user_limit(ratelimit.SENSITIVE)],
)
def end_one_session(session_id: uuid.UUID, response: Response, db: Db, actor: CurrentActor) -> None:
    """Sign out one browser. Signing out this one also clears its cookie."""
    sessions.revoke(db, actor, session_id)
    if session_id == actor.session_id:
        end_session(response)


@router.post(
    "/users/me/revoke-sessions", tags=["Account"], dependencies=[user_limit(ratelimit.SENSITIVE)]
)
def revoke_sessions(db: Db, actor: CurrentActor) -> UserOut:
    """End every session except this one."""
    ended = sessions.end_all(db, actor.user.id, keep=actor.session_id)
    record(
        db,
        "account.sessions_revoked",
        "Signed out all other sessions",
        actor=actor,
        sessions=ended,
    )
    db.commit()
    return UserOut.model_validate(actor.user)


@router.post(
    "/users/me/delete",
    status_code=204,
    tags=["Account"],
    dependencies=[user_limit(ratelimit.SENSITIVE)],
)
def delete_me(
    data: AccountDelete, response: Response, db: Db, actor: CurrentActor, settings: AppSettings
) -> None:
    """Delete the account and everything it owns, stored build artifacts included."""
    owned = list(db.scalars(select(Project.id).where(Project.owner_id == actor.user.id)))
    accounts.delete_account(db, actor, data.password)
    for project_id in owned:
        artifacts.remove_project(settings, project_id)
    end_session(response)
