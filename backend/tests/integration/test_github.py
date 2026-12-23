"""GitHub App integration against the fake GitHub (see tests/github_fake.py)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import jwt
from sqlalchemy import select

from app.core.config import get_settings
from app.core.crypto import SecretBox
from app.models import AuditEvent, GitHubAccount
from app.services.github import GitHubClient, parse_repository_url
from tests.conftest import github_settings, project_body
from tests.github_fake import APP_PUBLIC_KEY


def connect(client, github, login="octo") -> str:
    """Link the client's account to a GitHub user. Returns the user's access token."""
    code = github.add_user(login)
    started = client.post("/api/github/connect", json={"next": "/projects/new"})
    assert started.status_code == 200, started.text
    state = parse_qs(urlsplit(started.json()["authorize_url"]).query)["state"][0]
    back = client.get(
        "/api/github/callback", params={"code": code, "state": state}, follow_redirects=False
    )
    assert back.status_code == 303
    assert back.headers["location"] == "/projects/new?github=connected"
    return github.token_of(login)


def test_status_without_a_github_app(client):
    status = client.get("/api/github/status").json()
    assert status == {"configured": False, "connected": False, "login": None, "install_url": None}
    assert client.post("/api/github/connect", json={}).json()["error"]["code"] == (
        "github_not_configured"
    )
    assert client.get("/api/platform/info").json()["github_configured"] is False


def test_authorize_url_and_state(client, github_app):
    response = client.post("/api/github/connect", json={"next": "https://evil.example/"})
    url = urlsplit(response.json()["authorize_url"])
    assert f"{url.scheme}://{url.netloc}{url.path}" == "https://github.com/login/oauth/authorize"
    query = parse_qs(url.query)
    assert query["client_id"] == ["Iv1.test"]
    assert query["redirect_uri"] == ["http://localhost:3000/api/github/callback"]
    claims = jwt.decode(
        query["state"][0],
        get_settings().jwt_secret.get_secret_value(),
        algorithms=["HS256"],
        audience="pweb-github-oauth",
    )
    assert claims["next"] == "/settings/account"  # other sites are never a destination
    cookie = response.headers["set-cookie"]
    assert "pweb_github_state=" in cookie and "HttpOnly" in cookie and "Path=/api/github" in cookie


def test_linking_stores_tokens_encrypted(client, github_app, db):
    token = connect(client, github_app)
    status = client.get("/api/github/status").json()
    assert (status["connected"], status["login"]) == (True, "octo")
    assert status["install_url"] == "https://github.com/apps/pweb-test/installations/new"

    account = db.scalar(select(GitHubAccount))
    assert token.encode() not in account.tokens_encrypted
    assert account.access_expires_at > datetime.now(UTC)
    box = SecretBox.from_settings(get_settings())
    assert token in box.decrypt(
        account.tokens_encrypted, account.encryption_key_id, account.encryption_context
    )
    actions = set(db.scalars(select(AuditEvent.action)))
    assert "github.connected" in actions
    # No password was ever involved: GitHub only saw the OAuth exchange.
    exchange = next(r for r in github_app.requests if r.url.path == "/login/oauth/access_token")
    assert b"password" not in exchange.content


def test_callback_refuses_a_state_from_another_account(client, other, github_app):
    code = github_app.add_user("mallory")
    state = parse_qs(
        urlsplit(other.post("/api/github/connect", json={}).json()["authorize_url"]).query
    )["state"][0]
    back = client.get(
        "/api/github/callback", params={"code": code, "state": state}, follow_redirects=False
    )
    assert back.headers["location"] == "/settings/account?github=error&reason=bad_state"
    assert client.get("/api/github/status").json()["connected"] is False


def test_callback_needs_the_browser_that_started(client, github_app):
    code = github_app.add_user("octo")
    started = client.post("/api/github/connect", json={})
    state = parse_qs(urlsplit(started.json()["authorize_url"]).query)["state"][0]
    client.cookies.delete("pweb_github_state", path="/api/github")
    back = client.get(
        "/api/github/callback", params={"code": code, "state": state}, follow_redirects=False
    )
    assert "reason=bad_state" in back.headers["location"]


def _state(client, next_path: str | None = None) -> str:
    started = client.post("/api/github/connect", json={"next": next_path})
    return parse_qs(urlsplit(started.json()["authorize_url"]).query)["state"][0]


def test_callback_reports_a_denied_or_bad_code(client, github_app):
    params = {"error": "access_denied", "state": _state(client, "/projects/new")}
    denied = client.get("/api/github/callback", params=params, follow_redirects=False)
    assert denied.headers["location"] == "/projects/new?github=error&reason=denied"
    params = {"code": "not-a-real-code", "state": _state(client, "/projects/new")}
    bad = client.get("/api/github/callback", params=params, follow_redirects=False)
    assert bad.headers["location"] == "/projects/new?github=error&reason=github_denied"


def test_anonymous_callback_goes_to_login(anonymous, github_app):
    params = {"code": "x", "state": "y"}
    back = anonymous.get("/api/github/callback", params=params, follow_redirects=False)
    assert back.headers["location"].startswith("/login")


def test_expired_user_token_is_refreshed(client, github_app, db):
    old = connect(client, github_app)
    account = db.scalar(select(GitHubAccount))
    account.access_expires_at = datetime.now(UTC) - timedelta(minutes=1)
    db.commit()
    assert client.get("/api/github/repositories").status_code == 200
    renewed = github_app.token_of("octo")
    assert renewed != old and old not in github_app.users  # GitHub retired the old token
    db.refresh(account)
    assert account.access_expires_at > datetime.now(UTC)
    refreshes = [
        r
        for r in github_app.requests
        if r.url.path == "/login/oauth/access_token" and b"refresh_token" in r.content
    ]
    assert len(refreshes) == 1


def test_repository_list_and_search(client, github_app):
    token = connect(client, github_app)
    for name in ("shop", "docs", "shop-admin"):
        github_app.add_repo(
            "octo", name, installation_id=77, private=name != "docs", readers={token}
        )
    github_app.add_repo("someone", "hidden", installation_id=88, private=True)
    page = client.get("/api/github/repositories").json()
    assert page["total"] == 3
    assert {r["full_name"] for r in page["items"]} == {"octo/shop", "octo/docs", "octo/shop-admin"}
    found = client.get("/api/github/repositories", params={"query": "SHOP"}).json()
    assert {r["name"] for r in found["items"]} == {"shop", "shop-admin"}
    assert all(r["installation_id"] == 77 for r in found["items"])


def test_repository_list_needs_a_connection(client, github_app):
    assert client.get("/api/github/repositories").json()["error"]["code"] == "github_reconnect"


def test_public_branches_and_commits_work_without_connecting(client, github):
    github.add_repo("acme", "site", branches={"main": "a" * 40, "feature/x": "b" * 40})
    branches = client.get("/api/github/repositories/acme/site/branches").json()
    assert {b["name"] for b in branches} == {"main", "feature/x"}
    assert (
        client.get("/api/github/repositories/acme/site/branches", params={"query": "feat"}).json()[
            0
        ]["sha"]
        == "b" * 40
    )
    commit = client.get("/api/github/repositories/acme/site/commit", params={"ref": "main"}).json()
    assert commit == {
        "sha": "a" * 40,
        "message": "Change on main",
        "author": "octo",
        "committed_at": "2026-12-20T10:00:00Z",
        "url": f"https://github.com/acme/site/commit/{'a' * 40}",
    }
    assert client.get("/api/github/repositories/acme/../branches").status_code == 404
    github.add_repo("acme", "secret", private=True)
    assert client.get("/api/github/repositories/acme/secret/branches").status_code == 404


def test_detection_preview_reads_files_through_the_api(client, github):
    github.add_repo(
        "acme",
        "web",
        files={
            "package.json": (
                '{"scripts": {"build": "vite build"}, "devDependencies": {"vite": "1", "vue": "3"}}'
            ),
            "package-lock.json": "{}",
            "src/main.js": "",
            "apps/site/index.html": "<h1>hi</h1>",
        },
    )
    preview = client.post("/api/github/detect", json={"url": "https://github.com/acme/web"}).json()
    assert (preview["framework"], preview["framework_label"]) == ("vue", "Vite + Vue")
    assert preview["install_command"] == "npm ci" and preview["output_directory"] == "dist"
    assert preview["commit"]["sha"] == "a" * 40
    static = client.post(
        "/api/github/detect",
        json={"url": "https://github.com/acme/web", "root_directory": "apps/site"},
    ).json()
    assert static["framework"] == "static"
    other_host = client.post("/api/github/detect", json={"url": "https://gitlab.com/a/b"})
    assert other_host.json()["error"]["code"] == "preview_unavailable"


def test_public_repository_is_confirmed_when_connected(client, github):
    github.add_repo("acme", "storefront")
    project = client.post("/api/projects", json=project_body()).json()
    repo = project["repository"]
    assert (repo["full_name"], repo["is_private"], repo["github_app_access"]) == (
        "acme/storefront",
        False,
        False,
    )


def test_unknown_repository_is_refused_when_github_answers(client, github):
    github.add_repo("acme", "secret", private=True)
    response = client.post(
        "/api/projects", json=project_body(repository={"url": "https://github.com/acme/secret"})
    )
    assert response.json()["error"]["code"] == "repository_not_found"


def test_private_repository_needs_the_app_installed(client, github_app):
    token = connect(client, github_app)
    github_app.add_repo("octo", "private-site", private=True, readers={token})
    body = project_body(repository={"url": "https://github.com/octo/private-site"})
    assert client.post("/api/projects", json=body).json()["error"]["code"] == "app_not_installed"

    github_app.repos["octo/private-site"].installation_id = 77
    project = client.post("/api/projects", json=body).json()
    assert project["repository"]["is_private"] is True
    assert project["repository"]["github_app_access"] is True


def test_private_repository_of_someone_else_cannot_be_attached(client, other, github_app):
    connect(client, github_app, "octo")
    github_app.add_repo("victim", "payroll", private=True, installation_id=99)
    body = project_body(repository={"url": "https://github.com/victim/payroll"})
    assert client.post("/api/projects", json=body).json()["error"]["code"] == (
        "repository_not_found"
    )
    # Not connected at all: the repository is not visible either.
    assert other.post("/api/projects", json=body).json()["error"]["code"] == (
        "repository_not_found"
    )


def test_deploying_a_private_repository_checks_access_again(client, github_app):
    token = connect(client, github_app)
    repo = github_app.add_repo(
        "octo",
        "app",
        private=True,
        installation_id=77,
        readers={token},
        branches={"main": "c" * 40},
    )
    body = project_body(name="Octo app", repository={"url": "https://github.com/octo/app"})
    slug = client.post("/api/projects", json=body).json()["slug"]
    deployed = client.post("/api/deployments", json={"project": slug})
    assert deployed.status_code == 201, deployed.text
    assert deployed.json()["commit_sha"] == "c" * 40
    assert deployed.json()["commit_message"] == "Change on main"
    client.post(f"/api/deployments/{deployed.json()['id']}/cancel")

    missing = client.post("/api/deployments", json={"project": slug, "branch": "nope"})
    assert missing.json()["error"]["code"] == "branch_not_found"
    assert missing.json()["error"]["fields"]["branch"]

    repo.readers.clear()  # access was taken away on GitHub
    lost = client.post("/api/deployments", json={"project": slug})
    assert lost.json()["error"]["code"] == "branch_not_found"

    client.delete("/api/github/connection")
    assert client.post("/api/deployments", json={"project": slug}).json()["error"]["code"] == (
        "github_reconnect"
    )


def test_private_deploy_fails_closed_when_github_is_down(client, github_app):
    token = connect(client, github_app)
    github_app.add_repo("octo", "app", private=True, installation_id=77, readers={token})
    body = project_body(name="Octo app", repository={"url": "https://github.com/octo/app"})
    slug = client.post("/api/projects", json=body).json()["slug"]
    github_app.down = True
    response = client.post("/api/deployments", json={"project": slug})
    assert response.status_code == 503 and response.json()["error"]["code"] == "github_unavailable"


def test_public_deploy_still_queues_when_github_is_down(client, github, project):
    github.down = True
    response = client.post("/api/deployments", json={"project": "storefront"})
    assert response.status_code == 201
    assert response.json()["commit_sha"] is None  # the worker resolves it while cloning


def test_installation_tokens_are_scoped_and_revocable(github_app):
    repo = github_app.add_repo("octo", "app", private=True, installation_id=77)
    client = GitHubClient(github_settings(), transport=github_app.transport)
    issued = client.installation_token(77, repo.id)
    assert issued.token.startswith("ghs_")
    request = next(r for r in github_app.requests if r.url.path.endswith("/access_tokens"))
    claims = jwt.decode(request.headers["authorization"][7:], APP_PUBLIC_KEY, algorithms=["RS256"])
    assert claims["iss"] == "123" and claims["exp"] - claims["iat"] <= 600
    client.revoke_installation_token(issued.token)
    assert issued.token in github_app.revoked
    assert issued.token not in github_app.installation_tokens


def test_disconnecting_revokes_on_github(client, github_app, db):
    token = connect(client, github_app)
    assert client.delete("/api/github/connection").status_code == 204
    assert token in github_app.revoked
    assert db.scalar(select(GitHubAccount)) is None
    assert client.get("/api/github/status").json()["connected"] is False


def test_parse_repository_url():
    assert parse_repository_url("https://github.com/acme/site").full_name == "acme/site"
    assert parse_repository_url("https://github.com/acme/site.git").name == "site"
    for url in (
        "https://gitlab.com/acme/site",
        "https://github.com/acme",
        "https://github.com/acme/site/extra",
        "https://github.com/-bad/site",
    ):
        assert parse_repository_url(url) is None
