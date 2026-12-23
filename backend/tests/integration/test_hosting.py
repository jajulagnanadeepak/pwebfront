"""Hosting through the API, the database and the real hosting agent, on real files.

Builds are finished with tests.hosting_helpers.finish_build (what the worker does on success);
real Docker builds that end up served are in tests/engine/test_hosting_e2e.py.
"""

from __future__ import annotations

import json
import os
import shutil
import threading
import uuid

import pytest
from sqlalchemy import func, select, update

from app.core.config import get_settings
from app.db.session import get_sessionmaker
from app.hosting.agent import Agent
from app.hosting.gateway import router_name
from app.models import AuditEvent, Deployment, DeploymentArtifact, Domain
from app.models.enums import DeploymentStatus, ReleaseStatus
from tests.conftest import project_body
from tests.hosting_helpers import deploy, finish_build, needs_symlinks, served, site

pytestmark = needs_symlinks

PRODUCTION = "storefront.pweb.localhost"


@pytest.fixture
def settings():
    return get_settings()


@pytest.fixture
def agent(settings):
    """A hosting agent over this test's own, empty site and route folders."""
    for folder in (settings.sites_dir, settings.routes_dir):
        if folder.exists():
            for current, folders, _ in os.walk(folder):
                for name in folders:
                    os.chmod(os.path.join(current, name), 0o755)
            shutil.rmtree(folder)
        folder.mkdir(parents=True)
    return Agent(settings, get_sessionmaker(), agent_id="test-agent")


def routes_file(settings) -> dict:
    return json.loads((settings.routes_dir / "sites.yml").read_text())


def hosting(client, slug="storefront") -> dict:
    response = client.get(f"/api/projects/{slug}/hosting")
    assert response.status_code == 200, response.text
    return response.json()


def live_number(client, slug="storefront") -> int | None:
    live = hosting(client, slug)["live"]
    return live["number"] if live else None


# Publishing and going live


def test_a_successful_build_goes_live_at_its_addresses(client, project, agent, settings):
    first = deploy(client, "storefront", site("version one"))
    report = agent.reconcile()
    assert report.unpacked == report.activated == [uuid.UUID(first["id"])]

    assert served(settings, PRODUCTION) == "<h1>version one</h1>"
    assert served(settings, "storefront--1.pweb.localhost") == "<h1>version one</h1>"
    view = hosting(client)
    assert view["production_url"] == f"https://{PRODUCTION}"
    assert view["production_http_url"] == f"http://{PRODUCTION}"
    assert view["live"]["number"] == 1 and view["live"]["is_live"] is True
    assert view["live"]["url"] == "https://storefront--1.pweb.localhost"
    assert {r["hostname"]: r["kind"] for r in view["routes"]} == {
        PRODUCTION: "production",
        "storefront--1.pweb.localhost": "deployment",
    }
    assert view["history"][0]["action"] == "hosting.activated"

    # Traefik routes both addresses on HTTP and HTTPS, with a local certificate each.
    routers = routes_file(settings)["http"]["routers"]
    assert routers[router_name(PRODUCTION)]["rule"] == f"Host(`{PRODUCTION}`)"
    assert routers[router_name(PRODUCTION) + "-tls"]["entryPoints"] == ["websecure"]
    certificates = routes_file(settings)["tls"]["certificates"]
    assert len(certificates) == 2
    assert (settings.routes_dir / "certs" / f"{PRODUCTION}.crt").is_file()

    detail = client.get(f"/api/deployments/{first['id']}").json()
    assert detail["release_status"] == "available" and detail["is_published"] is True
    assert client.get("/api/projects/storefront").json()["live_deployment"]["number"] == 1


def test_new_builds_replace_the_live_one_and_old_ones_stay_for_rollback(
    client, project, agent, settings
):
    for number in (1, 2, 3):
        deploy(client, "storefront", site(f"v{number}"))
        agent.reconcile()
        assert served(settings, PRODUCTION) == f"<h1>v{number}</h1>"
    for number in (1, 2, 3):
        assert served(settings, f"storefront--{number}.pweb.localhost") == f"<h1>v{number}</h1>"
    assert live_number(client) == 3


