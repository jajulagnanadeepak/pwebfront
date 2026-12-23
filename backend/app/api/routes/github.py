from __future__ import annotations

import re
from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Cookie, Query, Request, Response
from fastapi.responses import RedirectResponse

from app.api.deps import AppSettings, Box, CurrentActor, Db, GitHub, authenticate, user_limit
from app.core.errors import ApiError
from app.models.enums import Framework
from app.schemas.api import (
    CommitOut,
    DetectionOut,
    DetectRequest,
    GitHubBranch,
    GitHubConnect,
    GitHubConnectOut,
    GitHubRepository,
    GitHubRepositoryPage,
    GitHubStatus,
)
from app.services import detection, github_accounts, ratelimit
from app.services.audit import Actor
from app.services.github import (
    GitHubError,
    GitHubNotConfigured,
    GitHubUnavailable,
    RepoRef,
    parse_repository_url,
)

router = APIRouter(prefix="/github", tags=["GitHub"])

_OWNER = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
_REPO = re.compile(r"^[A-Za-z0-9._-]{1,100}$")


def _ref(owner: str, repo: str) -> RepoRef:
    if not _OWNER.match(owner) or not _REPO.match(repo) or repo in {".", ".."}:
        raise ApiError(404, "not_found", "Repository not found.")
    return RepoRef(owner, repo)


def _github_failure(exc: Exception) -> ApiError:
    if isinstance(exc, GitHubNotConfigured):
        return github_accounts.not_configured()
    if isinstance(exc, GitHubUnavailable):
        return github_accounts.unavailable(exc)
    if isinstance(exc, GitHubError) and exc.status in {401, 403, 404}:
        return ApiError(404, "not_found", "GitHub has no repository or branch here you can see.")
    return ApiError(502, "github_error", "GitHub refused the request.")


@router.get("/status", dependencies=[user_limit(ratelimit.GITHUB)])
def read_status(db: Db, actor: CurrentActor, github: GitHub) -> GitHubStatus:
    account = github_accounts.get_account(db, actor.user)
    return GitHubStatus(
        configured=github.configured,
        connected=account is not None,
        login=account.login if account else None,
        install_url=github.install_url(),
    )


@router.post("/connect", dependencies=[user_limit(ratelimit.GITHUB)])
def connect(
    data: GitHubConnect,
    response: Response,
    actor: CurrentActor,
    github: GitHub,
    settings: AppSettings,
) -> GitHubConnectOut:
    """Start linking a GitHub account. Open the returned address in the browser."""
    if not github.configured:
        raise github_accounts.not_configured()
    state, nonce = github_accounts.create_state(actor.user, settings, data.next)
    response.set_cookie(
        github_accounts.STATE_COOKIE,
        nonce,
        max_age=github_accounts.STATE_MINUTES * 60,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/api/github",
    )
    return GitHubConnectOut(authorize_url=github.authorize_url(state))


@router.get("/callback", include_in_schema=False)
def callback(
    request: Request,
    db: Db,
    github: GitHub,
    box: Box,
    settings: AppSettings,
    code: Annotated[str | None, Query(max_length=200)] = None,
    state: Annotated[str | None, Query(max_length=2000)] = None,
    error: Annotated[str | None, Query(max_length=100)] = None,
    nonce: Annotated[str | None, Cookie(alias=github_accounts.STATE_COOKIE)] = None,
) -> RedirectResponse:
    """Where GitHub sends the browser back. Always answers with a redirect to the dashboard."""

    def back(path: str, **params: str) -> RedirectResponse:
        separator = "&" if "?" in path else "?"
        response = RedirectResponse(f"{path}{separator}{urlencode(params)}", status_code=303)
        response.delete_cookie(github_accounts.STATE_COOKIE, path="/api/github")
        return response

    try:
        user = authenticate(request, db, settings)
    except ApiError:
        return back("/login")
    try:
        target = github_accounts.read_state(state or "", nonce, user, settings)
    except ApiError as exc:
        return back("/settings/account", github="error", reason=exc.code)
    if error or not code:
        return back(target, github="error", reason="denied")
    try:
        actor = Actor(user, request.client.host if request.client else None)
        github_accounts.link_account(db, actor, github, box, code)
    except ApiError as exc:
        return back(target, github="error", reason=exc.code)
    return back(target, github="connected")


