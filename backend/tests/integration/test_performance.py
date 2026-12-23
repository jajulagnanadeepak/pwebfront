"""The dashboard's main reads use a fixed number of SQL statements, however many projects and
deployments there are (no N+1 queries), and each list is paged."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import event

from app.db.session import get_engine
from tests.conftest import project_body


@contextmanager
def counting() -> Iterator[list[str]]:
    statements: list[str] = []

    def record(conn, cursor, statement, parameters, context, executemany) -> None:
        statements.append(statement)

    engine = get_engine()
    event.listen(engine, "before_cursor_execute", record)
    try:
        yield statements
    finally:
        event.remove(engine, "before_cursor_execute", record)


def make_projects(client, count: int) -> None:
    for index in range(count):
        body = project_body(name=f"Site {index}")
        assert client.post("/api/projects", json=body).status_code == 201
        slug = f"site-{index}"
        client.post(f"/api/projects/{slug}/deployments", json={})
        client.post(f"/api/projects/{slug}/deployments", json={"environment": "preview"})


def statements_for(client, path: str) -> int:
    with counting() as statements:
        response = client.get(path)
    assert response.status_code == 200, response.text
    return len(statements)


PATHS = ("/api/projects", "/api/deployments?limit=25", "/api/dashboard", "/api/analytics")


def make_projects_more(client) -> None:
    for index in range(2, 12):
        body = project_body(name=f"Site {index}")
        assert client.post("/api/projects", json=body).status_code == 201
        client.post(f"/api/projects/site-{index}/deployments", json={})


def test_reads_do_not_grow_with_the_number_of_projects(client):
    make_projects(client, 2)
    few = {path: statements_for(client, path) for path in PATHS}
    make_projects_more(client)
    many = {path: statements_for(client, path) for path in PATHS}
    assert many == few, (few, many)
    # And they stay small: the session check plus a handful of reads.
    assert max(many.values()) <= 8, many


def test_lists_are_paged(client):
    make_projects(client, 3)
    page = client.get("/api/deployments", params={"limit": 2}).json()
    assert len(page["items"]) == 2 and page["total"] == 6
    assert client.get("/api/deployments", params={"limit": 101}).status_code == 422
    assert client.get("/api/admin/audit", params={"limit": 101}).status_code == 422
    logs = client.get(f"/api/deployments/{page['items'][0]['id']}/logs", params={"limit": 1001})
    assert logs.status_code == 422
