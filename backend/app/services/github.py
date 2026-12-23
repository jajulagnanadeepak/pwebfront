"""GitHub REST client for the GitHub App integration.

Authentication used here, and nothing else:
- A user access token from the GitHub App's OAuth flow. It acts for the user, is limited to
  what both the user and the app installation can see, and expires (8 hours by default).
- A JSON Web Token signed with the app's private key, valid for 9 minutes, used only to mint
  installation tokens.
- An installation access token, minted per clone for one repository with contents:read, and
  revoked as soon as the clone is done. GitHub expires it after an hour regardless.
- No token at all, for public repositories. GitHub allows 60 such requests an hour per address.

No password is ever requested or stored.
"""

from __future__ import annotations

import base64
import contextlib
import re
import time
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote, urlencode, urlsplit

import httpx2 as httpx
import jwt

from app.core.config import Settings
from app.services.detection import APP_CONFIG_FILES, ROOT_CONFIG_FILES, RepoFacts

_OWNER = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
_REPO = re.compile(r"^[A-Za-z0-9._-]{1,100}$")
USER_AGENT = "pweb-deployment"
TIMEOUT = httpx.Timeout(15.0, connect=5.0)
MAX_PAGES = 10


class GitHubError(Exception):
    """GitHub answered, and the answer means the request cannot succeed (404, 401, 422...)."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


class GitHubUnavailable(Exception):
    """GitHub could not be reached, failed, or is rate limiting. Trying later may work."""

    def __init__(self, message: str, *, reset_at: float | None = None) -> None:
        super().__init__(message)
        # When GitHub's rate limit lifts (seconds since the epoch), if that was the reason.
        self.reset_at = reset_at

    @property
    def rate_limited(self) -> bool:
        return self.reset_at is not None


class GitHubNotConfigured(Exception):
    pass


@dataclass(frozen=True)
class RepoRef:
    owner: str
    name: str

    @property
    def full_name(self) -> str:
        return f"{self.owner}/{self.name}"

    @property
    def path(self) -> str:
        return f"/repos/{quote(self.owner)}/{quote(self.name)}"


def parse_repository_url(url: str, web_url: str = "https://github.com") -> RepoRef | None:
    """owner/name for a github.com URL that the API already normalised, else None."""
    parts = urlsplit(url)
    if f"{parts.scheme}://{parts.netloc}".lower() != web_url.lower():
        return None
    segments = parts.path.strip("/").removesuffix(".git").split("/")
    if len(segments) != 2 or not _OWNER.match(segments[0]) or not _REPO.match(segments[1]):
        return None
    if segments[1] in {".", ".."}:
        return None
    return RepoRef(segments[0], segments[1])


@dataclass(frozen=True)
class UserTokens:
    access_token: str
    access_expires_at: datetime | None
    refresh_token: str | None
    refresh_expires_at: datetime | None


@dataclass(frozen=True)
class CommitInfo:
    sha: str
    message: str
    author: str | None
    committed_at: str | None
    url: str | None


@dataclass(frozen=True)
class InstallationToken:
    token: str
    expires_at: str | None


def _expiry(seconds: object) -> datetime | None:
    if isinstance(seconds, int) and seconds > 0:
        return datetime.now(UTC) + timedelta(seconds=seconds)
    return None


def repository_summary(data: dict[str, Any], installation_id: int | None = None) -> dict:
    return {
        "id": data["id"],
        "full_name": data["full_name"],
        "name": data["name"],
        "owner": data["owner"]["login"],
        "private": bool(data.get("private")),
        "default_branch": data.get("default_branch") or "main",
        "url": data["html_url"],
        "description": (data.get("description") or "")[:300],
        "pushed_at": data.get("pushed_at"),
        "installation_id": installation_id,
    }


class GitHubClient:
    def __init__(self, settings: Settings, transport: httpx.BaseTransport | None = None) -> None:
        self.settings = settings
        self._http = httpx.Client(
            transport=transport,
            timeout=TIMEOUT,
            headers={"User-Agent": USER_AGENT},
            follow_redirects=False,
        )

    def close(self) -> None:
        self._http.close()

    @property
    def configured(self) -> bool:
        return self.settings.github_configured

    # HTTP

    def _request(
        self,
        method: str,
        url: str,
        *,
        token: str | None = None,
        bearer: str | None = None,
        **kwargs: Any,
    ) -> httpx.Response:
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
        if token:
            headers["Authorization"] = f"token {token}"
        if bearer:
            headers["Authorization"] = f"Bearer {bearer}"
        headers.update(kwargs.pop("headers", {}))
        try:
            response = self._http.request(method, url, headers=headers, **kwargs)
        except httpx.HTTPError as exc:
            raise GitHubUnavailable("Could not reach GitHub.") from exc
        if response.status_code >= 500:
            raise GitHubUnavailable(f"GitHub returned {response.status_code}.")
        remaining = response.headers.get("x-ratelimit-remaining")
        limited = response.status_code == 429 or (response.status_code == 403 and remaining == "0")
        if limited:
            reset = response.headers.get("x-ratelimit-reset", "")
            retry = response.headers.get("retry-after", "")
            if reset.isdigit():
                reset_at = float(reset)
            elif retry.isdigit():
                reset_at = time.time() + int(retry)
            else:
                reset_at = time.time() + 60
            raise GitHubUnavailable("GitHub's rate limit was reached.", reset_at=reset_at)
        return response

    def _api(self, method: str, path: str, **kwargs: Any) -> Any:
        response = self._request(method, f"{self.settings.github_api_url}{path}", **kwargs)
        if response.status_code == 204:
            return None
        if response.status_code >= 400:
            try:
                message = str(response.json().get("message", ""))[:200]
            except ValueError:
                message = ""
            message = message or f"GitHub answered {response.status_code}."
            raise GitHubError(response.status_code, message)
        try:
            return response.json()
        except ValueError as exc:
            raise GitHubUnavailable("GitHub sent an unreadable answer.") from exc

    # GitHub App authentication

    def app_jwt(self) -> str:
        if not self.configured:
            raise GitHubNotConfigured
        now = int(time.time())
        payload = {"iat": now - 60, "exp": now + 540, "iss": self.settings.github_app_id}
        return jwt.encode(payload, self.settings.github_private_key_pem, algorithm="RS256")

    def authorize_url(self, state: str) -> str:
        if not self.configured:
            raise GitHubNotConfigured
        query = urlencode(
            {
                "client_id": self.settings.github_client_id,
                "redirect_uri": f"{self.settings.public_url}/api/github/callback",
                "state": state,
                "allow_signup": "false",
            }
        )
        return f"{self.settings.github_web_url}/login/oauth/authorize?{query}"

    def install_url(self) -> str | None:
        slug = self.settings.github_app_slug
        if not slug:
            return None
        return f"{self.settings.github_web_url}/apps/{quote(slug)}/installations/new"

    def _token_request(self, data: dict[str, str]) -> UserTokens:
        if not self.configured:
            raise GitHubNotConfigured
        body = {
            "client_id": self.settings.github_client_id,
            "client_secret": self.settings.github_client_secret.get_secret_value(),
            **data,
        }
        response = self._request(
            "POST",
            f"{self.settings.github_web_url}/login/oauth/access_token",
            data=body,
            headers={"Accept": "application/json"},
        )
        try:
            answer = response.json()
        except ValueError as exc:
            raise GitHubUnavailable("GitHub sent an unreadable answer.") from exc
        if response.status_code >= 400 or "access_token" not in answer:
            # GitHub reports a bad or expired code as 200 with an "error" field.
            raise GitHubError(400, str(answer.get("error_description") or answer.get("error")))
        return UserTokens(
            access_token=answer["access_token"],
            access_expires_at=_expiry(answer.get("expires_in")),
            refresh_token=answer.get("refresh_token"),
            refresh_expires_at=_expiry(answer.get("refresh_token_expires_in")),
        )

    def exchange_code(self, code: str) -> UserTokens:
        redirect = f"{self.settings.public_url}/api/github/callback"
        return self._token_request({"code": code, "redirect_uri": redirect})

    def refresh(self, refresh_token: str) -> UserTokens:
        return self._token_request({"grant_type": "refresh_token", "refresh_token": refresh_token})

    def revoke_user_token(self, access_token: str) -> None:
        """Remove the user's authorization of the app. Failure is not fatal for disconnecting."""
        if not self.configured:
            return
        credentials = base64.b64encode(
            f"{self.settings.github_client_id}:"
            f"{self.settings.github_client_secret.get_secret_value()}".encode()
        ).decode()
        with contextlib.suppress(GitHubError, GitHubUnavailable):
            self._api(
                "DELETE",
                f"/applications/{quote(self.settings.github_client_id)}/grant",
                json={"access_token": access_token},
                headers={"Authorization": f"Basic {credentials}"},
            )

    def installation_token(self, installation_id: int, repository_id: int) -> InstallationToken:
        """A read-only token for one repository, valid for at most an hour."""
        answer = self._api(
            "POST",
            f"/app/installations/{int(installation_id)}/access_tokens",
            bearer=self.app_jwt(),
            json={"repository_ids": [int(repository_id)], "permissions": {"contents": "read"}},
        )
        return InstallationToken(answer["token"], answer.get("expires_at"))

    def revoke_installation_token(self, token: str) -> None:
        # Failing is harmless: GitHub expires the token within the hour anyway.
        with contextlib.suppress(GitHubError, GitHubUnavailable):
            self._api("DELETE", "/installation/token", token=token)

    def repository_installation(self, repo: RepoRef) -> int | None:
        """The app installation that covers a repository, or None if the app is not on it."""
        try:
            answer = self._api("GET", f"{repo.path}/installation", bearer=self.app_jwt())
        except GitHubError as exc:
            if exc.status == 404:
                return None
            raise
        return int(answer["id"])

    # Acting for a user, or anonymously for public repositories

    def get_user(self, token: str) -> dict[str, Any]:
        return self._api("GET", "/user", token=token)

    def _pages(self, path: str, key: str | None, token: str | None) -> Iterator[dict[str, Any]]:
        for page in range(1, MAX_PAGES + 1):
            separator = "&" if "?" in path else "?"
            answer = self._api("GET", f"{path}{separator}per_page=100&page={page}", token=token)
            items = answer.get(key, []) if key else answer
            yield from items
            if len(items) < 100:
                return

    def user_repositories(self, token: str) -> list[dict[str, Any]]:
        """Every repository the user can reach through an installation of this app."""
        repos: dict[int, dict[str, Any]] = {}
        for installation in self._pages("/user/installations", "installations", token):
            path = f"/user/installations/{int(installation['id'])}/repositories"
            for repo in self._pages(path, "repositories", token):
                repos[repo["id"]] = repository_summary(repo, int(installation["id"]))
        return sorted(repos.values(), key=lambda r: r.get("pushed_at") or "", reverse=True)

    def get_repository(self, repo: RepoRef, token: str | None) -> dict[str, Any]:
        return self._api("GET", repo.path, token=token)

    def branches(self, repo: RepoRef, token: str | None) -> list[dict[str, Any]]:
        return [
            {"name": item["name"], "sha": item["commit"]["sha"], "protected": item["protected"]}
            for item in self._pages(f"{repo.path}/branches", None, token)
        ]

    def commit(self, repo: RepoRef, ref: str, token: str | None) -> CommitInfo:
        answer = self._api("GET", f"{repo.path}/commits/{quote(ref, safe='')}", token=token)
        commit = answer.get("commit") or {}
        author = (commit.get("author") or {}).get("name")
        login = (answer.get("author") or {}).get("login")
        return CommitInfo(
            sha=answer["sha"],
            message=str(commit.get("message", "")).split("\n", 1)[0][:500],
            author=(login or author or None) and str(login or author)[:200],
            committed_at=(commit.get("committer") or {}).get("date"),
            url=answer.get("html_url"),
        )

    def facts(self, repo: RepoRef, ref: str, root_directory: str, token: str | None) -> RepoFacts:
        """Detection facts read through the contents API, without cloning."""

        def listing(path: str) -> list[dict[str, Any]]:
            suffix = f"/{quote(path)}" if path != "." else ""
            answer = self._api(
                "GET", f"{repo.path}/contents{suffix}?ref={quote(ref, safe='')}", token=token
            )
            if not isinstance(answer, list):
                raise GitHubError(422, f"{path} is a file, not a folder.")
            return answer

        def read(entries: list[dict[str, Any]], wanted: tuple[str, ...]) -> dict[str, str]:
            texts: dict[str, str] = {}
            for entry in entries:
                if entry.get("type") != "file" or entry.get("name") not in wanted:
                    continue
                if int(entry.get("size") or 0) > 256 * 1024:
                    continue
                blob = self._api("GET", f"{repo.path}/git/blobs/{entry['sha']}", token=token)
                raw = base64.b64decode(blob.get("content", ""))
                texts[entry["name"]] = raw.decode("utf-8", errors="replace")
            return texts

        def names(entries: list[dict[str, Any]]) -> frozenset[str]:
            # Folders end in "/", the same as the worker's sandbox inspector reports them.
            return frozenset(
                f"{e['name']}/" if e.get("type") == "dir" else e["name"] for e in entries
            )

        root_entries = listing(".")
        app_entries = root_entries if root_directory == "." else listing(root_directory)
        return RepoFacts(
            app_files=names(app_entries),
            app_text=read(app_entries, APP_CONFIG_FILES),
            root_files=names(root_entries),
            root_text=read(root_entries, ROOT_CONFIG_FILES),
            root_directory=root_directory,
        )
