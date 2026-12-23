"""Links between PWeb accounts and GitHub, and checks of what a user may build from GitHub."""

from __future__ import annotations

import json
import secrets
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import jwt
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.crypto import DecryptionError, SecretBox
from app.core.errors import ApiError
from app.models import GitHubAccount, User
from app.services.audit import Actor, record
from app.services.github import (
    CommitInfo,
    GitHubClient,
    GitHubError,
    GitHubNotConfigured,
    GitHubUnavailable,
    RepoRef,
    UserTokens,
    parse_repository_url,
)

STATE_COOKIE = "pweb_github_state"
STATE_MINUTES = 10
_STATE_AUDIENCE = "pweb-github-oauth"
# Refresh a user token this long before GitHub would expire it.
_REFRESH_MARGIN = timedelta(minutes=5)


def not_configured() -> ApiError:
    return ApiError(
        409,
        "github_not_configured",
        "GitHub is not set up on this platform. An administrator must add a GitHub App.",
    )


def unavailable(exc: BaseException | None = None) -> ApiError:
    """GitHub is down or unreachable, or, more often, its rate limit is used up: 60 requests
    an hour per address without sign-in (public repositories without a GitHub App)."""
    if isinstance(exc, GitHubUnavailable) and exc.reset_at is not None:
        wait = max(1, int(exc.reset_at - time.time()))
        minutes = -(-wait // 60)
        return ApiError(
            503,
            "github_rate_limited",
            f"GitHub's limit on requests is used up for about {minutes} more minute"
            f"{'s' if minutes != 1 else ''}. Without a GitHub App, GitHub allows 60 requests an "
            "hour from this computer; an administrator can add an App for a much higher limit.",
            headers={"Retry-After": str(wait)},
        )
    return ApiError(503, "github_unavailable", "GitHub could not be reached. Try again shortly.")


# OAuth state: signed, short-lived, bound to the user and to a cookie in their browser.


def safe_next(path: str | None) -> str:
    """Only same-site paths, so the callback cannot send anyone to another website."""
    if not path or not path.startswith("/") or path.startswith("//") or "\\" in path:
        return "/settings/account"
    return path[:300]


def create_state(user: User, settings: Settings, next_path: str | None) -> tuple[str, str]:
    nonce = secrets.token_urlsafe(24)
    now = datetime.now(UTC)
    claims = {
        "sub": str(user.id),
        "aud": _STATE_AUDIENCE,
        "nonce": nonce,
        "next": safe_next(next_path),
        "iat": now,
        "exp": now + timedelta(minutes=STATE_MINUTES),
    }
    return jwt.encode(claims, settings.jwt_secret.get_secret_value(), algorithm="HS256"), nonce


def read_state(state: str, cookie_nonce: str | None, user: User, settings: Settings) -> str:
    """Check the state GitHub sent back. Returns the page to return to."""
    try:
        claims = jwt.decode(
            state,
            settings.jwt_secret.get_secret_value(),
            algorithms=["HS256"],
            audience=_STATE_AUDIENCE,
            options={"require": ["exp", "sub", "nonce"]},
        )
    except jwt.PyJWTError as exc:
        raise ApiError(400, "bad_state", "The GitHub sign-in expired. Start again.") from exc
    if (
        claims["sub"] != str(user.id)
        or not cookie_nonce
        or not secrets.compare_digest(str(claims["nonce"]), cookie_nonce)
    ):
        raise ApiError(400, "bad_state", "The GitHub sign-in was started elsewhere. Start again.")
    return safe_next(claims.get("next"))


# Stored tokens


def _seal(box: SecretBox, account: GitHubAccount, tokens: UserTokens) -> None:
    plain = json.dumps({"access": tokens.access_token, "refresh": tokens.refresh_token})
    account.tokens_encrypted, account.encryption_key_id = box.encrypt(
        plain, account.encryption_context
    )
    account.access_expires_at = tokens.access_expires_at
    account.refresh_expires_at = tokens.refresh_expires_at


def _open(box: SecretBox, account: GitHubAccount) -> dict[str, str | None]:
    return json.loads(
        box.decrypt(account.tokens_encrypted, account.encryption_key_id, account.encryption_context)
    )


def get_account(db: Session, user: User) -> GitHubAccount | None:
    return db.scalar(select(GitHubAccount).where(GitHubAccount.user_id == user.id))


def link_account(
    db: Session, actor: Actor, client: GitHubClient, box: SecretBox, code: str
) -> GitHubAccount:
    try:
        tokens = client.exchange_code(code)
        profile = client.get_user(tokens.access_token)
    except GitHubNotConfigured as exc:
        raise not_configured() from exc
    except GitHubUnavailable as exc:
        raise unavailable(exc) from exc
    except GitHubError as exc:
        raise ApiError(400, "github_denied", "GitHub did not accept the sign-in.") from exc

    account = get_account(db, actor.user) or GitHubAccount(id=uuid.uuid4(), user_id=actor.user.id)
    account.github_user_id = int(profile["id"])
    account.login = str(profile["login"])[:100]
    _seal(box, account, tokens)
    db.add(account)
    record(db, "github.connected", f"Connected GitHub account {account.login}", actor=actor)
    db.commit()
    return account


def unlink_account(db: Session, actor: Actor, client: GitHubClient, box: SecretBox) -> None:
    account = get_account(db, actor.user)
    if account is None:
        return
    try:
        access = _open(box, account).get("access")
    except (DecryptionError, ValueError):
        access = None
    if access:
        client.revoke_user_token(access)
    record(db, "github.disconnected", f"Disconnected GitHub account {account.login}", actor=actor)
    db.delete(account)
    db.commit()


def user_token(db: Session, user: User, client: GitHubClient, box: SecretBox) -> str | None:
    """A working user access token, refreshed if it is about to expire. None if not linked."""
    account = get_account(db, user)
    if account is None:
        return None
    try:
        tokens = _open(box, account)
    except (DecryptionError, ValueError):
        return None
    now = datetime.now(UTC)
    if account.access_expires_at is None or account.access_expires_at - _REFRESH_MARGIN > now:
        return tokens.get("access")
    refresh = tokens.get("refresh")
    if not refresh or (account.refresh_expires_at and account.refresh_expires_at <= now):
        return None
    try:
        renewed = client.refresh(refresh)
    except (GitHubError, GitHubNotConfigured):
        return None
    _seal(box, account, renewed)
    db.commit()
    return renewed.access_token


def rotate_tokens(db: Session, box: SecretBox) -> int:
    """Re-encrypt stored GitHub tokens that an older key sealed."""
    accounts = db.scalars(
        select(GitHubAccount)
        .where(GitHubAccount.encryption_key_id != box.primary_id)
        .with_for_update()
    ).all()
    for account in accounts:
        plain = box.decrypt(
            account.tokens_encrypted, account.encryption_key_id, account.encryption_context
        )
        account.tokens_encrypted, account.encryption_key_id = box.encrypt(
            plain, account.encryption_context
        )
    db.commit()
    return len(accounts)


# Repositories


@dataclass(frozen=True)
class RepositoryFacts:
    full_name: str
    external_id: int
    installation_id: int | None
    is_private: bool
    default_branch: str


def resolve_repository(
    db: Session, user: User, client: GitHubClient, box: SecretBox, url: str
) -> RepositoryFacts | None:
    """Confirm the user can see a GitHub repository, and find the app installation for it.

    Returns None when the URL is not on GitHub or GitHub cannot be reached: the repository is
    then treated as public, and the build fails if it is not.
    """
    ref = parse_repository_url(url, client.settings.github_web_url)
    if ref is None:
        return None
    token = user_token(db, user, client, box)
    try:
        data = client.get_repository(ref, token)
    except GitHubUnavailable:
        return None
    except GitHubError as exc:
        if exc.status in {401, 403, 404}:
            raise ApiError(
                422,
                "repository_not_found",
                "GitHub has no repository at this address that you can see. For a private "
                "repository, connect GitHub and install the app on it.",
                {"url": "GitHub has no repository here that you can see."},
            ) from exc
        raise unavailable(exc) from exc

    installation_id = None
    if client.configured:
        try:
            installation_id = client.repository_installation(ref)
        except (GitHubUnavailable, GitHubError):
            installation_id = None
    private = bool(data.get("private"))
    if private and installation_id is None:
        raise ApiError(
            422,
            "app_not_installed",
            "This repository is private. Install the PWeb GitHub App on it so builds can read it.",
            {"url": "Install the GitHub App on this private repository first."},
        )
    return RepositoryFacts(
        full_name=str(data["full_name"])[:200],
        external_id=int(data["id"]),
        installation_id=installation_id if private else None,
        is_private=private,
        default_branch=str(data.get("default_branch") or "main"),
    )


def check_branch(
    db: Session,
    user: User,
    client: GitHubClient,
    box: SecretBox,
    ref: RepoRef,
    branch: str,
    *,
    private: bool,
) -> CommitInfo | None:
    """The branch's latest commit, after checking the user may still read the repository.

    For private repositories, failing to check is an error: GitHub must confirm access first.
    For public ones it is not: the worker checks again when it clones.
    """
    token = user_token(db, user, client, box)
    if private and token is None:
        raise ApiError(
            409,
            "github_reconnect",
            "This repository is private. Connect your GitHub account to deploy it.",
        )
    try:
        return client.commit(ref, f"refs/heads/{branch}", token)
    except GitHubUnavailable as exc:
        if private:
            raise unavailable(exc) from exc
        return None
    except GitHubError as exc:
        if exc.status in {404, 409, 422}:
            # On a private repository a 404 can also mean the user lost access; the message
            # covers both, and neither case may build.
            raise ApiError(
                422,
                "branch_not_found",
                f"The branch {branch} does not exist in {ref.full_name}, or you cannot see it.",
                {"branch": f"{branch} does not exist in {ref.full_name}."},
            ) from exc
        if exc.status in {401, 403}:
            raise ApiError(
                403,
                "repository_forbidden",
                "Your GitHub account can no longer read this repository.",
            ) from exc
        raise unavailable(exc) from exc
