import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.core.crypto import SecretBox
from app.models import AuditEvent, EnvironmentVariable
from app.services.domains import LookupFailed, get_txt_lookup
from tests.conftest import project_body


def test_create_and_read(client, project):
    assert project["slug"] == "storefront"
    assert project["default_hostname"] == "storefront.pweb.localhost"
    assert project["repository"]["provider"] == "github"
    assert project["repository"]["url"] == "https://github.com/acme/storefront"
    assert project["is_live"] is False and project["is_fixture"] is False
    assert client.get("/api/projects/storefront").json() == project
    assert client.get("/api/projects").json() == [project]


def test_slugs_stay_unique_and_avoid_reserved_names(client, project):
    second = client.post("/api/projects", json=project_body()).json()
    assert second["slug"].startswith("storefront-")
    reserved = client.post("/api/projects", json=project_body(name="API")).json()
    assert reserved["slug"] == "api-app"


def test_update_keeps_the_slug(client, project):
    body = project_body(name="Shop", framework="astro", build_command="")
    body.pop("repository")
    updated = client.put("/api/projects/storefront", json=body).json()
    assert (updated["name"], updated["framework"]) == ("Shop", "astro")
    assert updated["build_command"] is None
    assert updated["slug"] == "storefront"


def test_invalid_build_settings(client):
    bad = project_body(output_directory="../../etc", node_version="12", framework="django")
    fields = client.post("/api/projects", json=bad).json()["error"]["fields"]
    assert set(fields) == {"output_directory", "node_version", "framework"}


def test_repository_can_be_replaced_and_removed(client, project):
    body = {"url": "https://gitlab.com/acme/shop", "default_branch": "release/1.0"}
    updated = client.put("/api/projects/storefront/repository", json=body).json()
    assert updated["repository"]["provider"] == "gitlab"
    assert updated["repository"]["default_branch"] == "release/1.0"
    assert client.delete("/api/projects/storefront/repository").status_code == 204
    assert client.get("/api/projects/storefront").json()["repository"] is None


def test_delete(client, project):
    assert client.delete("/api/projects/storefront").status_code == 204
    assert client.get("/api/projects/storefront").status_code == 404


ROUTES = [
    ("GET", "", None),
    ("PUT", "", {**project_body(), "repository": None}),
    ("DELETE", "", None),
    ("PUT", "/repository", {"url": "https://github.com/a/b"}),
    ("DELETE", "/repository", None),
    ("POST", "/deployments", {}),
    ("GET", "/variables", None),
    ("POST", "/variables", {"key": "A", "value": "b", "environment": "preview"}),
    ("GET", "/domains", None),
    ("POST", "/domains", {"hostname": "a.example.com"}),
]


@pytest.mark.parametrize(("method", "path", "body"), ROUTES)
def test_projects_are_private(other, anonymous, project, method, path, body):
    if body:
        body.pop("repository", None)
    url = f"/api/projects/storefront{path}"
    assert other.request(method, url, json=body).status_code == 404
    assert anonymous.request(method, url, json=body).status_code == 401


def test_variable_values_are_encrypted_and_never_returned(client, project, db):
    secret = "sk_live_do_not_leak"
    url = "/api/projects/storefront/variables"
    body = {"key": "API_KEY", "value": secret, "environment": "production"}
    created = client.post(url, json=body)
    assert created.status_code == 201
    replaced = client.put(f"{url}/{created.json()['id']}", json={"value": secret + "2"})
    listed = client.get(url)
    for response in (created, replaced, listed):
        assert secret not in response.text
        assert "value" not in response.text

    row = db.scalar(select(EnvironmentVariable))
    assert secret.encode() not in row.value_encrypted
    box = SecretBox.from_settings(get_settings())
    opened = box.decrypt(row.value_encrypted, row.encryption_key_id, row.encryption_context)
    assert opened == secret + "2"
    for event in db.scalars(select(AuditEvent)):
        assert secret not in event.summary + str(event.details)


def test_variable_rules(client, project):
    url = "/api/projects/storefront/variables"
    body = {"key": "API_KEY", "value": "1", "environment": "production"}
    created = client.post(url, json=body).json()
    assert client.post(url, json=body).status_code == 409
    assert client.post(url, json={**body, "environment": "preview"}).status_code == 201
    invalid = client.post(url, json={**body, "key": "1-BAD", "value": "hunter2\x00"})
    assert invalid.status_code == 422 and "hunter2" not in invalid.text
    assert client.delete(f"{url}/{created['id']}").status_code == 204
    assert [v["environment"] for v in client.get(url).json()] == ["preview"]


def test_variables_cannot_be_reached_through_another_project(client, project):
    body = {"key": "A", "value": "1", "environment": "production"}
    variable = client.post("/api/projects/storefront/variables", json=body).json()
    client.post("/api/projects", json=project_body(name="Second"))
    url = f"/api/projects/second/variables/{variable['id']}"
    assert client.delete(url).status_code == 404


def test_domain_verification(client, project):
    records: dict[str, list[str]] = {}
    client.app.dependency_overrides[get_txt_lookup] = lambda: lambda name: records.get(name, [])
    url = "/api/projects/storefront/domains"
    domain = client.post(url, json={"hostname": "Shop.Example.com"}).json()
    assert domain["hostname"] == "shop.example.com" and domain["status"] == "pending"
    assert domain["record_name"] == "_pweb.shop.example.com"

    checked = client.post(f"{url}/{domain['id']}/verify").json()
    assert checked["status"] == "pending" and checked["last_error"]

    records[domain["record_name"]] = ["unrelated", domain["record_value"]]
    verified = client.post(f"{url}/{domain['id']}/verify").json()
    assert verified["status"] == "verified" and verified["last_error"] is None
    assert client.post(url, json={"hostname": "shop.example.com"}).status_code == 409


def test_a_hostname_can_be_verified_only_once(client, other, project):
    other.post("/api/projects", json=project_body(name="Rival"))
    domains = []
    for session, slug in ((client, "storefront"), (other, "rival")):
        url = f"/api/projects/{slug}/domains"
        domain = session.post(url, json={"hostname": "shop.example.com"}).json()
        domains.append((session, f"{url}/{domain['id']}/verify", domain["record_value"]))
    values = [value for _, _, value in domains]
    client.app.dependency_overrides[get_txt_lookup] = lambda: lambda name: values
    assert domains[0][0].post(domains[0][1]).json()["status"] == "verified"
    rejected = domains[1][0].post(domains[1][1])
    assert rejected.json()["error"]["code"] == "domain_taken"


def test_dns_outage_is_not_reported_as_a_missing_record(client, project):
    def broken(name: str) -> list[str]:
        raise LookupFailed("timeout")

    client.app.dependency_overrides[get_txt_lookup] = lambda: broken
    url = "/api/projects/storefront/domains"
    domain = client.post(url, json={"hostname": "shop.example.com"}).json()
    assert client.post(f"{url}/{domain['id']}/verify").status_code == 502
    assert client.get(url).json()[0]["last_checked_at"] is None


def test_platform_addresses_cannot_be_claimed(client, project):
    from app.main import app

    settings = get_settings().model_copy(update={"sites_domain": "sites.example.com"})
    app.dependency_overrides[get_settings] = lambda: settings
    body = {"hostname": "victim.sites.example.com"}
    response = client.post("/api/projects/storefront/domains", json=body)
    assert response.json()["error"]["code"] == "reserved_domain"
