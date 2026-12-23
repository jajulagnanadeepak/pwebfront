import uuid

from sqlalchemy import select

from app.models import User
from app.services import fixtures
from tests.conftest import project_body

URL = "/api/projects/storefront/deployments"


def test_queue_records_a_request_and_invents_nothing(client, project):
    deployment = client.post(URL, json={}).json()
    assert deployment["status"] == "queued" and deployment["number"] == 1
    assert deployment["branch"] == "main" and deployment["environment"] == "production"
    assert deployment["started_at"] is None and deployment["is_live"] is False
    detail = client.get(f"/api/deployments/{deployment['id']}").json()
    assert detail["log_line_count"] == 0 and detail["artifacts"] == []
    logs = client.get(f"/api/deployments/{deployment['id']}/logs").json()
    assert logs == {"lines": [], "next_after": None, "status": "queued"}


def test_one_waiting_deployment_per_environment(client, project):
    client.post(URL, json={})
    assert client.post(URL, json={}).json()["error"]["code"] == "already_queued"
    preview = client.post(URL, json={"environment": "preview", "branch": "feature/x"}).json()
    assert preview["number"] == 2 and preview["branch"] == "feature/x"


def test_cancel(client, project):
    deployment = client.post(URL, json={}).json()
    url = f"/api/deployments/{deployment['id']}/cancel"
    assert client.post(url).json()["status"] == "cancelled"
    assert client.post(url).json()["error"]["code"] == "not_cancellable"
    assert client.post(URL, json={}).json()["number"] == 2


def test_repository_is_required(client):
    client.post("/api/projects", json=project_body(repository=None))
    assert client.post(URL, json={}).json()["error"]["code"] == "repository_required"


def test_deployments_are_private(client, other, project):
    deployment = client.post(URL, json={}).json()
    base = f"/api/deployments/{deployment['id']}"
    for method, path in (("GET", ""), ("GET", "/logs"), ("GET", "/logs.txt"), ("POST", "/cancel")):
        assert other.request(method, base + path).status_code == 404
    assert other.get("/api/deployments").json() == {"items": [], "total": 0}
    assert client.get(f"/api/deployments/{uuid.uuid4()}").status_code == 404


def test_history_filters_and_pages(client, project):
    client.post(URL, json={})
    client.post(URL, json={"environment": "preview"})
    page = client.get("/api/deployments", params={"limit": 1}).json()
    assert page["total"] == 2 and page["items"][0]["number"] == 2
    page = client.get("/api/deployments", params={"limit": 1, "offset": 1}).json()
    assert page["items"][0]["number"] == 1
    params = {"environment": "preview", "status": "queued", "project": "storefront"}
    assert client.get("/api/deployments", params=params).json()["total"] == 1
    assert client.get("/api/deployments", params={"status": "failed"}).json()["total"] == 0
    assert client.get("/api/deployments", params={"limit": 101}).status_code == 422


def test_empty_dashboard_and_analytics(client):
    dashboard = client.get("/api/dashboard").json()
    assert set(dashboard["stats"].values()) == {0}
    analytics = client.get("/api/analytics").json()
    assert analytics["success_rate"] is None and analytics["median_seconds"] is None
    assert len(analytics["daily"]) == 30


def test_fixtures_are_labelled_counted_and_removable(client, other, project, db):
    user = db.scalar(select(User).where(User.email == "owner@example.com"))
    assert fixtures.seed(db, user) == 3
    assert fixtures.seed(db, user) == 3

    stats = client.get("/api/dashboard").json()["stats"]
    assert (stats["total_projects"], stats["fixture_projects"]) == (4, 3)
    # Sample builds have no files, so the hosting agent serves none of them.
    assert stats["running_websites"] == 0
    assert stats["successful_deployments"] + stats["failed_deployments"] == 68
    assert set(other.get("/api/dashboard").json()["stats"].values()) == {0}

    projects = client.get("/api/projects").json()
    assert sorted(p["is_fixture"] for p in projects) == [False, True, True, True]
    assert max(len(p["recent_builds"]) for p in projects) == 24
    numbers = [b["number"] for b in projects[0]["recent_builds"]]
    assert numbers == sorted(numbers, reverse=True)

    analytics = client.get("/api/analytics", params={"days": 90}).json()
    assert analytics["succeeded"] == stats["successful_deployments"]
    assert sum(day["failed"] for day in analytics["daily"]) == analytics["failed"]
    assert len(analytics["projects"]) == 3

    assert fixtures.unseed(db, user) == 3
    assert [p["slug"] for p in client.get("/api/projects").json()] == ["storefront"]


def test_log_paging_and_download(client, db):
    fixtures.seed(db, db.scalar(select(User)))
    newest = client.get("/api/deployments").json()["items"][0]
    base = f"/api/deployments/{newest['id']}"
    total = client.get(base).json()["log_line_count"]
    seen, after = [], -1
    while after is not None:
        page = client.get(f"{base}/logs", params={"after": after, "limit": 3}).json()
        seen += [line["sequence"] for line in page["lines"]]
        after = page["next_after"]
    assert seen == list(range(total))
    download = client.get(f"{base}/logs.txt")
    assert "attachment" in download.headers["content-disposition"]
    assert len(download.text.splitlines()) == total
    assert "No build ran" in download.text
