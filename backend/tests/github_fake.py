"""A stand-in for github.com and api.github.com, behind httpx2's MockTransport.

The real GitHubClient runs against it, so requests, headers, JWTs and error handling are the
real code paths. Repositories it does not know answer 503, which the platform treats as
"GitHub is unreachable": public repositories still queue, private ones do not.
"""

from __future__ import annotations

import base64
import json
import re
import secrets
from dataclasses import dataclass, field
from urllib.parse import parse_qs, unquote

import httpx2 as httpx
import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

APP_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
APP_KEY_PEM = APP_KEY.private_bytes(
    serialization.Encoding.PEM,
    serialization.PrivateFormat.PKCS8,
    serialization.NoEncryption(),
).decode()
APP_PUBLIC_KEY = APP_KEY.public_key()


@dataclass
class FakeRepo:
    id: int
    owner: str
    name: str
    private: bool = False
    default_branch: str = "main"
    branches: dict[str, str] = field(default_factory=lambda: {"main": "a" * 40})
    installation_id: int | None = None
    # Tokens of users who can see it. Public repositories are visible to everyone.
    readers: set[str] = field(default_factory=set)
    files: dict[str, str] = field(default_factory=dict)

    @property
    def full_name(self) -> str:
        return f"{self.owner}/{self.name}"

    def json(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "full_name": self.full_name,
            "owner": {"login": self.owner},
            "private": self.private,
            "default_branch": self.default_branch,
            "html_url": f"https://github.com/{self.full_name}",
            "description": "",
            "pushed_at": "2026-12-01T00:00:00Z",
        }