def test_a_failed_build_never_replaces_the_working_site(client, project, agent, settings):
    deploy(client, "storefront", site("working"))
    agent.reconcile()
    failed = deploy(client, "storefront", status=DeploymentStatus.FAILED)
    report = agent.reconcile()
    assert report.unpacked == [] and report.activated == []
    assert served(settings, PRODUCTION) == "<h1>working</h1>"
    assert client.get(f"/api/deployments/{failed['id']}").json()["release_status"] is None
    response = client.post(f"/api/deployments/{failed['id']}/activate")
    assert response.status_code == 409 and response.json()["error"]["code"] == "not_ready"


def test_a_build_whose_files_are_bad_never_goes_live(client, project, agent, settings):
    deploy(client, "storefront", site("working"))
    agent.reconcile()
    broken = deploy(client, "storefront", archive=b"not a tarball")
    report = agent.reconcile()
    assert len(report.failed) == 1
    assert served(settings, PRODUCTION) == "<h1>working</h1>"
    detail = client.get(f"/api/deployments/{broken['id']}").json()
    assert (
        detail["release_status"] == "failed" and "not a readable archive" in detail["release_error"]
    )
    assert client.post(f"/api/deployments/{broken['id']}/activate").status_code == 409


def test_a_tampered_artifact_is_refused(client, project, agent, settings):
    body = deploy(client, "storefront", site("original"))
    with get_sessionmaker()() as db:
        path = db.scalar(select(DeploymentArtifact.storage_path))
    (settings.artifacts_dir / path).write_bytes(b"tampered")
    agent.reconcile()
    detail = client.get(f"/api/deployments/{body['id']}").json()
    assert detail["release_status"] == "failed" and "checksum" in detail["release_error"]
    assert served(settings, PRODUCTION) is None


def test_an_older_build_that_finishes_last_does_not_go_live(client, project, agent, settings):
    older = client.post("/api/projects/storefront/deployments", json={}).json()
    # The first one is building; a second request queues behind it.
    with get_sessionmaker()() as db:
        db.execute(
            update(Deployment)
            .where(Deployment.id == older["id"])
            .values(status=DeploymentStatus.BUILDING)
        )
        db.commit()
    newer = deploy(client, "storefront", site("newer"))
    agent.reconcile()
    finish_build(older["id"], site("older"))
    agent.reconcile()
    assert (older["number"], newer["number"]) == (1, 2)
    assert served(settings, PRODUCTION) == "<h1>newer</h1>"
    assert served(settings, "storefront--1.pweb.localhost") == "<h1>older</h1>"


def test_preview_deployments_get_their_own_address_only(client, project, agent, settings):
    deploy(client, "storefront", site("production"))
    preview = deploy(client, "storefront", site("preview"), environment="preview")
    agent.reconcile()
    assert served(settings, PRODUCTION) == "<h1>production</h1>"
    assert served(settings, "storefront--2.pweb.localhost") == "<h1>preview</h1>"
    response = client.post(f"/api/deployments/{preview['id']}/activate")
    assert response.status_code == 409 and response.json()["error"]["code"] == "preview_deployment"


# Switching, rolling back, unpublishing


def test_rollback_switches_atomically_and_pauses_automatic_publishing(
    client, project, agent, settings
):
    first = deploy(client, "storefront", site("v1"))
    deploy(client, "storefront", site("v2"))
    agent.reconcile()

    response = client.post(f"/api/deployments/{first['id']}/activate")
    assert response.status_code == 200 and response.json()["is_live"] is True
    agent.reconcile()
    assert served(settings, PRODUCTION) == "<h1>v1</h1>"
    view = hosting(client)
    assert view["auto_publish"] is False
    assert view["history"][0]["action"] == "hosting.rolled_back"
    assert "from 2" in view["history"][0]["summary"]

    # While paused, a new build is published at its own address but does not go live.
    deploy(client, "storefront", site("v3"))
    agent.reconcile()
    assert served(settings, PRODUCTION) == "<h1>v1</h1>"
    assert served(settings, "storefront--3.pweb.localhost") == "<h1>v3</h1>"

    # Promoting the newest one by hand switches again; activating the live one changes nothing.
    third = client.get("/api/deployments?project=storefront").json()["items"][0]
    assert client.post(f"/api/deployments/{third['id']}/activate").status_code == 200
    assert client.post(f"/api/deployments/{third['id']}/activate").status_code == 200
    agent.reconcile()
    assert served(settings, PRODUCTION) == "<h1>v3</h1>"
    with get_sessionmaker()() as db:
        assert db.scalar(select(func.count()).where(Deployment.is_live.is_(True))) == 1


