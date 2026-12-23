"""Password hashing and session tokens."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from app.core.config import Settings

SESSION_COOKIE = "pweb_session"
_ALGORITHM = "HS256"
_AUDIENCE = "pweb-dashboard"

_hasher = PasswordHasher()
# Verified when an email is unknown, so both cases take the same time.
_DUMMY_HASH = _hasher.hash("no-such-account")


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str | None) -> bool:
    try:
        matches = _hasher.verify(password_hash or _DUMMY_HASH, password)
    except (VerificationError, InvalidHashError):
        return False
    return matches and password_hash is not None


@dataclass(frozen=True)
class SessionClaims:
    user_id: uuid.UUID
    token_version: int
    # The user_sessions row that must still be open for the token to count.
    session_id: uuid.UUID


def create_session_token(
    user_id: uuid.UUID,
    token_version: int,
    session_id: uuid.UUID,
    settings: Settings,
    expires_at: datetime | None = None,
) -> str:
    now = datetime.now(UTC)
    payload = {
        "sub": str(user_id),
        "ver": token_version,
        "sid": str(session_id),
        "aud": _AUDIENCE,
        "iat": now,
        "exp": expires_at or now + timedelta(hours=settings.session_hours),
    }
    return jwt.encode(payload, settings.jwt_secret.get_secret_value(), algorithm=_ALGORITHM)


def read_session_token(token: str, settings: Settings) -> SessionClaims | None:
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret.get_secret_value(),
            algorithms=[_ALGORITHM],
            audience=_AUDIENCE,
            options={"require": ["exp", "sub", "aud", "sid"]},
        )
        return SessionClaims(
            uuid.UUID(payload["sub"]), int(payload["ver"]), uuid.UUID(payload["sid"])
        )
    except (jwt.PyJWTError, KeyError, ValueError, TypeError):
        return None