class FakeGitHub:
    def __init__(self, client_id: str = "Iv1.test", client_secret: str = "secret") -> None:
        self.client_id = client_id
        self.client_secret = client_secret
        self.repos: dict[str, FakeRepo] = {}
        self.users: dict[str, dict] = {}  # access token -> profile
        self.codes: dict[str, dict] = {}  # OAuth code -> token answer
        self.refresh_tokens: dict[str, str] = {}  # refresh token -> user's login
        self.installation_tokens: dict[str, int] = {}  # token -> repository id
        self.revoked: list[str] = []
        self.requests: list[httpx.Request] = []
        self.down = False
        # When set, every API call answers like GitHub's exhausted rate limit until then.
        self.rate_limited_until: int | None = None

    # Setting up

    def add_repo(self, owner: str, name: str, **kwargs) -> FakeRepo:
        repo = FakeRepo(id=len(self.repos) + 1000, owner=owner, name=name, **kwargs)
        self.repos[repo.full_name.lower()] = repo
        return repo

    def add_user(self, login: str, *, expires_in: int | None = 28800) -> str:
        """Prepare an OAuth code that signs in as this user. Returns the code."""
        token = f"ghu_{secrets.token_hex(18)}"
        refresh = f"ghr_{secrets.token_hex(30)}"
        self.users[token] = {"id": 5000 + len(self.users), "login": login}
        self.refresh_tokens[refresh] = login
        code = secrets.token_hex(10)
        answer = {"access_token": token, "token_type": "bearer", "refresh_token": refresh}
        if expires_in is not None:
            answer |= {"expires_in": expires_in, "refresh_token_expires_in": 15_897_600}
        self.codes[code] = answer
        return code

    def token_of(self, login: str) -> str:
        return next(t for t, u in self.users.items() if u["login"] == login)

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    # Answering

    def _json(self, status: int, body: object) -> httpx.Response:
        return httpx.Response(status, json=body)

    def _token(self, request: httpx.Request) -> str | None:
        header = request.headers.get("authorization", "")
        return header.split(" ", 1)[1] if header.lower().startswith("token ") else None

    def _app_jwt_ok(self, request: httpx.Request) -> bool:
        header = request.headers.get("authorization", "")
        if not header.startswith("Bearer "):
            return False
        try:
            jwt.decode(header[7:], APP_PUBLIC_KEY, algorithms=["RS256"])
        except jwt.PyJWTError:
            return False
        return True

    def _visible(self, repo: FakeRepo, token: str | None) -> bool:
        if not repo.private:
            return True
        return token is not None and (token in repo.readers or token in self.installation_tokens)

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.down:
            return httpx.Response(503)
        if self.rate_limited_until is not None and request.url.host != "github.com":
            headers = {
                "x-ratelimit-limit": "60",
                "x-ratelimit-remaining": "0",
                "x-ratelimit-reset": str(self.rate_limited_until),
            }
            return httpx.Response(403, json={"message": "API rate limit exceeded"}, headers=headers)
        path = unquote(request.url.path)
        if request.url.host == "github.com":
            return self._web(request, path)
        token = self._token(request)
        if token and token.startswith("ghu_") and token not in self.users:
            return self._json(401, {"message": "Bad credentials"})

        if path == "/user":
            return self._json(200, self.users[token]) if token else self._json(401, {})
        if path == "/user/installations":
            installations = {r.installation_id for r in self.repos.values() if r.installation_id}
            return self._json(200, {"installations": [{"id": i} for i in sorted(installations)]})
        if match := re.fullmatch(r"/user/installations/(\d+)/repositories", path):
            found = [
                r.json()
                for r in self.repos.values()
                if r.installation_id == int(match[1]) and self._visible(r, token)
            ]
            return self._json(200, {"repositories": found})
        if match := re.fullmatch(r"/app/installations/(\d+)/access_tokens", path):
            if not self._app_jwt_ok(request):
                return self._json(401, {"message": "A JSON web token could not be decoded"})
            body = json.loads(request.content)
            repo_id = body["repository_ids"][0]
            if body.get("permissions") != {"contents": "read"}:
                return self._json(422, {"message": "unexpected permissions"})
            if not any(
                r.id == repo_id and r.installation_id == int(match[1]) for r in self.repos.values()
            ):
                return self._json(404, {"message": "Not Found"})
            issued = f"ghs_{secrets.token_hex(18)}"
            self.installation_tokens[issued] = repo_id
            return self._json(201, {"token": issued, "expires_at": "2026-12-23T12:00:00Z"})
        if path == "/installation/token" and request.method == "DELETE":
            self.revoked.append(token or "")
            self.installation_tokens.pop(token or "", None)
            return httpx.Response(204)
        if match := re.fullmatch(r"/applications/([^/]+)/grant", path):
            self.revoked.append(json.loads(request.content)["access_token"])
            return httpx.Response(204)

        match = re.fullmatch(r"/repos/([^/]+)/([^/]+)(/.*)?", path)
        if not match:
            return self._json(404, {"message": "Not Found"})
        repo = self.repos.get(f"{match[1]}/{match[2]}".lower())
        rest = match[3] or ""
        if repo is None:
            return httpx.Response(503)  # unknown to the fake: behave as if GitHub were down
        if rest == "/installation":
            if not self._app_jwt_ok(request):
                return self._json(401, {"message": "bad jwt"})
            if repo.installation_id is None:
                return self._json(404, {"message": "Not Found"})
            return self._json(200, {"id": repo.installation_id})
        if not self._visible(repo, token):
            return self._json(404, {"message": "Not Found"})
        if rest == "":
            return self._json(200, repo.json())
        if rest == "/branches":
            return self._json(
                200,
                [
                    {"name": n, "commit": {"sha": s}, "protected": n == repo.default_branch}
                    for n, s in repo.branches.items()
                ],
            )
        if rest.startswith("/commits/"):
            ref = rest.removeprefix("/commits/").removeprefix("refs/heads/")
            sha = repo.branches.get(ref) or (ref if ref in repo.branches.values() else None)
            if sha is None:
                return self._json(422, {"message": f"No commit found for SHA: {ref}"})
            return self._json(
                200,
                {
                    "sha": sha,
                    "html_url": f"https://github.com/{repo.full_name}/commit/{sha}",
                    "author": {"login": "octo"},
                    "commit": {
                        "message": f"Change on {ref}\n\nLonger body",
                        "author": {"name": "Octo Cat"},
                        "committer": {"date": "2026-12-20T10:00:00Z"},
                    },
                },
            )
        if rest.startswith("/contents"):
            folder = rest.removeprefix("/contents").strip("/")
            prefix = f"{folder}/" if folder else ""
            entries, seen = [], set()
            for name in repo.files:
                if not name.startswith(prefix):
                    continue
                head, _, tail = name[len(prefix) :].partition("/")
                if head in seen:
                    continue
                seen.add(head)
                kind = "dir" if tail else "file"
                entries.append(
                    {
                        "name": head,
                        "type": kind,
                        "size": len(repo.files[name]) if kind == "file" else 0,
                        "sha": base64.urlsafe_b64encode(name.encode()).decode(),
                    }
                )
            if not entries:
                return self._json(404, {"message": "Not Found"})
            return self._json(200, entries)
        if rest.startswith("/git/blobs/"):
            name = base64.urlsafe_b64decode(rest.removeprefix("/git/blobs/")).decode()
            content = base64.b64encode(repo.files[name].encode()).decode()
            return self._json(200, {"content": content, "encoding": "base64"})
        return self._json(404, {"message": "Not Found"})

    def _web(self, request: httpx.Request, path: str) -> httpx.Response:
        if path != "/login/oauth/access_token":
            return httpx.Response(404)
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        if (
            form.get("client_id") != self.client_id
            or form.get("client_secret") != self.client_secret
        ):
            return self._json(200, {"error": "incorrect_client_credentials"})
        if form.get("grant_type") == "refresh_token":
            login = self.refresh_tokens.pop(form.get("refresh_token", ""), None)
            if login is None:
                return self._json(200, {"error": "bad_refresh_token"})
            code = self.add_user(login)
            self.users.pop(self.token_of(login), None)  # the old access token stops working
            return self._json(200, self.codes.pop(code))
        answer = self.codes.pop(form.get("code", ""), None)
        if answer is None:
            return self._json(200, {"error": "bad_verification_code"})
        return self._json(200, answer)