def test_concurrent_activations_leave_exactly_one_live(client, project, agent, settings):
    ids = [deploy(client, "storefront", site(f"v{n}"))["id"] for n in range(1, 6)]
    agent.reconcile()
    errors: list[int] = []

    def activate(deployment_id: str) -> None:
        from fastapi.testclient import TestClient

        from app.main import app

        caller = TestClient(app, cookies=client.cookies)
        status = caller.post(f"/api/deployments/{deployment_id}/activate").status_code
        if status != 200:
            errors.append(status)

    threads = [threading.Thread(target=activate, args=(i,)) for i in ids * 2]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    with get_sessionmaker()() as db:
        assert db.scalar(select(func.count()).where(Deployment.is_live.is_(True))) == 1
    agent.reconcile()
    assert served(settings, PRODUCTION) == f"<h1>v{live_number(client)}</h1>"


def test_the_live_deployment_cannot_be_unpublished_or_deleted(client, project, agent, settings):
    live = deploy(client, "storefront", site("live"))
    agent.reconcile()
    for request in (
        client.post(f"/api/deployments/{live['id']}/unpublish"),
        client.delete(f"/api/deployments/{live['id']}/artifact"),
    ):
        assert request.status_code == 409 and request.json()["error"]["code"] == "deployment_live"
    agent.reconcile()
    assert served(settings, PRODUCTION) == "<h1>live</h1>"
    with get_sessionmaker()() as db:
        assert db.scalar(select(func.count()).select_from(DeploymentArtifact)) == 1


def test_unpublish_publish_and_delete_files(client, project, agent, settings):
    old = deploy(client, "storefront", site("old"))
    deploy(client, "storefront", site("new"))
    agent.reconcile()
    old_host = "storefront--1.pweb.localhost"

    assert client.post(f"/api/deployments/{old['id']}/unpublish").json()["is_published"] is False
    agent.reconcile()
    assert served(settings, old_host) is None
    assert client.post(f"/api/deployments/{old['id']}/publish").json()["is_published"] is True
    agent.reconcile()
    assert served(settings, old_host) == "<h1>old</h1>"

    assert client.delete(f"/api/deployments/{old['id']}/artifact").status_code == 204
    agent.reconcile()
    detail = client.get(f"/api/deployments/{old['id']}").json()
    assert detail["release_status"] == "removed" and detail["artifacts"] == []
    assert served(settings, old_host) is None
    assert not agent.store.has_release(uuid.UUID(old["id"]))
    assert not list((settings.artifacts_dir / project["id"]).glob(f"{old['id']}.*"))
    response = client.post(f"/api/deployments/{old['id']}/publish")
    assert response.status_code == 409 and response.json()["error"]["code"] == "artifact_missing"
    response = client.post(f"/api/deployments/{old['id']}/activate")
    assert response.json()["error"]["code"] == "release_not_available"
    assert served(settings, PRODUCTION) == "<h1>new</h1>"


def test_take_offline_and_back(client, project, agent, settings):
    body = deploy(client, "storefront", site("site"))
    agent.reconcile()
    view = client.post("/api/projects/storefront/hosting/offline").json()
    assert view["live"] is None
    agent.reconcile()
    assert served(settings, PRODUCTION) is None
    assert served(settings, "storefront--1.pweb.localhost") == "<h1>site</h1>"
    assert router_name(PRODUCTION) not in routes_file(settings)["http"]["routers"]
    assert client.post(f"/api/deployments/{body['id']}/activate").status_code == 200
    agent.reconcile()
    assert served(settings, PRODUCTION) == "<h1>site</h1>"


# Configuration and domains