@router.delete("/connection", status_code=204, dependencies=[user_limit(ratelimit.GITHUB)])
def disconnect(db: Db, actor: CurrentActor, github: GitHub, box: Box) -> None:
    """Unlink GitHub and revoke the app's authorization for this user on GitHub."""
    github_accounts.unlink_account(db, actor, github, box)


@router.get("/repositories", dependencies=[user_limit(ratelimit.GITHUB)])
def list_repositories(
    db: Db,
    actor: CurrentActor,
    github: GitHub,
    box: Box,
    query: Annotated[str, Query(max_length=100)] = "",
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
) -> GitHubRepositoryPage:
    """Repositories you can deploy: those where you installed the app and can read the code."""
    if not github.configured:
        raise github_accounts.not_configured()
    token = github_accounts.user_token(db, actor.user, github, box)
    if token is None:
        raise ApiError(409, "github_reconnect", "Connect your GitHub account first.")
    try:
        repositories = github.user_repositories(token)
    except (GitHubError, GitHubUnavailable) as exc:
        raise _github_failure(exc) from exc
    needle = query.strip().lower()
    matching = [r for r in repositories if needle in r["full_name"].lower()]
    return GitHubRepositoryPage(
        items=[GitHubRepository(**r) for r in matching[:limit]], total=len(matching)
    )


@router.get("/repositories/{owner}/{repo}/branches", dependencies=[user_limit(ratelimit.GITHUB)])
def list_branches(
    owner: str,
    repo: str,
    db: Db,
    actor: CurrentActor,
    github: GitHub,
    box: Box,
    query: Annotated[str, Query(max_length=100)] = "",
) -> list[GitHubBranch]:
    """Branches of a repository. Public repositories work without connecting GitHub."""
    token = github_accounts.user_token(db, actor.user, github, box)
    try:
        branches = github.branches(_ref(owner, repo), token)
    except (GitHubError, GitHubUnavailable) as exc:
        raise _github_failure(exc) from exc
    needle = query.strip().lower()
    return [GitHubBranch(**b) for b in branches if needle in b["name"].lower()][:100]


@router.get("/repositories/{owner}/{repo}/commit", dependencies=[user_limit(ratelimit.GITHUB)])
def read_commit(
    owner: str,
    repo: str,
    db: Db,
    actor: CurrentActor,
    github: GitHub,
    box: Box,
    ref: Annotated[str, Query(min_length=1, max_length=200)],
) -> CommitOut:
    """The latest commit on a branch, or a commit by its SHA."""
    token = github_accounts.user_token(db, actor.user, github, box)
    try:
        commit = github.commit(_ref(owner, repo), ref, token)
    except (GitHubError, GitHubUnavailable) as exc:
        raise _github_failure(exc) from exc
    return CommitOut(**commit.__dict__)


@router.post("/detect", dependencies=[user_limit(ratelimit.GITHUB)])
def detect_framework(
    data: DetectRequest, db: Db, actor: CurrentActor, github: GitHub, box: Box
) -> DetectionOut:
    """Preview what a build would detect, by reading a few files through GitHub's API.

    Nothing is cloned or run. The build detects again from the real checkout.
    """
    ref = parse_repository_url(data.url, github.settings.github_web_url)
    if ref is None:
        raise ApiError(
            422,
            "preview_unavailable",
            "Previews work for GitHub repositories. Other hosts are detected during the build.",
            {"url": "Only GitHub repositories can be previewed."},
        )
    token = github_accounts.user_token(db, actor.user, github, box)
    try:
        branch = data.branch or github.get_repository(ref, token).get("default_branch") or "main"
        commit = github.commit(ref, f"refs/heads/{branch}", token)
        facts = github.facts(ref, commit.sha, data.root_directory, token)
    except (GitHubError, GitHubUnavailable) as exc:
        raise _github_failure(exc) from exc
    found = detection.detect(facts)
    settings = detection.ProjectSettings(
        Framework.AUTO, None, None, None, None, data.root_directory
    )
    plan = detection.build_plan(found, settings)
    return DetectionOut(
        framework=plan.framework,
        framework_label=plan.framework_label,
        package_manager=plan.package_manager,
        install_command=plan.install_command,
        build_command=plan.build_command,
        output_directory=plan.output_directory,
        node_version=plan.node_version,
        warnings=plan.warnings,
        unsupported=plan.unsupported,
        commit=CommitOut(**commit.__dict__),
    )