def test_subdomain_changes_move_the_site(client, project, agent, settings, sign_up):
    deploy(client, "storefront", site("shop"))
    agent.reconcile()
    response = client.patch("/api/projects/storefront/hosting", json={"subdomain": "My-Shop"})
    assert response.status_code == 200 and response.json()["subdomain"] == "my-shop"
    agent.reconcile()
    assert served(settings, "my-shop.pweb.localhost") == "<h1>shop</h1>"
    assert served(settings, "my-shop--1.pweb.localhost") == "<h1>shop</h1>"
    assert served(settings, PRODUCTION) is None
    assert (
        client.get("/api/projects/storefront").json()["production_url"]
        == "https://my-shop.pweb.localhost"
    )

    other = sign_up("second@example.com")
    other.post("/api/projects", json=project_body(name="Blog"))
    taken = other.patch("/api/projects/blog/hosting", json={"subdomain": "my-shop"})
    assert taken.status_code == 409 and taken.json()["error"]["fields"]["subdomain"]
    for bad in ("api", "a--b", "-x", "x" * 51, "has space", "ünï"):
        response = other.patch("/api/projects/blog/hosting", json={"subdomain": bad})
        assert response.status_code == 422, bad


def test_verified_custom_domains_serve_the_live_deployment(client, project, agent, settings, db):
    deploy(client, "storefront", site("shop"))
    added = client.post("/api/projects/storefront/domains", json={"hostname": "www.example.com"})
    agent.reconcile()
    assert served(settings, "www.example.com") is None  # Not verified yet.
    db.execute(update(Domain).values(status="verified"))
    db.commit()
    agent.reconcile()
    assert added.status_code == 201
    assert served(settings, "www.example.com") == "<h1>shop</h1>"
    assert router_name("www.example.com") in routes_file(settings)["http"]["routers"]
    # Certificates for public domains need ACME, which is not built: none from the local CA.
    assert not (settings.routes_dir / "certs" / "www.example.com.crt").exists()


def test_spa_fallback_is_a_route_setting(client, project, agent, settings):
    deploy(client, "storefront", site("app"))
    agent.reconcile()
    router = router_name(PRODUCTION)
    assert routes_file(settings)["http"]["routers"][router]["middlewares"] == ["pweb-files@file"]
    client.patch("/api/projects/storefront/hosting", json={"spa_fallback": True})
    agent.reconcile()
    assert routes_file(settings)["http"]["routers"][router]["middlewares"] == ["pweb-spa@file"]


def test_multiple_projects_are_served_side_by_side(client, agent, settings):
    for name in ("Alpha", "Beta", "Gamma"):
        assert client.post("/api/projects", json=project_body(name=name)).status_code == 201
        deploy(client, name.lower(), site(name))
    agent.reconcile()
    for name in ("Alpha", "Beta", "Gamma"):
        assert served(settings, f"{name.lower()}.pweb.localhost") == f"<h1>{name}</h1>"
    assert len(agent.store.linked()) == 6


# Reliability


def test_files_survive_a_restart_and_are_restored_if_lost(client, project, agent, settings):
    body = deploy(client, "storefront", site("durable"))
    agent.reconcile()
    # A new agent process (a restart) finds everything as it was and changes nothing.
    restarted = Agent(settings, get_sessionmaker(), agent_id="restarted")
    report = restarted.reconcile()
    assert not (report.unpacked or report.links_changed or report.routes_written)
    assert report.certificates_issued == 0

    # A lost release is unpacked again from its artifact.
    agent.store.remove_release(uuid.UUID(body["id"]))
    assert served(settings, PRODUCTION) is None
    report = restarted.reconcile()
    assert report.repaired == [uuid.UUID(body["id"])]
    assert served(settings, PRODUCTION) == "<h1>durable</h1>"


def test_retention_bounds_disk_use_but_never_touches_the_live_deployment(client, project, settings):
    limited = settings.model_copy(update={"hosting_keep_releases": 2, "artifact_keep": 3})
    agent = Agent(limited, get_sessionmaker(), agent_id="retention")
    agent.store.ensure()
    first = deploy(client, "storefront", site("v1"))
    agent.reconcile()
    client.patch("/api/projects/storefront/hosting", json={"auto_publish": False})
    for number in range(2, 7):
        deploy(client, "storefront", site(f"v{number}"))
        agent.reconcile()
    agent.reconcile()
    with get_sessionmaker()() as db:
        rows = {
            row.number: (row.release_status, row.is_published, len(row.artifacts))
            for row in db.scalars(select(Deployment))
        }
    # 1 is live: kept whatever its age. Of the rest, the newest 2 releases stay published
    # and the newest 3 artifacts stay stored.
    assert rows[1] == (ReleaseStatus.AVAILABLE, True, 1)
    assert rows[6][:2] == rows[5][:2] == (ReleaseStatus.AVAILABLE, True)
    assert rows[4] == (ReleaseStatus.REMOVED, False, 1)
    assert rows[3] == rows[2] == (ReleaseStatus.REMOVED, False, 0)
    assert served(limited, PRODUCTION) == "<h1>v1</h1>"
    assert agent.store.release_ids() == {
        uuid.UUID(str(i))
        for i in [
            first["id"],
            *[d["id"] for d in client.get("/api/deployments").json()["items"][:2]],
        ]
    }
    with get_sessionmaker()() as db:
        assert db.scalar(select(func.count()).where(AuditEvent.action == "hosting.cleanup")) >= 1


def test_deleting_a_project_takes_its_sites_down(client, project, agent, settings):
    deploy(client, "storefront", site("doomed"))
    client.post("/api/projects", json=project_body(name="Keeper"))
    deploy(client, "keeper", site("keeper"))
    agent.reconcile()
    assert client.delete("/api/projects/storefront").status_code == 204
    agent.reconcile()
    assert served(settings, PRODUCTION) is None
    assert served(settings, "storefront--1.pweb.localhost") is None
    assert served(settings, "keeper.pweb.localhost") == "<h1>keeper</h1>"
    assert len(agent.store.release_ids()) == 1
    assert set(agent.store.linked()) == {"keeper.pweb.localhost", "keeper--1.pweb.localhost"}


def test_simultaneous_deployment_requests(client, project, sign_up):
    from fastapi.testclient import TestClient

    from app.main import app

    client.post("/api/projects", json=project_body(name="Other"))
    results: list[tuple[str, int]] = []

    def request(slug: str) -> None:
        caller = TestClient(app, cookies=client.cookies)
        response = caller.post(f"/api/projects/{slug}/deployments", json={})
        results.append((slug, response.status_code))

    threads = [
        threading.Thread(target=request, args=(slug,)) for slug in ["storefront", "other"] * 5
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    # One production deployment may wait per project; the others are refused, never doubled.
    for slug in ("storefront", "other"):
        statuses = sorted(status for name, status in results if name == slug)
        assert statuses == [201, 409, 409, 409, 409], (slug, statuses)
    with get_sessionmaker()() as db:
        numbers = db.scalars(select(Deployment.number).order_by(Deployment.number)).all()
    assert numbers == [1, 1]


def test_redeploy_rebuilds_the_live_commit(client, project, agent, github):
    github.add_repo("acme", "storefront", branches={"main": "c" * 40})
    first = deploy(client, "storefront", site("v1"))
    agent.reconcile()
    with get_sessionmaker()() as db:
        db.execute(
            update(Deployment).where(Deployment.id == first["id"]).values(commit_sha="d" * 40)
        )
        db.commit()
    response = client.post("/api/projects/storefront/redeploy", json={})
    assert response.status_code == 201, response.text
    body = response.json()
    assert (body["trigger"], body["commit_sha"], body["environment"]) == (
        "redeploy",
        "d" * 40,
        "production",
    )
    # Another deployment's commit, by id; one of another project is not found.
    finish_build(body["id"], site("v2"))
    again = client.post("/api/projects/storefront/redeploy", json={"deployment_id": first["id"]})
    assert again.status_code == 201 and again.json()["commit_sha"] == "d" * 40
    missing = client.post(
        "/api/projects/storefront/redeploy", json={"deployment_id": project["id"]}
    )
    assert missing.status_code == 404


def test_hosting_endpoints_belong_to_the_owner(client, project, other):
    body = client.post("/api/projects/storefront/deployments", json={}).json()
    for method, url in (
        ("get", "/api/projects/storefront/hosting"),
        ("patch", "/api/projects/storefront/hosting"),
        ("post", "/api/projects/storefront/hosting/offline"),
        ("post", "/api/projects/storefront/redeploy"),
        ("post", f"/api/deployments/{body['id']}/activate"),
        ("post", f"/api/deployments/{body['id']}/publish"),
        ("post", f"/api/deployments/{body['id']}/unpublish"),
        ("delete", f"/api/deployments/{body['id']}/artifact"),
    ):
        kwargs = {"json": {}} if method in {"patch", "post"} else {}
        assert getattr(other, method)(url, **kwargs).status_code == 404, url
